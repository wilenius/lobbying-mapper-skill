#!/usr/bin/env python3
"""Export lobbying graph to analysis/visualization formats.

Converts the JSON graph to GraphML (Gephi), GEXF, or Cytoscape JSON.

Usage:
    export_graph.py --graph data/lobbying/YM057-00-2023/output/graph.json --format graphml
    export_graph.py --graph graph.json --format cytoscape
    export_graph.py --graph graph.json --format all
"""

import argparse
import json
import sys
from pathlib import Path

import networkx as nx


def load_graph(path: Path) -> tuple[dict, nx.MultiDiGraph]:
    """Load JSON graph and convert to NetworkX MultiDiGraph (supports parallel edges)."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    G = nx.MultiDiGraph()

    for node in data.get("nodes", []):
        nid = node["id"]
        attrs = {
            "label": node.get("label", nid),
            "node_type": node.get("type", "unknown"),
        }
        # Flatten props (GraphML needs flat attributes)
        for k, v in node.get("props", {}).items():
            if v is not None and not isinstance(v, (dict, list)):
                attrs[k] = str(v)
        G.add_node(nid, **attrs)

    for edge in data.get("edges", []):
        attrs = {
            "edge_type": edge.get("type", "unknown"),
        }
        for k, v in edge.get("props", {}).items():
            if v is not None and not isinstance(v, (dict, list)):
                attrs[k] = str(v)
        G.add_edge(edge["source"], edge["target"], **attrs)

    return data, G


def export_graphml(G: nx.MultiDiGraph, path: Path):
    """Export to GraphML format (Gephi, yEd, etc.)."""
    nx.write_graphml(G, str(path), encoding="utf-8")
    print(f"Exported GraphML to {path}", file=sys.stderr)


def export_gexf(G: nx.MultiDiGraph, path: Path):
    """Export to GEXF format (Gephi)."""
    nx.write_gexf(G, str(path), encoding="utf-8")
    print(f"Exported GEXF to {path}", file=sys.stderr)


def export_cytoscape(data: dict, path: Path):
    """Export to Cytoscape.js JSON format (web visualization)."""
    elements = {"nodes": [], "edges": []}

    for node in data.get("nodes", []):
        cy_node = {
            "data": {
                "id": node["id"],
                "label": node.get("label", node["id"]),
                "type": node.get("type", "unknown"),
                **{k: v for k, v in node.get("props", {}).items()
                   if v is not None and not isinstance(v, (dict, list))},
            }
        }
        elements["nodes"].append(cy_node)

    for i, edge in enumerate(data.get("edges", [])):
        cy_edge = {
            "data": {
                "id": f"e{i}",
                "source": edge["source"],
                "target": edge["target"],
                "type": edge.get("type", "unknown"),
                **{k: v for k, v in edge.get("props", {}).items()
                   if v is not None and not isinstance(v, (dict, list))},
            }
        }
        elements["edges"].append(cy_edge)

    output = {
        "metadata": data.get("metadata", {}),
        "elements": elements,
    }

    with open(path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    print(f"Exported Cytoscape JSON to {path}", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Export lobbying graph")
    parser.add_argument("--graph", required=True, help="Path to graph.json")
    parser.add_argument("--format", required=True,
                        choices=["graphml", "gexf", "cytoscape", "all"],
                        help="Export format")
    parser.add_argument("--output-dir", help="Output directory (default: same as graph)")
    args = parser.parse_args()

    graph_path = Path(args.graph)
    out_dir = Path(args.output_dir) if args.output_dir else graph_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    stem = graph_path.stem  # e.g., "graph"

    print(f"Loading graph from {graph_path}...", file=sys.stderr)
    data, G = load_graph(graph_path)
    print(f"  {G.number_of_nodes()} nodes, {G.number_of_edges()} edges", file=sys.stderr)

    formats = ["graphml", "gexf", "cytoscape"] if args.format == "all" else [args.format]

    for fmt in formats:
        if fmt == "graphml":
            export_graphml(G, out_dir / f"{stem}.graphml")
        elif fmt == "gexf":
            export_gexf(G, out_dir / f"{stem}.gexf")
        elif fmt == "cytoscape":
            export_cytoscape(data, out_dir / f"{stem}.cytoscape.json")

    print("Done.", file=sys.stderr)


if __name__ == "__main__":
    main()
