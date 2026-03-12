#!/usr/bin/env python3
"""Generate a self-contained HTML report from lobbying mapper data.

Creates an interactive report with case summary, organization profiles,
consultation stats, and a Cytoscape.js network graph visualization.

Usage:
    render_report.py --data-dir data/lobbying/YM057-00-2023/
    render_report.py --data-dir data/lobbying/YM057-00-2023/ --output report.html
"""

import argparse
import html
import json
import sys
from collections import defaultdict
from pathlib import Path


def load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def esc(text) -> str:
    """HTML-escape a string."""
    if text is None:
        return ""
    return html.escape(str(text))


def build_focused_graph(graph: dict, focus_orgs: list[str]) -> dict:
    """Extract a subgraph focused on specific organizations and their direct connections.

    Keeps: focus org nodes, proposal, consultation, targets they contacted,
    milestones, working groups. Drops: individual consultation participants
    (too many), non-focus organizations.
    """
    nodes_by_id = {n["id"]: n for n in graph.get("nodes", [])}

    # Identify focus org node IDs
    focus_ids = set()
    for n in graph.get("nodes", []):
        if n["type"] != "organization":
            continue
        label_lower = n["label"].lower()
        for fo in focus_orgs:
            if fo.lower() in label_lower:
                focus_ids.add(n["id"])
                break

    # Collect edges involving focus orgs
    keep_node_ids = set(focus_ids)
    kept_edges = []

    # Also keep proposal, consultation, events, groups
    for n in graph.get("nodes", []):
        if n["type"] in ("proposal", "consultation", "person_group"):
            keep_node_ids.add(n["id"])

    # Find participants linked to focus orgs via same_entity
    linked_participant_ids = set()
    same_entity_edges = []
    for e in graph.get("edges", []):
        if e["type"] == "same_entity" and e["source"] in focus_ids:
            linked_participant_ids.add(e["target"])
            same_entity_edges.append(e)

    for e in graph.get("edges", []):
        src, tgt, etype = e["source"], e["target"], e["type"]

        # Skip individual participant invites (too noisy)
        if etype == "invited":
            continue

        # Keep edges from focus orgs
        if src in focus_ids or tgt in focus_ids:
            keep_node_ids.add(src)
            keep_node_ids.add(tgt)
            kept_edges.append(e)
        # Keep responded edges from linked participants (with answer texts)
        elif etype == "responded" and src in linked_participant_ids:
            keep_node_ids.add(src)
            keep_node_ids.add(tgt)
            kept_edges.append(e)
        # Keep structural edges (milestones, consultation links)
        elif etype in ("has_milestone", "has_consultation", "has_working_group"):
            keep_node_ids.add(src)
            keep_node_ids.add(tgt)
            kept_edges.append(e)

    # Add same_entity edges and their participant nodes
    for e in same_entity_edges:
        keep_node_ids.add(e["source"])
        keep_node_ids.add(e["target"])
        kept_edges.append(e)

    # Deduplicate contacted edges: group by (org, target) and summarize
    contact_groups = defaultdict(list)
    other_edges = []
    for e in kept_edges:
        if e["type"] == "contacted":
            key = (e["source"], e["target"])
            contact_groups[key].append(e)
        elif e["type"] == "lobbied":
            key = (e["source"], e["target"])
            contact_groups[("lobbied", key)].append(e)
        else:
            other_edges.append(e)

    # Summarize contacted edges: one edge per (org, target) pair
    summary_edges = []
    for key, edges in contact_groups.items():
        if isinstance(key[0], str) and key[0] == "lobbied":
            # Group lobbied edges: keep as list of topics
            _, (src, tgt) = key
            topics = [e["props"].get("topic", "?") for e in edges]
            summary_edges.append({
                "source": src,
                "target": tgt,
                "type": "lobbied",
                "props": {
                    "topic_count": str(len(topics)),
                    "topics": "; ".join(t[:60] for t in topics[:5]),
                },
            })
        else:
            src, tgt = key
            topics = set()
            methods = set()
            for e in edges:
                t = e["props"].get("topic", "")
                if t:
                    topics.add(t[:60])
                m = e["props"].get("methods", "")
                if m:
                    methods.update(m.split(", "))
            summary_edges.append({
                "source": src,
                "target": tgt,
                "type": "contacted",
                "props": {
                    "contact_count": str(len(edges)),
                    "methods": ", ".join(sorted(methods)),
                    "topics_sample": "; ".join(list(topics)[:3]),
                },
            })

    final_edges = other_edges + summary_edges
    final_nodes = [nodes_by_id[nid] for nid in keep_node_ids if nid in nodes_by_id]

    return {"nodes": final_nodes, "edges": final_edges}


def build_cytoscape_elements(subgraph: dict, focus_orgs: list[str]) -> list[dict]:
    """Convert subgraph to Cytoscape.js elements."""
    elements = []

    focus_ids = set()
    for n in subgraph["nodes"]:
        if n["type"] == "organization":
            for fo in focus_orgs:
                if fo.lower() in n["label"].lower():
                    focus_ids.add(n["id"])

    for n in subgraph["nodes"]:
        el = {
            "data": {
                "id": n["id"],
                "label": n.get("label", n["id"])[:40],
                "fullLabel": n.get("label", n["id"]),
                "type": n.get("type", "unknown"),
                "isFocus": n["id"] in focus_ids,
            }
        }
        for k, v in n.get("props", {}).items():
            if v is not None and not isinstance(v, (dict, list)):
                el["data"][k] = str(v)
        elements.append(el)

    for i, e in enumerate(subgraph["edges"]):
        el = {
            "data": {
                "id": f"e{i}",
                "source": e["source"],
                "target": e["target"],
                "type": e.get("type", "unknown"),
                "label": e.get("type", ""),
            }
        }
        for k, v in e.get("props", {}).items():
            if v is None:
                continue
            if k == "answers" and isinstance(v, list):
                el["data"]["answers"] = v  # pass through as JSON array
            elif not isinstance(v, (dict, list)):
                el["data"][k] = str(v)
        elements.append(el)

    return elements


def extract_org_profiles(graph: dict, focus_orgs: list[str]) -> list[dict]:
    """Build detailed profiles for focus organizations from graph data."""
    profiles = []
    nodes_by_id = {n["id"]: n for n in graph.get("nodes", [])}

    # Group MTK entries
    mtk_regional = []
    main_orgs = []

    for n in graph.get("nodes", []):
        if n["type"] != "organization":
            continue
        label = n["label"]
        is_focus = any(fo.lower() in label.lower() for fo in focus_orgs)
        if not is_focus:
            continue
        if "mtk" in label.lower() and "keskusliitto" not in label.lower():
            mtk_regional.append(n)
        else:
            main_orgs.append(n)

    for org_node in main_orgs:
        org_id = org_node["id"]
        profile = {
            "name": org_node["label"],
            "company_id": org_node["props"].get("company_id", ""),
            "total_activities": org_node["props"].get("total_activities", 0),
            "lobbied_topics": [],
            "contacted_targets": [],
        }

        for e in graph.get("edges", []):
            if e["source"] != org_id:
                continue
            if e["type"] == "lobbied":
                topic = e["props"].get("topic", "?")
                period = e["props"].get("period", "")
                atype = e["props"].get("activity_type", "")
                profile["lobbied_topics"].append({
                    "topic": topic,
                    "period": period,
                    "activity_type": atype,
                })
            elif e["type"] == "contacted":
                target_node = nodes_by_id.get(e["target"], {})
                profile["contacted_targets"].append({
                    "target": target_node.get("label", e["target"]),
                    "methods": e["props"].get("methods", ""),
                    "topic": e["props"].get("topic", ""),
                })

        profiles.append(profile)

    # Add MTK regional summary
    if mtk_regional:
        profiles.append({
            "name": "MTK regional branches (summary)",
            "company_id": "various",
            "total_activities": sum(int(n["props"].get("total_activities", 0)) for n in mtk_regional),
            "regional_branches": [n["label"] for n in mtk_regional],
            "lobbied_topics": [],
            "contacted_targets": [],
            "note": "Regional branches lobby on local issues (wildlife, agriculture); keyword-filtered activities not found for alueidenkäyttölaki",
        })

    return profiles


def render_html(case: dict, graph: dict, consultation: dict | None,
                lobbying: dict | None, focus_orgs: list[str]) -> str:
    """Render the complete HTML report."""

    subgraph = build_focused_graph(graph, focus_orgs)
    cy_elements = build_cytoscape_elements(subgraph, focus_orgs)
    org_profiles = extract_org_profiles(graph, focus_orgs)

    # Case info
    title_fi = case.get("title", {}).get("fi", "Unknown case") if case else "Unknown case"
    tunnus = case.get("tunnus", "") if case else ""
    alias = case.get("alias", {}).get("fi", "") if case else ""
    status = case.get("status", "") if case else ""
    phase = case.get("preparation_phase", "") if case else ""
    start = case.get("start_date", "") if case else ""
    end = case.get("end_date", "") if case else ""
    goals = case.get("goals", {}).get("fi", "") if case else ""
    situation = case.get("situation", {}).get("fi", "") if case else ""
    milestones = case.get("milestones", []) if case else []

    # Consultation info
    consul_proposal = consultation.get("proposal", {}) if consultation else {}
    consul_name = consul_proposal.get("Name", "")
    consul_deadline = consul_proposal.get("Deadline", "")
    consul_participants = consultation.get("participants_count", 0) if consultation else 0
    consul_answers = consultation.get("answers_count", 0) if consultation else 0
    consul_questions = len(consultation.get("questions", [])) if consultation else 0

    # Graph stats
    stats = graph.get("stats", {})

    # Status translations
    status_map = {
        "KAYNNISSA": "Käynnissä (In progress)",
        "PAATTYNYT": "Päättynyt (Completed)",
        "SUUNNITTEILLA": "Suunnitteilla (Planned)",
    }
    phase_map = {
        "LAUSUNTOMENETTELY": "Lausuntomenettely (Consultation procedure)",
        "PERUSVALMISTELU": "Perusvalmistelu (Basic preparation)",
        "JATKOVALMISTELU": "Jatkovalmistelu (Further preparation)",
        "VALTIONEUVOSTON_PAATOKSENTEKO": "Valtioneuvoston päätöksenteko (Government decision)",
        "EDUSKUNTAKASITTELY": "Eduskuntakäsittely (Parliamentary processing)",
    }

    # Milestone type icons
    ms_type_labels = {
        "KOKOUS": "Meetings",
        "TIEDOTUSTILAISUUS": "Stakeholder event",
        "LAUSUNTOKIERROS": "Consultation round",
        "MUU": "Other",
        "LAUSUNTOYHTEENVETO": "Consultation summary",
    }

    # Build milestone HTML
    milestones_html = ""
    for ms in sorted(milestones, key=lambda m: m.get("start") or ""):
        ms_name = esc(ms.get("name", ""))
        ms_start = esc(ms.get("start", ""))
        ms_end = esc(ms.get("end", ""))
        ms_type = ms_type_labels.get(ms.get("type", ""), ms.get("type", ""))
        ms_status = "done" if ms.get("achieved") else "pending"
        status_icon = "&#10003;" if ms.get("achieved") else "&#9711;"
        desc = esc(ms.get("description", "") or "")
        milestones_html += f"""
        <tr class="ms-{ms_status}">
            <td>{status_icon}</td>
            <td>{ms_start}</td>
            <td>{ms_end}</td>
            <td>{esc(ms_type)}</td>
            <td>{ms_name}</td>
        </tr>"""

    # Build org profiles HTML
    org_html = ""
    for profile in org_profiles:
        name = esc(profile["name"])
        cid = esc(str(profile.get("company_id", "")))
        total = profile.get("total_activities", 0)

        topics_html = ""
        if profile.get("lobbied_topics"):
            # Highlight the alueidenkäyttölaki topic
            for t in profile["lobbied_topics"]:
                topic_text = esc(t["topic"])
                period = esc(t.get("period", ""))
                css_class = "highlight" if "alueidenkäyttö" in t["topic"].lower() else ""
                topics_html += f'<tr class="{css_class}"><td>{topic_text}</td><td>{period}</td></tr>\n'

        regional = profile.get("regional_branches", [])
        note = esc(profile.get("note", ""))

        regional_html = ""
        if regional:
            regional_html = f"""
            <div class="regional-list">
                <strong>Branches:</strong> {', '.join(esc(r) for r in regional)}
            </div>"""

        note_html = f'<p class="note">{note}</p>' if note else ""

        org_html += f"""
        <div class="org-card">
            <h3>{name}</h3>
            <div class="org-meta">Y-tunnus: {cid} | Reported activities: {total}</div>
            {regional_html}
            {note_html}
            {"<table class='topics-table'><thead><tr><th>Lobbying topic</th><th>Period</th></tr></thead><tbody>" + topics_html + "</tbody></table>" if topics_html else ""}
        </div>"""

    # Cytoscape elements JSON
    cy_json = json.dumps(cy_elements, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="fi">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Lobbying Analysis: {esc(alias or title_fi)}</title>
<script src="https://unpkg.com/cytoscape@3.30.4/dist/cytoscape.min.js"></script>
<script src="https://unpkg.com/layout-base@2.0.1/layout-base.js"></script>
<script src="https://unpkg.com/cose-base@2.2.0/cose-base.js"></script>
<script src="https://unpkg.com/cytoscape-fcose@2.2.0/cytoscape-fcose.js"></script>
<style>
    :root {{
        --primary: #1a5276;
        --accent: #e74c3c;
        --bg: #fafbfc;
        --card-bg: #ffffff;
        --border: #e1e4e8;
        --text: #24292e;
        --text-light: #586069;
        --highlight-bg: #fff3cd;
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        background: var(--bg);
        color: var(--text);
        line-height: 1.6;
    }}
    .container {{ max-width: 1200px; margin: 0 auto; padding: 20px; }}

    /* Header */
    header {{
        background: var(--primary);
        color: white;
        padding: 30px 0;
        margin-bottom: 30px;
    }}
    header h1 {{ font-size: 1.8em; margin-bottom: 5px; }}
    header .subtitle {{ opacity: 0.85; font-size: 1.1em; }}
    header .meta {{ opacity: 0.7; margin-top: 10px; font-size: 0.9em; }}

    /* Sections */
    section {{ margin-bottom: 30px; }}
    h2 {{
        font-size: 1.4em;
        color: var(--primary);
        border-bottom: 2px solid var(--primary);
        padding-bottom: 8px;
        margin-bottom: 15px;
    }}

    /* Cards */
    .card {{
        background: var(--card-bg);
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 20px;
        margin-bottom: 15px;
    }}

    /* Key-value grid */
    .kv-grid {{
        display: grid;
        grid-template-columns: 180px 1fr;
        gap: 8px 15px;
    }}
    .kv-grid dt {{ font-weight: 600; color: var(--text-light); }}
    .kv-grid dd {{ margin: 0; }}

    /* Tables */
    table {{
        width: 100%;
        border-collapse: collapse;
        font-size: 0.9em;
    }}
    th, td {{
        text-align: left;
        padding: 8px 12px;
        border-bottom: 1px solid var(--border);
    }}
    th {{
        background: #f6f8fa;
        font-weight: 600;
        position: sticky;
        top: 0;
    }}
    tr.highlight {{ background: var(--highlight-bg); font-weight: 600; }}
    tr.ms-done {{ color: var(--text); }}
    tr.ms-pending {{ color: var(--text-light); }}

    .table-scroll {{
        max-height: 400px;
        overflow-y: auto;
        border: 1px solid var(--border);
        border-radius: 4px;
    }}

    /* Org cards */
    .org-card {{
        background: var(--card-bg);
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 20px;
        margin-bottom: 20px;
    }}
    .org-card h3 {{ color: var(--primary); margin-bottom: 8px; }}
    .org-meta {{ color: var(--text-light); font-size: 0.9em; margin-bottom: 12px; }}
    .regional-list {{ font-size: 0.9em; margin-bottom: 10px; color: var(--text-light); }}
    .note {{ font-style: italic; color: var(--text-light); font-size: 0.9em; }}
    .topics-table {{ margin-top: 10px; }}

    /* Graph */
    #graph-wrapper {{
        position: relative;
        overflow: hidden;
    }}
    #graph-wrapper.fullscreen {{
        position: fixed;
        top: 0; left: 0; right: 0; bottom: 0;
        z-index: 9999;
        background: white;
        border-radius: 0;
    }}
    #cy-container {{
        border: 1px solid var(--border);
        border-radius: 8px;
        overflow: hidden;
        background: white;
        display: flex;
        flex-direction: column;
    }}
    .fullscreen #cy-container {{
        height: 100%;
        border: none;
        border-radius: 0;
    }}
    #cy {{ width: 100%; height: 600px; }}
    .fullscreen #cy {{ flex: 1; height: auto; }}
    .graph-toolbar {{
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 8px 15px;
        background: #f6f8fa;
        border-bottom: 1px solid var(--border);
    }}
    .graph-toolbar button {{
        background: var(--primary);
        color: white;
        border: none;
        padding: 6px 14px;
        border-radius: 4px;
        cursor: pointer;
        font-size: 0.85em;
        display: flex;
        align-items: center;
        gap: 5px;
    }}
    .graph-toolbar button:hover {{ opacity: 0.85; }}
    .graph-legend {{
        display: flex;
        flex-wrap: wrap;
        gap: 15px;
        font-size: 0.85em;
    }}
    .legend-item {{
        display: flex;
        align-items: center;
        gap: 5px;
    }}
    .legend-dot {{
        width: 14px;
        height: 14px;
        border-radius: 50%;
        border: 2px solid rgba(0,0,0,0.2);
    }}

    /* Detail panel */
    #detail-panel {{
        position: absolute;
        top: 0;
        right: 0;
        width: 380px;
        height: 100%;
        background: white;
        border-left: 2px solid var(--border);
        box-shadow: -4px 0 16px rgba(0,0,0,0.08);
        transform: translateX(100%);
        transition: transform 0.25s ease;
        display: flex;
        flex-direction: column;
        z-index: 10;
        overflow: hidden;
    }}
    #detail-panel.open {{
        transform: translateX(0);
    }}
    .fullscreen #detail-panel {{
        position: fixed;
        top: 0;
        right: 0;
        height: 100vh;
    }}
    #detail-panel-header {{
        display: flex;
        justify-content: space-between;
        align-items: flex-start;
        padding: 16px;
        border-bottom: 1px solid var(--border);
        background: #f6f8fa;
    }}
    #detail-panel-header h3 {{
        font-size: 1em;
        color: var(--primary);
        margin: 0;
        word-break: break-word;
        flex: 1;
        padding-right: 10px;
    }}
    #detail-panel-close {{
        background: none;
        border: none;
        font-size: 1.4em;
        cursor: pointer;
        color: var(--text-light);
        padding: 0;
        line-height: 1;
        flex-shrink: 0;
    }}
    #detail-panel-close:hover {{ color: var(--text); }}
    #detail-panel-body {{
        flex: 1;
        overflow-y: auto;
        padding: 16px;
        font-size: 0.9em;
    }}
    .detail-section {{
        margin-bottom: 16px;
    }}
    .detail-section-title {{
        font-weight: 600;
        color: var(--text-light);
        font-size: 0.8em;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        margin-bottom: 6px;
    }}
    .detail-kv {{
        display: grid;
        grid-template-columns: 110px 1fr;
        gap: 4px 10px;
        margin-bottom: 8px;
    }}
    .detail-kv dt {{ font-weight: 600; font-size: 0.85em; color: var(--text-light); }}
    .detail-kv dd {{ margin: 0; word-break: break-word; }}
    .detail-text {{
        background: #f6f8fa;
        border: 1px solid var(--border);
        border-radius: 4px;
        padding: 10px 12px;
        white-space: pre-wrap;
        font-size: 0.9em;
        line-height: 1.5;
        max-height: 300px;
        overflow-y: auto;
    }}
    .detail-badge {{
        display: inline-block;
        padding: 2px 8px;
        border-radius: 3px;
        font-size: 0.8em;
        font-weight: 600;
    }}
    .badge-direct {{ background: #d4edda; color: #155724; }}
    .badge-related {{ background: var(--highlight-bg); color: #856404; }}
    .badge-lobbied {{ background: #f8d7da; color: #721c24; }}
    .badge-contacted {{ background: #fff3cd; color: #856404; }}
    .badge-milestone {{ background: #e2d5f1; color: #4a1d8e; }}

    /* Stats */
    .stats-grid {{
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
        gap: 15px;
    }}
    .stat-box {{
        background: var(--card-bg);
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 15px;
        text-align: center;
    }}
    .stat-value {{ font-size: 2em; font-weight: 700; color: var(--primary); }}
    .stat-label {{ font-size: 0.85em; color: var(--text-light); }}

    /* Footer */
    footer {{
        margin-top: 40px;
        padding-top: 20px;
        border-top: 1px solid var(--border);
        font-size: 0.8em;
        color: var(--text-light);
    }}
    footer ul {{ list-style: none; padding: 0; }}
    footer li {{ margin-bottom: 4px; }}

    /* Collapsible */
    details {{ margin-bottom: 10px; }}
    summary {{
        cursor: pointer;
        font-weight: 600;
        padding: 8px 0;
        color: var(--primary);
    }}
</style>
</head>
<body>

<header>
    <div class="container">
        <h1>{esc(alias or title_fi)}</h1>
        <div class="subtitle">{esc(title_fi)}</div>
        <div class="meta">{esc(tunnus)} | Focus: {', '.join(esc(o) for o in focus_orgs)}</div>
    </div>
</header>

<div class="container">

<!-- Key Stats -->
<section>
    <div class="stats-grid">
        <div class="stat-box">
            <div class="stat-value">{stats.get('node_types', {}).get('organization', 0)}</div>
            <div class="stat-label">Organizations tracked</div>
        </div>
        <div class="stat-box">
            <div class="stat-value">{consul_participants}</div>
            <div class="stat-label">Consultation respondents</div>
        </div>
        <div class="stat-box">
            <div class="stat-value">{stats.get('edge_types', {}).get('lobbied', 0)}</div>
            <div class="stat-label">Lobbying activities</div>
        </div>
        <div class="stat-box">
            <div class="stat-value">{len(milestones)}</div>
            <div class="stat-label">Project milestones</div>
        </div>
    </div>
</section>

<!-- Case Overview -->
<section>
    <h2>Case Overview</h2>
    <div class="card">
        <dl class="kv-grid">
            <dt>Project code</dt><dd>{esc(tunnus)}</dd>
            <dt>Status</dt><dd>{esc(status_map.get(status, status))}</dd>
            <dt>Phase</dt><dd>{esc(phase_map.get(phase, phase))}</dd>
            <dt>Timeline</dt><dd>{esc(start)} &ndash; {esc(end)}</dd>
            <dt>HE number</dt><dd>{esc(case.get('he_number') or 'Not yet assigned') if case else 'N/A'}</dd>
        </dl>
    </div>
    {"<details><summary>Goals</summary><div class='card'><p>" + esc(goals)[:2000] + "</p></div></details>" if goals else ""}
    {"<details><summary>Current situation</summary><div class='card'><p>" + esc(situation)[:2000] + "</p></div></details>" if situation else ""}
</section>

<!-- Network Graph -->
<section>
    <h2>Influence Network</h2>
    <p style="color: var(--text-light); margin-bottom: 10px; font-size: 0.9em;">
        Click nodes or edges to see details in the side panel. Scroll to zoom, drag to pan.
    </p>
    <div id="graph-wrapper">
        <div id="cy-container">
            <div class="graph-toolbar">
                <div class="graph-legend">
                    <div class="legend-item"><div class="legend-dot" style="background:#e74c3c"></div> Focus org</div>
                    <div class="legend-item"><div class="legend-dot" style="background:#3498db"></div> Proposal</div>
                    <div class="legend-item"><div class="legend-dot" style="background:#2ecc71"></div> Consultation</div>
                    <div class="legend-item"><div class="legend-dot" style="background:#f39c12"></div> Lobbying target</div>
                    <div class="legend-item"><div class="legend-dot" style="background:#9b59b6"></div> Milestone</div>
                    <div class="legend-item"><div class="legend-dot" style="background:#e67e22"></div> Respondent (linked)</div>
                </div>
                <button id="btn-fullscreen" onclick="toggleFullscreen()">&#x26F6; Fullscreen</button>
            </div>
            <div id="cy"></div>
        </div>
        <div id="detail-panel">
            <div id="detail-panel-header">
                <h3 id="detail-title">Details</h3>
                <button id="detail-panel-close" onclick="closePanel()">&times;</button>
            </div>
            <div id="detail-panel-body">
                <p style="color: var(--text-light);">Click a node or edge in the graph.</p>
            </div>
        </div>
    </div>
</section>

<!-- Organization Profiles -->
<section>
    <h2>Organization Profiles</h2>
    <p style="color: var(--text-light); margin-bottom: 15px; font-size: 0.9em;">
        Lobbying activities reported to the Transparency Register (Avoimuusrekisteri).
        <span style="background: var(--highlight-bg); padding: 2px 6px;">Highlighted rows</span> directly mention the target legislation.
    </p>
    {org_html}
</section>

<!-- Consultation -->
<section>
    <h2>Consultation Round</h2>
    <div class="card">
        <dl class="kv-grid">
            <dt>Proposal</dt><dd>{esc(consul_name)}</dd>
            <dt>Deadline</dt><dd>{esc(consul_deadline)}</dd>
            <dt>Participants</dt><dd>{consul_participants}</dd>
            <dt>Questions</dt><dd>{consul_questions}</dd>
            <dt>Answers received</dt><dd>{consul_answers}</dd>
        </dl>
    </div>
    <p style="color: var(--text-light); font-size: 0.9em; margin-top: 10px;">
        Note: The Lausuntopalvelu API does not expose organization names in participant records.
        MTK and Energiateollisuus ry are confirmed in the distribution list via the web interface.
        Answer texts are saved for future positional analysis.
    </p>
</section>

<!-- Timeline -->
<section>
    <h2>Project Timeline</h2>
    <div class="table-scroll">
        <table>
            <thead>
                <tr><th></th><th>Start</th><th>End</th><th>Type</th><th>Milestone</th></tr>
            </thead>
            <tbody>
                {milestones_html}
            </tbody>
        </table>
    </div>
</section>

</div>

<footer>
    <div class="container">
        <p><strong>Data sources &amp; attribution:</strong></p>
        <ul>
            <li>Valtiontalouden tarkastusvirasto, <a href="https://public.api.avoimuusrekisteri.fi/swagger#/">Avoimuusrekisterin tietoaineisto</a>, CC BY 4.0</li>
            <li><a href="https://www.lausuntopalvelu.fi">Lausuntopalvelu.fi</a>, Oikeusministeri&ouml;</li>
            <li><a href="https://api.hankeikkuna.fi">Valtioneuvoston hankeikkuna</a>, CC BY 4.0</li>
        </ul>
        <p style="margin-top: 10px;">Generated by lobbying-mapper skill. Graph data: {stats.get('node_count', 0)} nodes, {stats.get('edge_count', 0)} edges (full); focused view shown above.</p>
    </div>
</footer>

<script>
const elements = {cy_json};

const nodeColors = {{
    proposal: '#3498db',
    organization: '#95a5a6',
    consultation: '#2ecc71',
    lobbying_target: '#f39c12',
    event: '#9b59b6',
    person_group: '#1abc9c',
    participant: '#bdc3c7',
    ministry: '#2c3e50',
}};

const edgeColors = {{
    lobbied: '#e74c3c',
    contacted: '#f39c12',
    has_consultation: '#2ecc71',
    has_milestone: '#9b59b6',
    has_working_group: '#1abc9c',
    invited: '#bdc3c7',
    same_entity: '#e67e22',
    responded: '#27ae60',
    authored: '#2c3e50',
}};

// Nice labels for edge/node types
const typeLabels = {{
    lobbied: 'Lobbying activity',
    contacted: 'Contacted target',
    has_consultation: 'Consultation link',
    has_milestone: 'Project milestone',
    has_working_group: 'Working group',
    proposal: 'Legislative proposal',
    organization: 'Organization',
    lobbying_target: 'Lobbying target',
    consultation: 'Consultation round',
    event: 'Milestone / Event',
    person_group: 'Person group',
    participant: 'Consultation respondent',
    same_entity: 'Same entity (org ↔ respondent)',
    responded: 'Consultation response',
}};

// Field display names
const fieldLabels = {{
    topic: 'Topic',
    topics: 'Topics',
    topic_count: 'Topic count',
    topics_sample: 'Topics',
    activity_type: 'Activity type',
    period: 'Reporting period',
    relevance: 'Relevance',
    project_code: 'Project code',
    data_source: 'Data source',
    methods: 'Contact methods',
    contact_count: 'Contact count',
    company_id: 'Y-tunnus',
    total_activities: 'Total activities',
    tunnus: 'Project code',
    status: 'Status',
    phase: 'Phase',
    start: 'Start date',
    end: 'End date',
    event_type: 'Event type',
    description: 'Description',
    alias: 'Short name',
    start_date: 'Start date',
    end_date: 'End date',
    participants_count: 'Participants',
    answers_count: 'Answers received',
    deadline: 'Deadline',
    published: 'Published',
}};

const cy = cytoscape({{
    container: document.getElementById('cy'),
    elements: elements,
    style: [
        {{
            selector: 'node',
            style: {{
                'label': 'data(label)',
                'background-color': function(ele) {{
                    if (ele.data('isFocus')) return '#e74c3c';
                    if (ele.data('type') === 'participant' && ele.data('organization')) return '#e67e22';
                    return nodeColors[ele.data('type')] || '#95a5a6';
                }},
                'color': '#24292e',
                'font-size': '11px',
                'text-wrap': 'wrap',
                'text-max-width': '120px',
                'text-valign': 'bottom',
                'text-margin-y': 5,
                'width': function(ele) {{
                    if (ele.data('type') === 'proposal') return 50;
                    if (ele.data('isFocus')) return 40;
                    if (ele.data('type') === 'participant' && ele.data('organization')) return 30;
                    return 25;
                }},
                'height': function(ele) {{
                    if (ele.data('type') === 'proposal') return 50;
                    if (ele.data('isFocus')) return 40;
                    if (ele.data('type') === 'participant' && ele.data('organization')) return 30;
                    return 25;
                }},
                'border-width': function(ele) {{
                    return ele.data('isFocus') ? 3 : 1;
                }},
                'border-color': function(ele) {{
                    return ele.data('isFocus') ? '#c0392b' : 'rgba(0,0,0,0.15)';
                }},
            }}
        }},
        {{
            selector: 'edge',
            style: {{
                'width': function(ele) {{
                    const t = ele.data('type');
                    if (t === 'lobbied') return 3;
                    if (t === 'contacted') return 2;
                    return 1;
                }},
                'line-color': function(ele) {{
                    return edgeColors[ele.data('type')] || '#ccc';
                }},
                'target-arrow-color': function(ele) {{
                    return edgeColors[ele.data('type')] || '#ccc';
                }},
                'target-arrow-shape': 'triangle',
                'curve-style': 'bezier',
                'opacity': 0.7,
            }}
        }},
        {{
            selector: ':selected',
            style: {{
                'border-width': 4,
                'border-color': '#2c3e50',
                'line-color': '#2c3e50',
                'target-arrow-color': '#2c3e50',
                'opacity': 1,
            }}
        }}
    ],
    layout: {{
        name: 'fcose',
        animate: false,
        quality: 'proof',
        nodeSeparation: 120,
        idealEdgeLength: 150,
        nodeRepulsion: 8000,
        gravity: 0.25,
        gravityRange: 3.8,
    }}
}});

// --- Fullscreen ---
const wrapper = document.getElementById('graph-wrapper');
const btnFs = document.getElementById('btn-fullscreen');

function toggleFullscreen() {{
    if (wrapper.classList.contains('fullscreen')) {{
        wrapper.classList.remove('fullscreen');
        btnFs.innerHTML = '&#x26F6; Fullscreen';
    }} else {{
        wrapper.classList.add('fullscreen');
        btnFs.innerHTML = '&#x2716; Exit fullscreen';
    }}
    // Resize Cytoscape after layout shift
    setTimeout(() => {{ cy.resize(); cy.fit(undefined, 30); }}, 300);
}}

// ESC to exit fullscreen
document.addEventListener('keydown', function(e) {{
    if (e.key === 'Escape' && wrapper.classList.contains('fullscreen')) {{
        toggleFullscreen();
    }}
}});

// --- Detail panel ---
const panel = document.getElementById('detail-panel');
const panelTitle = document.getElementById('detail-title');
const panelBody = document.getElementById('detail-panel-body');

function openPanel(titleHtml, bodyHtml) {{
    panelTitle.innerHTML = titleHtml;
    panelBody.innerHTML = bodyHtml;
    panel.classList.add('open');
}}

function closePanel() {{
    panel.classList.remove('open');
    cy.elements().unselect();
}}

function escHtml(s) {{
    const d = document.createElement('div');
    d.textContent = s;
    return d.innerHTML;
}}

function badgeHtml(text, cls) {{
    return '<span class="detail-badge ' + cls + '">' + escHtml(text) + '</span>';
}}

function relevanceBadge(rel) {{
    if (rel === 'direct') return badgeHtml('Direct match', 'badge-direct');
    if (rel === 'related') return badgeHtml('Keyword match', 'badge-related');
    return '';
}}

function buildNodeDetail(d) {{
    const type = d.type || 'unknown';
    const label = typeLabels[type] || type;
    let title = escHtml(d.fullLabel || d.label || d.id);
    let body = '<div class="detail-section">';
    body += '<div class="detail-section-title">' + escHtml(label) + '</div>';

    // Key-value properties
    const skip = new Set(['id', 'label', 'fullLabel', 'type', 'isFocus']);
    const kvPairs = [];
    for (const [k, v] of Object.entries(d)) {{
        if (skip.has(k) || !v || v === 'None') continue;
        kvPairs.push([k, v]);
    }}

    if (kvPairs.length > 0) {{
        body += '<dl class="detail-kv">';
        for (const [k, v] of kvPairs) {{
            const label = fieldLabels[k] || k;
            body += '<dt>' + escHtml(label) + '</dt>';
            body += '<dd>' + escHtml(String(v)) + '</dd>';
        }}
        body += '</dl>';
    }}
    body += '</div>';

    // Show connected edges
    const node = cy.getElementById(d.id);
    const edges = node.connectedEdges();
    if (edges.length > 0) {{
        body += '<div class="detail-section">';
        body += '<div class="detail-section-title">Connections (' + edges.length + ')</div>';
        const grouped = {{}};
        edges.forEach(e => {{
            const ed = e.data();
            const t = ed.type || 'unknown';
            if (!grouped[t]) grouped[t] = [];
            const other = ed.source === d.id ? ed.target : ed.source;
            const otherNode = cy.getElementById(other);
            const otherLabel = otherNode.data('fullLabel') || otherNode.data('label') || other;
            const direction = ed.source === d.id ? '&rarr;' : '&larr;';
            let line = direction + ' ' + escHtml(otherLabel);
            if (ed.topic) line += '<br><em style="color:var(--text-light);font-size:0.9em">' + escHtml(ed.topic.substring(0, 120)) + '</em>';
            if (ed.relevance) line += ' ' + relevanceBadge(ed.relevance);
            grouped[t].push(line);
        }});
        for (const [t, items] of Object.entries(grouped)) {{
            const tLabel = typeLabels[t] || t;
            body += '<p style="margin: 8px 0 4px; font-weight:600; font-size:0.85em;">' + escHtml(tLabel) + ' (' + items.length + ')</p>';
            body += '<ul style="list-style:none;padding:0;margin:0;">';
            for (const item of items) {{
                body += '<li style="padding:4px 0;border-bottom:1px solid var(--border);font-size:0.9em;">' + item + '</li>';
            }}
            body += '</ul>';
        }}
        body += '</div>';
    }}

    return {{ title, body }};
}}

function buildEdgeDetail(d) {{
    const type = d.type || 'unknown';
    const tLabel = typeLabels[type] || type;
    const srcNode = cy.getElementById(d.source);
    const tgtNode = cy.getElementById(d.target);
    const srcLabel = srcNode.data('fullLabel') || srcNode.data('label') || d.source;
    const tgtLabel = tgtNode.data('fullLabel') || tgtNode.data('label') || d.target;

    let title = tLabel;
    let body = '';

    // Relationship header
    body += '<div class="detail-section">';
    body += '<div class="detail-section-title">Relationship</div>';
    body += '<p><strong>' + escHtml(srcLabel) + '</strong></p>';
    body += '<p style="color:var(--text-light);margin:4px 0;">&#x2193; ' + escHtml(tLabel) + '</p>';
    body += '<p><strong>' + escHtml(tgtLabel) + '</strong></p>';
    body += '</div>';

    // Relevance badge
    if (d.relevance) {{
        body += '<div class="detail-section">' + relevanceBadge(d.relevance);
        if (d.project_code) body += ' <span style="color:var(--text-light);font-size:0.85em;">' + escHtml(d.project_code) + '</span>';
        body += '</div>';
    }}

    // Properties
    const skip = new Set(['id', 'source', 'target', 'type', 'label', 'relevance', 'project_code']);
    const textFields = new Set(['topic', 'topics', 'topics_sample', 'description']);
    const kvPairs = [];
    const textPairs = [];
    for (const [k, v] of Object.entries(d)) {{
        if (skip.has(k) || !v || v === 'None') continue;
        if (textFields.has(k)) {{
            textPairs.push([k, v]);
        }} else {{
            kvPairs.push([k, v]);
        }}
    }}

    if (kvPairs.length > 0) {{
        body += '<div class="detail-section">';
        body += '<div class="detail-section-title">Properties</div>';
        body += '<dl class="detail-kv">';
        for (const [k, v] of kvPairs) {{
            const label = fieldLabels[k] || k;
            body += '<dt>' + escHtml(label) + '</dt>';
            body += '<dd>' + escHtml(String(v)) + '</dd>';
        }}
        body += '</dl>';
        body += '</div>';
    }}

    // Full text fields in styled blocks
    for (const [k, v] of textPairs) {{
        const label = fieldLabels[k] || k;
        body += '<div class="detail-section">';
        body += '<div class="detail-section-title">' + escHtml(label) + '</div>';
        body += '<div class="detail-text">' + escHtml(String(v)) + '</div>';
        body += '</div>';
    }}

    // Consultation answers
    if (d.answers && Array.isArray(d.answers) && d.answers.length > 0) {{
        body += '<div class="detail-section">';
        body += '<div class="detail-section-title">Consultation answers (' + d.answers.length + ')</div>';
        for (const a of d.answers) {{
            const q = a.question || '(no question text)';
            const ans = a.answer || '';
            body += '<div style="margin-bottom:12px;">';
            body += '<p style="font-weight:600;font-size:0.85em;color:var(--text-light);margin-bottom:4px;">' + escHtml(q) + '</p>';
            body += '<div class="detail-text">' + escHtml(ans) + '</div>';
            body += '</div>';
        }}
        body += '</div>';
    }}

    return {{ title, body }};
}}

// --- Click handlers ---
cy.on('tap', 'node', function(evt) {{
    const d = evt.target.data();
    const {{ title, body }} = buildNodeDetail(d);
    openPanel(title, body);
}});

cy.on('tap', 'edge', function(evt) {{
    const d = evt.target.data();
    const {{ title, body }} = buildEdgeDetail(d);
    openPanel(title, body);
}});

cy.on('tap', function(evt) {{
    if (evt.target === cy) {{
        closePanel();
    }}
}});
</script>

</body>
</html>"""


def main():
    parser = argparse.ArgumentParser(description="Generate HTML report from lobbying data")
    parser.add_argument("--data-dir", required=True, help="Directory with fetched data")
    parser.add_argument("--output", help="Output HTML file (default: <data-dir>/output/report.html)")
    parser.add_argument("--orgs", help="Comma-separated focus org names (default: from graph metadata)")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)

    print("Loading data...", file=sys.stderr)
    case = load_json(data_dir / "case.json")
    graph = load_json(data_dir / "output" / "graph.json")
    consultation = load_json(data_dir / "consultation.json")
    lobbying = load_json(data_dir / "lobbying.json")

    if not graph:
        print("ERROR: graph.json not found. Run build_graph.py first.", file=sys.stderr)
        sys.exit(1)

    focus_orgs = (
        [o.strip() for o in args.orgs.split(",")]
        if args.orgs
        else graph.get("metadata", {}).get("focus_organizations", [])
    )

    if not focus_orgs:
        print("WARNING: No focus organizations specified", file=sys.stderr)

    print(f"Focus organizations: {focus_orgs}", file=sys.stderr)
    print("Rendering report...", file=sys.stderr)

    html_content = render_html(case, graph, consultation, lobbying, focus_orgs)

    out_path = Path(args.output) if args.output else data_dir / "output" / "report.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(f"Report saved to {out_path}", file=sys.stderr)
    print(f"Open in browser: file://{out_path.resolve()}", file=sys.stderr)


if __name__ == "__main__":
    main()
