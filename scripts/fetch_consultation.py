#!/usr/bin/env python3
"""Fetch consultation data from Lausuntopalvelu.fi (Government Consultation Service).

Searches for proposals matching a case, then fetches participants and answers.
The API uses OData v2.0 and returns XML by default; we parse to JSON.

Usage:
    fetch_consultation.py --search "alueidenkäyttölaki" --data-dir data/lobbying/YM057-00-2023/
    fetch_consultation.py --proposal-id e92c21ba-a798-43a0-9fe1-1ba4b63ca95c --data-dir data/lobbying/YM057-00-2023/
    fetch_consultation.py --search "alueidenkäyttölaki" --orgs "MTK,Energiateollisuus ry"
"""

import argparse
import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import requests

API_BASE = "https://www.lausuntopalvelu.fi/api/v1/Lausuntopalvelu.svc"
TIMEOUT = 60

# OData XML namespaces
NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "d": "http://schemas.microsoft.com/ado/2007/08/dataservices",
    "m": "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata",
}


def parse_odata_properties(entry: ET.Element) -> dict:
    """Extract d: properties from an OData entry."""
    props = {}
    content = entry.find("atom:content", NS)
    if content is None:
        return props
    m_props = content.find("m:properties", NS)
    if m_props is None:
        return props
    for child in m_props:
        tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
        null = child.attrib.get(f"{{{NS['m']}}}null", "false")
        if null == "true":
            props[tag] = None
        else:
            props[tag] = child.text
    return props


def _sanitize_xml(xml_text: str) -> str:
    """Remove invalid XML character references (control chars except tab/newline/CR)."""
    import re
    # Remove &#xN; references for control chars (0x00-0x08, 0x0B, 0x0C, 0x0E-0x1F)
    return re.sub(r'&#x([0-9a-fA-F]+);', lambda m: '' if int(m.group(1), 16) in
        set(range(0x00, 0x09)) | {0x0B, 0x0C} | set(range(0x0E, 0x20)) else m.group(0), xml_text)


def parse_odata_feed(xml_text: str) -> list[dict]:
    """Parse an OData feed (multiple entries) from XML."""
    root = ET.fromstring(_sanitize_xml(xml_text))
    entries = root.findall("atom:entry", NS)
    return [parse_odata_properties(e) for e in entries]


def parse_odata_entry(xml_text: str) -> dict:
    """Parse a single OData entry from XML."""
    root = ET.fromstring(_sanitize_xml(xml_text))
    entry = root if root.tag.endswith("entry") else root.find("atom:entry", NS)
    if entry is None:
        return {}
    return parse_odata_properties(entry)


def search_proposals(search_term: str) -> list[dict]:
    """Search for proposals containing the search term in their name."""
    # OData substringof filter — let requests handle URL encoding
    params = {
        "$filter": f"substringof('{search_term}',Name)",
        "$orderby": "PublishedOn desc",
        "$top": "20",
    }
    resp = requests.get(f"{API_BASE}/Proposals", params=params, timeout=TIMEOUT)
    resp.raise_for_status()
    return parse_odata_feed(resp.text)


def get_proposal(proposal_id: str) -> dict:
    """Get a single proposal by GUID."""
    url = f"{API_BASE}/Proposals(guid'{proposal_id}')"
    resp = requests.get(url, timeout=TIMEOUT)
    resp.raise_for_status()
    return parse_odata_entry(resp.text)


def get_participants(proposal_id: str) -> list[dict]:
    """Get all participants (invited respondents) for a proposal."""
    url = f"{API_BASE}/Proposals(guid'{proposal_id}')/Participants"
    resp = requests.get(url, timeout=TIMEOUT)
    resp.raise_for_status()
    return parse_odata_feed(resp.text)


def get_questions(proposal_id: str) -> list[dict]:
    """Get all questions for a proposal."""
    url = f"{API_BASE}/Proposals(guid'{proposal_id}')/Questions"
    resp = requests.get(url, timeout=TIMEOUT)
    resp.raise_for_status()
    return parse_odata_feed(resp.text)


def get_answers(proposal_id: str) -> list[dict]:
    """Get all answers for a proposal. Can be large."""
    url = f"{API_BASE}/Proposals(guid'{proposal_id}')/Answers"
    all_answers = []
    skip = 0
    page_size = 100

    while True:
        paged_url = f"{url}?$top={page_size}&$skip={skip}"
        resp = requests.get(paged_url, timeout=TIMEOUT)
        resp.raise_for_status()
        batch = parse_odata_feed(resp.text)
        if not batch:
            break
        all_answers.extend(batch)
        if len(batch) < page_size:
            break
        skip += page_size
        print(f"    Fetched {len(all_answers)} answers so far...", file=sys.stderr)

    return all_answers


def link_answers_to_participants(
    participants: list[dict],
    answers: list[dict],
    questions: list[dict],
) -> list[dict]:
    """Group answers by participant and link to question text."""
    q_map = {q["Id"]: q.get("Header", "") for q in questions}
    p_map = {}
    for p in participants:
        pid = p["Id"]
        p_map[pid] = {
            **p,
            "answers": [],
        }

    for ans in answers:
        pid = ans.get("ParticipantId")
        if pid and pid in p_map:
            qid = ans.get("QuestionId")
            ans["questionText"] = q_map.get(qid, "")
            p_map[pid]["answers"].append(ans)

    return list(p_map.values())


def filter_participants_by_org(participants: list[dict], org_names: list[str]) -> list[dict]:
    """Find participants matching organization names."""
    if not org_names:
        return participants
    matches = []
    org_lower = [o.lower().strip() for o in org_names]
    for p in participants:
        # Participants have FirstName/LastName but org info may be in name fields
        name = f"{p.get('FirstName', '')} {p.get('LastName', '')}".lower()
        for org in org_lower:
            if org in name:
                matches.append(p)
                break
    return matches


def main():
    parser = argparse.ArgumentParser(description="Fetch consultation data from Lausuntopalvelu")
    parser.add_argument("--search", help="Search term for finding proposals")
    parser.add_argument("--proposal-id", help="Direct proposal GUID")
    parser.add_argument("--orgs", help="Comma-separated org names to highlight")
    parser.add_argument("--data-dir", help="Output directory")
    parser.add_argument("--json", action="store_true", help="Output JSON to stdout")
    parser.add_argument("--skip-answers", action="store_true", help="Don't fetch answers (faster)")
    args = parser.parse_args()

    if not args.search and not args.proposal_id:
        print("ERROR: Must provide --search or --proposal-id", file=sys.stderr)
        sys.exit(1)

    data_dir = Path(args.data_dir) if args.data_dir else None
    org_names = [n.strip() for n in args.orgs.split(",")] if args.orgs else []

    # Step 1: Find proposal
    if args.proposal_id:
        print(f"Fetching proposal {args.proposal_id}...", file=sys.stderr)
        proposal = get_proposal(args.proposal_id)
        proposal_id = args.proposal_id
    else:
        print(f"Searching proposals for '{args.search}'...", file=sys.stderr)
        proposals = search_proposals(args.search)
        if not proposals:
            print(f"ERROR: No proposals found matching '{args.search}'", file=sys.stderr)
            sys.exit(1)
        print(f"Found {len(proposals)} proposals:", file=sys.stderr)
        for p in proposals[:5]:
            print(f"  - {p.get('Name', 'N/A')[:80]} (ID: {p.get('Id')})", file=sys.stderr)
        proposal = proposals[0]
        proposal_id = proposal["Id"]
        print(f"\nUsing first match: {proposal.get('Name', 'N/A')}", file=sys.stderr)

    # Step 2: Fetch participants
    print("Fetching participants...", file=sys.stderr)
    participants = get_participants(proposal_id)
    print(f"  {len(participants)} participants", file=sys.stderr)

    # Step 3: Fetch questions
    print("Fetching questions...", file=sys.stderr)
    questions = get_questions(proposal_id)
    print(f"  {len(questions)} questions", file=sys.stderr)

    # Step 4: Fetch answers (optional)
    answers = []
    if not args.skip_answers:
        print("Fetching answers (may take a while)...", file=sys.stderr)
        answers = get_answers(proposal_id)
        print(f"  {len(answers)} answers total", file=sys.stderr)

    # Step 5: Link answers to participants
    enriched_participants = link_answers_to_participants(participants, answers, questions)

    # Step 6: Highlight target organizations
    if org_names:
        org_matches = filter_participants_by_org(enriched_participants, org_names)
        print(f"\nOrganization matches for {org_names}:", file=sys.stderr)
        for m in org_matches:
            n_answers = len(m.get("answers", []))
            print(f"  {m.get('FirstName', '')} {m.get('LastName', '')} "
                  f"({n_answers} answers)", file=sys.stderr)
    else:
        org_matches = []

    result = {
        "proposal": proposal,
        "proposal_id": proposal_id,
        "participants_count": len(participants),
        "questions": questions,
        "answers_count": len(answers),
        "participants": enriched_participants,
        "highlighted_orgs": org_matches,
    }

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif data_dir:
        data_dir.mkdir(parents=True, exist_ok=True)
        out_path = data_dir / "consultation.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"\nSaved consultation data to {out_path}", file=sys.stderr)
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
