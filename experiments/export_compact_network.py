"""Export the existing OSMnx GraphML without downloading or changing it."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import networkx as nx

from experiments.lightweight_routing import (
    COMPACT_PATH, CRS, DIRECTORY, FORMAT_VERSION, validate_coordinate, validate_length,
)

GRAPHML = DIRECTORY / "walking_network.graphml"


def compact_network(graph: nx.MultiDiGraph, provenance: dict) -> dict:
    if not isinstance(graph, nx.MultiDiGraph) or not graph or str(graph.graph.get("crs")).upper() != CRS:
        raise ValueError("expected a nonempty EPSG:4326 MultiDiGraph")
    nodes = []
    for node, attributes in graph.nodes(data=True):
        if type(node) is not int:
            raise ValueError("invalid node ID")
        latitude, longitude = attributes.get("y"), attributes.get("x")
        validate_coordinate(latitude, longitude)
        nodes.append([node, latitude, longitude])

    lengths = {}
    for source, target, attributes in graph.edges(data=True):
        if source not in graph or target not in graph:
            raise ValueError("invalid edge endpoint")
        length = attributes.get("length")
        validate_length(length)
        pair = (source, target)
        lengths[pair] = min(length, lengths.get(pair, length))

    return {
        "format_version": FORMAT_VERSION,
        "metadata": {
            **provenance,
            "format_version": FORMAT_VERSION,
            "crs": CRS,
            "directed": True,
            "original_nodes": len(nodes),
            "original_edges": graph.number_of_edges(),
            "compact_nodes": len(nodes),
            "compact_edges": len(lengths),
            "merged_parallel_edges": graph.number_of_edges() - len(lengths),
            "parallel_edge_rule": "minimum length per ordered pair",
        },
        "nodes": nodes,
        "edges": [[source, target, length] for (source, target), length in lengths.items()],
    }


def sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def write_compact(payload: dict, destination: Path) -> None:
    temporary_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent,
                                delete=False) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(payload, temporary, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        temporary_path.replace(destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def export(graphml: Path, metadata_path: Path, destination: Path) -> None:
    import osmnx as ox

    if destination.resolve() in {graphml.resolve(), metadata_path.resolve()}:
        raise ValueError("compact output must differ from its inputs")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict) or str(metadata.get("crs")).upper() != CRS:
        raise ValueError("expected EPSG:4326 source metadata")
    if any(not isinstance(metadata.get(key), str) or not metadata[key].strip()
           for key in ("source", "attribution", "downloaded_at")):
        raise ValueError("missing source, attribution, or download time")
    if datetime.fromisoformat(metadata["downloaded_at"]).utcoffset() is None:
        raise ValueError("download time must include a timezone")
    settings = metadata.get("settings")
    if not isinstance(settings, dict) or settings.get("network_type") != "walk":
        raise ValueError("expected walk download settings")
    validate_length(settings.get("dist"))
    if settings["dist"] == 0:
        raise ValueError("download distance must be positive")
    center = [metadata["center_latitude"], metadata["center_longitude"]]
    validate_coordinate(*center)
    digest = sha256(graphml)
    # Read the original edge lengths, then omit geometry and tags from the export.
    graph = ox.io.load_graphml(graphml)
    if (len(graph), graph.number_of_edges()) != (metadata["nodes"], metadata["edges"]):
        raise ValueError("source GraphML counts differ from metadata")
    if sha256(graphml) != digest:
        raise ValueError("source GraphML changed during export")
    payload = compact_network(graph, {
        "source": metadata["source"],
        "license": "ODbL-1.0",
        "attribution": metadata["attribution"],
        "graphml_sha256": digest,
        "downloaded_at": metadata["downloaded_at"],
        "download_settings": settings,
        "center": center,
        "converted_at": datetime.now(timezone.utc).isoformat(),
    })
    write_compact(payload, destination)
    print(json.dumps(payload["metadata"], ensure_ascii=False, indent=2))
    print(f"{destination.stat().st_size:,} bytes")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graphml", type=Path, default=GRAPHML)
    parser.add_argument("--metadata", type=Path, default=DIRECTORY / "metadata.json")
    parser.add_argument("--output", type=Path, default=COMPACT_PATH)
    args = parser.parse_args()
    try:
        export(args.graphml, args.metadata, args.output)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
