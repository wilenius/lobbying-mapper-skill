#!/usr/bin/env python3
"""Build a lobbying influence graph from collected data.

Reads case.json, lobbying.json, and consultation.json from a data directory,
resolves entities, and produces a typed graph in JSON format.

Usage:
    build_graph.py --data-dir data/lobbying/YM057-00-2023/
    build_graph.py --data-dir data/lobbying/YM057-00-2023/ --orgs "MTK,Energiateollisuus ry"
"""

import argparse
import json
import sys
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path


def load_json(path: Path) -> dict | None:
    """Load a JSON file, return None if missing."""
    if not path.exists():
        print(f"  Warning: {path} not found, skipping", file=sys.stderr)
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class GraphBuilder:
    """Builds a typed node/edge graph from lobbying data sources."""

    def __init__(self):
        self.nodes = {}  # id -> node dict
        self.edges = []  # list of edge dicts
        self._edge_set = set()  # for dedup

    def add_node(self, node_id: str, node_type: str, label: str, **props):
        if node_id not in self.nodes:
            self.nodes[node_id] = {
                "id": node_id,
                "type": node_type,
                "label": label,
                "props": props,
            }
        else:
            # Merge props
            self.nodes[node_id]["props"].update(props)

    def add_edge(self, source: str, target: str, edge_type: str, dedupe_key: str | None = None, **props):
        """Add an edge. Uses (source, target, type) for dedup by default.
        Pass dedupe_key to allow multiple edges of the same type between same nodes."""
        key = (source, target, edge_type, dedupe_key) if dedupe_key else (source, target, edge_type)
        if key not in self._edge_set:
            self._edge_set.add(key)
            self.edges.append({
                "source": source,
                "target": target,
                "type": edge_type,
                "props": props,
            })

    def add_case_data(self, case: dict):
        """Add nodes/edges from Hankeikkuna case data."""
        tunnus = case.get("tunnus", "unknown")
        title = case.get("title", {}).get("fi", tunnus)

        # Proposal node
        proposal_id = f"proposal:{tunnus}"
        self.add_node(
            proposal_id, "proposal", title,
            tunnus=tunnus,
            alias=case.get("alias", {}).get("fi"),
            status=case.get("status"),
            phase=case.get("preparation_phase"),
            he_number=case.get("he_number"),
            start_date=case.get("start_date"),
            end_date=case.get("end_date"),
        )

        # Milestones as event nodes
        for ms in case.get("milestones", []):
            ms_name = ms.get("name")
            if not ms_name:
                continue
            ms_id = f"event:{_slug(ms_name)[:60]}"
            self.add_node(
                ms_id, "event", ms_name,
                event_type=ms.get("type"),
                phase=ms.get("phase"),
                start=ms.get("start"),
                end=ms.get("end"),
                status=ms.get("status"),
                description=ms.get("description"),
            )
            self.add_edge(proposal_id, ms_id, "has_milestone")

        # Person groups
        for group in case.get("person_groups", []):
            group_name = group.get("name")
            if not group_name:
                continue
            group_id = f"group:{_slug(group_name)}"
            self.add_node(group_id, "person_group", group_name)
            self.add_edge(proposal_id, group_id, "has_working_group")

    def add_lobbying_data(self, lobbying: dict, proposal_id: str):
        """Add nodes/edges from Avoimuusrekisteri data."""
        for company_id, data in lobbying.get("activities", {}).items():
            org_name = data.get("companyName", company_id)
            org_id = f"org:{_slug(org_name)}"
            self.add_node(
                org_id, "organization", org_name,
                company_id=company_id,
                total_activities=data.get("total_activities", 0),
            )

            for act in data.get("filtered_activities", []):
                term = act.get("term", {})
                period = ""
                if term:
                    start = term.get("reportingStartDate", "")[:10]
                    end = term.get("reportingEndDate", "")[:10]
                    period = f"{start} - {end}"

                for topic in act.get("topics", []):
                    relevance = topic.get("_relevance", "unclassified")
                    # Skip topics with no relevance to the case
                    if relevance == "none":
                        continue

                    # Extract topic text — some fields may be dicts
                    topic_text = "unspecified topic"
                    project_id_ref = None
                    for field in ("contactTopicOther", "title"):
                        val = topic.get(field)
                        if isinstance(val, str) and val:
                            topic_text = val
                            break
                    proj = topic.get("contactTopicProject")
                    if isinstance(proj, dict):
                        if proj.get("fi") and topic_text == "unspecified topic":
                            topic_text = proj["fi"]
                        project_id_ref = proj.get("projectId")
                    activity_type = topic.get("activityType", "unknown")

                    # Edge: org lobbied on topic (linked to proposal)
                    self.add_edge(
                        org_id, proposal_id, "lobbied",
                        dedupe_key=topic_text[:60],
                        topic=topic_text,
                        activity_type=activity_type,
                        period=period,
                        relevance=relevance,
                        project_code=project_id_ref or "",
                        data_source="avoimuusrekisteri",
                    )

                    # Add target nodes
                    for ct in topic.get("contactedTargets", []):
                        target_name = ct.get("targetName", f"target:{ct.get('contactedTargetId')}")
                        target_id = f"target:{_slug(target_name)}"
                        self.add_node(target_id, "lobbying_target", target_name)
                        methods = ", ".join(ct.get("contactMethods", []))
                        self.add_edge(
                            org_id, target_id, "contacted",
                            dedupe_key=f"{topic_text[:40]}_{period}",
                            topic=topic_text,
                            methods=methods,
                            period=period,
                            relevance=relevance,
                        )

    def add_consultation_data(self, consultation: dict, proposal_id: str):
        """Add nodes/edges from Lausuntopalvelu data."""
        prop = consultation.get("proposal", {})
        prop_name = prop.get("Name", "")

        # Consultation node
        consul_id = f"consultation:{consultation.get('proposal_id', 'unknown')}"
        self.add_node(
            consul_id, "consultation", prop_name,
            deadline=prop.get("Deadline"),
            published=prop.get("PublishedOn"),
            organization=prop.get("OrganizationName"),
            participants_count=consultation.get("participants_count"),
            answers_count=consultation.get("answers_count"),
        )
        self.add_edge(proposal_id, consul_id, "has_consultation")

        # Participants
        for p in consultation.get("participants", []):
            name = f"{p.get('FirstName', '')} {p.get('LastName', '')}".strip()
            if not name:
                continue
            participant_id = f"participant:{_slug(name)}"
            n_answers = len(p.get("answers", []))
            self.add_node(
                participant_id, "participant", name,
                responded=p.get("RespondingEnded") is not None,
                answer_count=n_answers,
            )

            # Was invited
            self.add_edge(consul_id, participant_id, "invited")

            # Responded (if they have answers)
            if n_answers > 0:
                # Collect answer texts for storage
                answer_texts = []
                for ans in p.get("answers", []):
                    text = ans.get("TextAnswer") or ans.get("AttachedTextAnswer")
                    q_text = ans.get("questionText", "")
                    if text:
                        answer_texts.append({
                            "question": q_text,
                            "answer": text,
                        })

                self.add_edge(
                    participant_id, consul_id, "responded",
                    answer_count=n_answers,
                    data_source="lausuntopalvelu",
                    answers=answer_texts,
                )

    def to_dict(self, metadata: dict | None = None) -> dict:
        """Export graph as a JSON-serializable dict."""
        return {
            "metadata": metadata or {},
            "nodes": list(self.nodes.values()),
            "edges": self.edges,
            "stats": {
                "node_count": len(self.nodes),
                "edge_count": len(self.edges),
                "node_types": dict(_count_by(self.nodes.values(), "type")),
                "edge_types": dict(_count_by(self.edges, "type")),
            },
        }


def _slug(text: str) -> str:
    """Create a URL/ID-safe slug from text."""
    import re
    slug = text.lower().strip()
    slug = re.sub(r"[^a-zäöå0-9\s-]", "", slug)
    slug = re.sub(r"[\s-]+", "-", slug)
    return slug[:80]


def _count_by(items, key):
    counts = defaultdict(int)
    for item in items:
        val = item.get(key, "unknown") if isinstance(item, dict) else getattr(item, key, "unknown")
        counts[val] += 1
    return counts


def resolve_org_to_participant(
    graph: GraphBuilder,
    org_names: list[str],
    consultation: dict | None = None,
):
    """Link organization nodes to consultation participant nodes.

    Strategy:
    1. Name match: org name appears in participant name or vice versa
    2. Answer text match: org name appears in the first ~300 chars of the
       participant's first answer (common pattern: "X ry kiittää mahdollisuudesta...")
    """
    org_nodes = {nid: n for nid, n in graph.nodes.items() if n["type"] == "organization"}
    participant_nodes = {nid: n for nid, n in graph.nodes.items() if n["type"] == "participant"}

    # Build lookup: participant slug -> first answer opening text
    participant_openings = {}
    if consultation:
        for p in consultation.get("participants", []):
            name = f"{p.get('FirstName', '')} {p.get('LastName', '')}".strip()
            if not name:
                continue
            pid = f"participant:{_slug(name)}"
            # Grab the first ~300 chars from the first answer
            for ans in p.get("answers", []):
                text = ans.get("TextAnswer") or ans.get("AttachedTextAnswer") or ""
                if text:
                    participant_openings[pid] = text[:500].lower()
                    break

    # Build search terms: org label + org names provided by user
    search_terms = {}  # org_id -> list of lowercase search strings
    for org_id, org in org_nodes.items():
        terms = {org["label"].lower()}
        for org_name in org_names:
            on = org_name.lower().strip()
            if on in org["label"].lower() or org["label"].lower() in on:
                terms.add(on)
        search_terms[org_id] = list(terms)

    matched = 0
    for p_id, p in participant_nodes.items():
        p_label = p["label"].lower()
        opening = participant_openings.get(p_id, "")

        for org_id, terms in search_terms.items():
            method = None
            matched_term = None

            for term in terms:
                # Name match
                if term in p_label or p_label in term:
                    method = "name_match"
                    matched_term = term
                    break
                # Answer text match
                if opening and term in opening:
                    method = "answer_text_match"
                    matched_term = term
                    break

            if not method:
                # Fuzzy name match as fallback
                ratio = SequenceMatcher(None, org_nodes[org_id]["label"].lower(), p_label).ratio()
                if ratio > 0.7:
                    method = "fuzzy_name_match"

            if method:
                graph.add_edge(org_id, p_id, "same_entity",
                               confidence=method,
                               matched_term=matched_term or "")
                # Tag the participant node with the org name
                graph.nodes[p_id]["props"]["organization"] = org_nodes[org_id]["label"]
                matched += 1

    print(f"  Resolved {matched} participant-organization links", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Build lobbying influence graph")
    parser.add_argument("--data-dir", required=True, help="Directory with fetched data")
    parser.add_argument("--orgs", help="Comma-separated org names (for entity resolution)")
    parser.add_argument("--output", help="Output file (default: <data-dir>/output/graph.json)")
    parser.add_argument("--json", action="store_true", help="Output to stdout")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    org_names = [n.strip() for n in args.orgs.split(",")] if args.orgs else []

    print("Loading data files...", file=sys.stderr)
    case = load_json(data_dir / "case.json")
    lobbying = load_json(data_dir / "lobbying.json")
    consultation = load_json(data_dir / "consultation.json")

    if not case and not lobbying and not consultation:
        print("ERROR: No data files found in {data_dir}", file=sys.stderr)
        sys.exit(1)

    graph = GraphBuilder()

    # Determine proposal ID
    tunnus = case.get("tunnus", "unknown") if case else "unknown"
    proposal_id = f"proposal:{tunnus}"

    # Build graph from each source
    if case:
        print("Adding case data...", file=sys.stderr)
        graph.add_case_data(case)

    if lobbying:
        print("Adding lobbying data...", file=sys.stderr)
        graph.add_lobbying_data(lobbying, proposal_id)

    if consultation:
        print("Adding consultation data...", file=sys.stderr)
        graph.add_consultation_data(consultation, proposal_id)

    # Entity resolution
    if org_names:
        print("Resolving entities across sources...", file=sys.stderr)
        resolve_org_to_participant(graph, org_names, consultation)

    metadata = {
        "case_id": tunnus,
        "title": case.get("title", {}).get("fi") if case else None,
        "sources": {
            "hankeikkuna": case is not None,
            "avoimuusrekisteri": lobbying is not None,
            "lausuntopalvelu": consultation is not None,
        },
        "focus_organizations": org_names,
    }

    result = graph.to_dict(metadata)

    # Output
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        out_dir = Path(args.output).parent if args.output else data_dir / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = Path(args.output) if args.output else out_dir / "graph.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"\nSaved graph to {out_path}", file=sys.stderr)

    # Print stats
    stats = result["stats"]
    print(f"\nGraph statistics:", file=sys.stderr)
    print(f"  Nodes: {stats['node_count']}", file=sys.stderr)
    for ntype, count in sorted(stats["node_types"].items()):
        print(f"    {ntype}: {count}", file=sys.stderr)
    print(f"  Edges: {stats['edge_count']}", file=sys.stderr)
    for etype, count in sorted(stats["edge_types"].items()):
        print(f"    {etype}: {count}", file=sys.stderr)


if __name__ == "__main__":
    main()
