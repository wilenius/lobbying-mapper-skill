#!/usr/bin/env python3
"""Fetch legislative case metadata from Hankeikkuna (Government Project Register).

The search endpoint returns a nested structure where core project fields live
under the `kohde` key, milestones under `etapit`, person groups under
`henkiloryhmat`, and legislation details under `lainsaadanto`.

Usage:
    fetch_case.py --tunnus YM057:00/2023 --data-dir data/lobbying/YM057-00-2023/
    fetch_case.py --tunnus YM057:00/2023  # defaults to data/lobbying/<slug>/
"""

import argparse
import json
import re
import sys
from pathlib import Path

import requests

API_BASE = "https://api.hankeikkuna.fi/api/v2"
TIMEOUT = 30


def slugify_tunnus(tunnus: str) -> str:
    """Convert tunnus like 'YM057:00/2023' to filesystem-safe 'YM057-00-2023'."""
    return re.sub(r"[:/]", "-", tunnus)


def search_project(tunnus: str) -> dict | None:
    """Search Hankeikkuna for a project by tunnus."""
    resp = requests.post(
        f"{API_BASE}/kohteet/haku",
        json={"tunnus": [tunnus], "size": 1},
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    results = data.get("result", [])
    if not results:
        return None
    return results[0]


def fetch_persons_for_group(group_uuid: str) -> list[dict]:
    """Fetch persons belonging to a henkilöryhmä (person group)."""
    resp = requests.post(
        f"{API_BASE}/henkilot/haku",
        json={"size": 200},
        timeout=TIMEOUT,
    )
    resp.raise_for_status()
    # The person search API doesn't filter by group, so we return all
    # and let the caller filter if needed
    return resp.json().get("result", [])


def extract_case_summary(project: dict) -> dict:
    """Extract key fields from the nested Hankeikkuna response."""
    kohde = project.get("kohde", {})
    lainsaadanto = project.get("lainsaadanto", {})
    he_tiedot = lainsaadanto.get("heTiedot", {}) if lainsaadanto else {}

    def get_fi(obj):
        if isinstance(obj, dict):
            return obj.get("fi")
        return obj

    summary = {
        "tunnus": kohde.get("tunnus"),
        "uuid": kohde.get("uuid"),
        "type": kohde.get("tyyppi"),
        "title": {
            "fi": get_fi(kohde.get("nimi")),
            "sv": kohde.get("nimi", {}).get("sv") if isinstance(kohde.get("nimi"), dict) else None,
            "en": kohde.get("nimi", {}).get("en") if isinstance(kohde.get("nimi"), dict) else None,
        },
        "alias": {
            "fi": get_fi(kohde.get("alias")),
        },
        "description": {
            "fi": get_fi(kohde.get("kuvaus")),
        },
        "goals": {
            "fi": get_fi(kohde.get("tavoitteet")),
        },
        "situation": {
            "fi": get_fi(kohde.get("tilanne")),
        },
        "status": kohde.get("tila"),
        "preparation_phase": kohde.get("valmisteluvaihe"),
        "start_date": kohde.get("aloitusPaiva"),
        "end_date": kohde.get("valmistumisPaiva"),
        "set_date": kohde.get("asettamisPaiva"),
        "setter_uuid": kohde.get("asettajaUuid"),
        "vn_numbers": kohde.get("asianumerot", []),
        "he_number": None,  # Extracted from heTiedot if available
        "milestones": [],
        "person_groups": [],
        "links": [],
        "legislation": {
            "task_class": lainsaadanto.get("tehtavaluokka") if lainsaadanto else None,
            "urgent": he_tiedot.get("kiireellinen") if he_tiedot else None,
            "constitutional_committee_required": he_tiedot.get("perustuslakivaliokunnanLausuntoVaaditaan"),
            "lapsed": he_tiedot.get("rauennut") if he_tiedot else None,
        },
    }

    # Milestones
    for etappi in project.get("etapit", []):
        milestone = {
            "name": get_fi(etappi.get("nimi")),
            "type": etappi.get("tyyppi"),
            "phase": etappi.get("valmisteluvaihe"),
            "status": etappi.get("vaihe"),
            "start": etappi.get("alku"),
            "end": etappi.get("loppu"),
            "achieved": etappi.get("saavutettu"),
            "description": get_fi(etappi.get("kuvaus")),
        }
        summary["milestones"].append(milestone)

    # Person groups (working groups, etc.)
    for group in project.get("henkiloryhmat", []):
        summary["person_groups"].append({
            "name": get_fi(group.get("nimi")),
            "uuid": group.get("uuid"),
        })

    # Links
    for link in project.get("linkit", []):
        summary["links"].append({
            "title": get_fi(link.get("kuvaus")) if isinstance(link.get("kuvaus"), dict) else link.get("kuvaus"),
            "url": link.get("url"),
        })

    return summary


def main():
    parser = argparse.ArgumentParser(description="Fetch case from Hankeikkuna")
    parser.add_argument("--tunnus", required=True, help="Project code, e.g. YM057:00/2023")
    parser.add_argument("--data-dir", help="Output directory (default: data/lobbying/<slug>/)")
    parser.add_argument("--json", action="store_true", help="Output JSON to stdout instead of file")
    args = parser.parse_args()

    slug = slugify_tunnus(args.tunnus)
    data_dir = Path(args.data_dir) if args.data_dir else Path(f"data/lobbying/{slug}")

    print(f"Searching Hankeikkuna for {args.tunnus}...", file=sys.stderr)
    project = search_project(args.tunnus)

    if not project:
        print(f"ERROR: Project {args.tunnus} not found in Hankeikkuna", file=sys.stderr)
        sys.exit(1)

    kohde = project.get("kohde", {})
    title = kohde.get("nimi", {}).get("fi", "unknown") if isinstance(kohde.get("nimi"), dict) else "unknown"
    uuid = kohde.get("uuid")
    print(f"Found project: {title}", file=sys.stderr)
    print(f"UUID: {uuid}", file=sys.stderr)

    summary = extract_case_summary(project)

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        data_dir.mkdir(parents=True, exist_ok=True)
        out_path = data_dir / "case.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2, ensure_ascii=False)
        print(f"Saved case metadata to {out_path}", file=sys.stderr)

        # Also save raw response
        raw_path = data_dir / "case_raw.json"
        with open(raw_path, "w", encoding="utf-8") as f:
            json.dump(project, f, indent=2, ensure_ascii=False)
        print(f"Saved raw response to {raw_path}", file=sys.stderr)

    # Print summary
    he = summary.get("he_number")
    status = summary.get("status")
    phase = summary.get("preparation_phase")
    n_milestones = len(summary.get("milestones", []))
    n_groups = len(summary.get("person_groups", []))
    print(f"\nCase: {summary['title'].get('fi', 'N/A')}", file=sys.stderr)
    print(f"Status: {status}, Phase: {phase}", file=sys.stderr)
    print(f"HE number: {he or 'Not yet assigned'}", file=sys.stderr)
    print(f"Milestones: {n_milestones}, Person groups: {n_groups}", file=sys.stderr)


if __name__ == "__main__":
    main()
