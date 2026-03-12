#!/usr/bin/env python3
"""Fetch lobbying activities from Avoimuusrekisteri (Transparency Register).

Searches for organizations by name, fetches their activity notifications,
and optionally filters by topic keywords.

Usage:
    fetch_lobbying.py --orgs "MTK,Energiateollisuus ry" --data-dir data/lobbying/YM057-00-2023/
    fetch_lobbying.py --orgs "MTK" --keywords "alueidenkäyttö,maankäyttö,kaavoitus"
"""

import argparse
import json
import sys
from difflib import SequenceMatcher
from pathlib import Path

import requests

API_BASE = "https://public.api.avoimuusrekisteri.fi"
TIMEOUT = 60  # activity notifications can be slow


def fetch_all_registrations() -> list[dict]:
    """Fetch all register notifications (org registrations)."""
    resp = requests.get(f"{API_BASE}/open-data-register-notification", timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def fetch_activities_by_company(company_id: str) -> list[dict]:
    """Fetch activity notifications for a specific company by Y-tunnus."""
    resp = requests.get(
        f"{API_BASE}/open-data-activity-notification/company/{company_id}",
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()


def fetch_all_activities() -> list[dict]:
    """Fetch all activity notifications. Warning: large dataset, slow."""
    resp = requests.get(f"{API_BASE}/open-data-activity-notification", timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def fetch_targets() -> list[dict]:
    """Fetch all lobbying targets (ministries, parliament units, etc.)."""
    resp = requests.get(f"{API_BASE}/open-data-target/targets", timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def find_orgs(registrations: list[dict], search_names: list[str]) -> list[dict]:
    """Find organizations matching search names. Returns matches with scores."""
    matches = []
    for reg in registrations:
        name = reg.get("companyName", "")
        name_lower = name.lower()
        for search in search_names:
            search_lower = search.lower().strip()
            # Exact match or substring
            if search_lower in name_lower or name_lower in search_lower:
                matches.append({
                    "companyName": name,
                    "companyId": reg.get("companyId"),
                    "searchTerm": search,
                    "matchType": "exact" if search_lower == name_lower else "substring",
                    "score": 1.0 if search_lower == name_lower else 0.9,
                })
            else:
                # Fuzzy match — use higher threshold to avoid false positives
                ratio = SequenceMatcher(None, search_lower, name_lower).ratio()
                if ratio > 0.75:
                    matches.append({
                        "companyName": name,
                        "companyId": reg.get("companyId"),
                        "searchTerm": search,
                        "matchType": "fuzzy",
                        "score": ratio,
                    })
    # Deduplicate by companyId, keep best score
    best = {}
    for m in matches:
        cid = m["companyId"]
        if cid not in best or m["score"] > best[cid]["score"]:
            best[cid] = m
    return sorted(best.values(), key=lambda x: (-x["score"], x["companyName"]))


def classify_topic_relevance(
    topic: dict,
    project_codes: list[str],
    keywords: list[str],
) -> str:
    """Classify a single topic's relevance to the case.

    Returns:
        "direct"  — topic references the exact project code
        "related" — topic matches keywords (but no project code match)
        "none"    — no match
    """
    proj = topic.get("contactTopicProject")
    if isinstance(proj, dict) and proj.get("projectId"):
        pid = proj["projectId"]
        for code in project_codes:
            if pid == code:
                return "direct"

    # Keyword matching on free-text fields
    if keywords:
        parts = []
        for field in ("contactTopicOther", "title"):
            val = topic.get(field)
            if isinstance(val, str):
                parts.append(val)
        if isinstance(proj, dict):
            fi = proj.get("fi", "") or ""
            parts.append(fi)
        topic_text = " ".join(parts).lower()
        keywords_lower = [k.lower().strip() for k in keywords]
        for kw in keywords_lower:
            if kw in topic_text:
                return "related"

    return "none"


def filter_activities_by_relevance(
    activities: list[dict],
    project_codes: list[str],
    keywords: list[str],
) -> list[dict]:
    """Filter activities and tag each topic with its relevance level.

    Only returns activities that have at least one relevant topic.
    Each topic gets a `_relevance` field: "direct", "related", or "none".
    """
    filtered = []
    for act in activities:
        has_relevant = False
        for topic in act.get("topics", []):
            relevance = classify_topic_relevance(topic, project_codes, keywords)
            topic["_relevance"] = relevance
            if relevance in ("direct", "related"):
                has_relevant = True
        if has_relevant:
            filtered.append(act)
    return filtered


def resolve_targets(activities: list[dict], targets_map: dict) -> list[dict]:
    """Enrich activity notifications with target names."""
    for act in activities:
        for topic in act.get("topics", []):
            for ct in topic.get("contactedTargets", []):
                target_id = ct.get("contactedTargetId")
                if target_id and target_id in targets_map:
                    ct["targetName"] = targets_map[target_id]
    return activities


def main():
    parser = argparse.ArgumentParser(description="Fetch lobbying data from Avoimuusrekisteri")
    parser.add_argument("--orgs", required=True, help="Comma-separated org names to search")
    parser.add_argument("--project-codes", help="Comma-separated Hankeikkuna project codes for direct matching (e.g. YM057:00/2023,YM074:00/2023)")
    parser.add_argument("--keywords", help="Comma-separated topic keywords for secondary filtering")
    parser.add_argument("--data-dir", help="Output directory")
    parser.add_argument("--json", action="store_true", help="Output JSON to stdout")
    parser.add_argument("--include-all-activities", action="store_true",
                        help="Include all activities (not just filtered)")
    args = parser.parse_args()

    org_names = [n.strip() for n in args.orgs.split(",")]
    project_codes = [c.strip() for c in args.project_codes.split(",")] if args.project_codes else []
    keywords = [k.strip() for k in args.keywords.split(",")] if args.keywords else []
    data_dir = Path(args.data_dir) if args.data_dir else None

    if not project_codes and not keywords:
        print("WARNING: No --project-codes or --keywords given. All activities will be included.", file=sys.stderr)

    # Step 1: Find organizations
    print("Fetching organization registrations...", file=sys.stderr)
    registrations = fetch_all_registrations()
    print(f"  {len(registrations)} registered organizations", file=sys.stderr)

    org_matches = find_orgs(registrations, org_names)
    if not org_matches:
        print(f"ERROR: No organizations found matching: {org_names}", file=sys.stderr)
        sys.exit(1)

    print(f"\nFound {len(org_matches)} matching organizations:", file=sys.stderr)
    for m in org_matches:
        print(f"  {m['companyName']} (Y-tunnus: {m['companyId']}, "
              f"match: {m['matchType']}, score: {m['score']:.2f})", file=sys.stderr)

    # Step 2: Fetch targets for name resolution
    print("\nFetching lobbying targets...", file=sys.stderr)
    targets = fetch_targets()
    targets_map = {}
    for t in targets:
        fi = t.get("fi", {})
        if fi:
            label = fi.get("organization", "")
            dept = fi.get("department", "")
            if dept and dept != "-":
                label = f"{label} / {dept}"
            targets_map[t["id"]] = label

    # Step 3: Fetch activities per org
    print("\nFetching lobbying activities...", file=sys.stderr)
    result = {
        "organizations": org_matches,
        "keywords": keywords,
        "activities": {},
        "summary": {},
    }

    for org in org_matches:
        cid = org["companyId"]
        name = org["companyName"]
        print(f"  Fetching activities for {name} ({cid})...", file=sys.stderr)

        activities = fetch_activities_by_company(cid)
        activities = resolve_targets(activities, targets_map)
        total = len(activities)

        if (project_codes or keywords) and not args.include_all_activities:
            filtered = filter_activities_by_relevance(activities, project_codes, keywords)
            # Count relevance levels
            direct_count = 0
            related_count = 0
            for act in filtered:
                for topic in act.get("topics", []):
                    r = topic.get("_relevance", "none")
                    if r == "direct":
                        direct_count += 1
                    elif r == "related":
                        related_count += 1
            print(f"    {total} total activities, {len(filtered)} relevant "
                  f"({direct_count} direct, {related_count} keyword)", file=sys.stderr)
            result["activities"][cid] = {
                "companyName": name,
                "total_activities": total,
                "filtered_activities": filtered,
                "all_activities_included": False,
            }
        else:
            print(f"    {total} activities (all included)", file=sys.stderr)
            # Tag all topics as unclassified
            for act in activities:
                for topic in act.get("topics", []):
                    topic["_relevance"] = "unclassified"
            result["activities"][cid] = {
                "companyName": name,
                "total_activities": total,
                "filtered_activities": activities,
                "all_activities_included": True,
            }

        # Summary stats
        all_topics = []
        for act in activities:
            for topic in act.get("topics", []):
                text = topic.get("contactTopicOther") or topic.get("title") or ""
                if isinstance(text, dict):
                    text = text.get("fi", "")
                all_topics.append({
                    "text": text,
                    "type": topic.get("activityType"),
                })
        result["summary"][cid] = {
            "companyName": name,
            "total_activities": total,
            "total_topics": len(all_topics),
        }

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif data_dir:
        data_dir.mkdir(parents=True, exist_ok=True)
        out_path = data_dir / "lobbying.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"\nSaved lobbying data to {out_path}", file=sys.stderr)
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
