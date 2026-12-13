"""Rebuild and evaluate a pedestrian-policy candidate from the pinned V3 cache."""

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
import gc
import hashlib
from itertools import pairwise
import json
from pathlib import Path
from random import Random
from statistics import mean, median
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch

from experiments.pedestrian_policy import POLICY_VERSION, node_policy, way_policy

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "routing"
OUT = DATA / "pedestrian-policy"
CACHE_KEY = "ced9175bac87b08bddbc5df74d5aafb25ab6cbf3"
V3 = DATA / "direction-validation"
REPLAY = OUT / "default-walk-replay"
POLICY = OUT / "policy-walk.compact.json"
CENTER = (25.017, 121.539)
LIMITS = (5, 10, 15, 20)
CASES = (
    ("V01", (25.01707906846591, 121.54252205991496), (25.01603910571172, 121.53183809097273), 1300, 18),
    ("V02", (25.01707906846591, 121.54252205991496), (25.018045377999616, 121.53333969586295), 1200, 16),
    ("V03", (25.01802557544975, 121.54011722109686), (25.022472208310848, 121.54292833717741), 750, 11),
)
V03_PAIRS = (
    (12246187708, 12246011981, 1323384217), (12246011981, 12246011983, 1375623378),
    (12246011983, 12250680152, 29235844), (12250680152, 321700378, 29235844),
    (321700378, 631736446, 336475136), (631736446, 631736494, 1375623376),
    (631736494, 631736521, 1330349852),
)


def prune(graph, way_decisions, node_decisions):
    """Remove keyed raw edges before OSMnx can merge any ways or barriers."""
    blocked = {node for node in graph if not node_decisions[node].public_passage}
    counts = Counter()
    additions = defaultdict(set)
    removed = []
    for u, v, key, edge in graph.edges(keys=True, data=True):
        way = edge["osmid"]
        choice = way_decisions[way]
        allowed = choice.backward if edge["reversed"] else choice.forward
        if not allowed or u in blocked or v in blocked:
            removed.append((u, v, key))
            reason = "way_and_node" if not allowed and (u in blocked or v in blocked) else (
                "way" if not allowed else "node"
            )
            counts[reason] += 1
        else:
            additions[u, v].add(way)
    graph.remove_edges_from(removed)
    graph.remove_nodes_from(blocked)
    # Keep isolated allowed nodes through OSMnx's normal truncation pipeline.
    return dict(counts), additions


def _decisions(records, policy):
    return {key: policy(record.get("tags", {})) for key, record in records.items()}


def _audit_counts(decisions):
    groups = Counter(reason for choice in decisions.values() for reason in choice.reasons)
    return dict(reasons=dict(groups), blocked=sum(not d.public_passage for d in decisions.values()),
                restricted=sum(d.public_passage and not (d.forward and d.backward) for d in decisions.values()),
                unknown=sum(d.unknown for d in decisions.values()), total=len(decisions))


def walk_artifact(name):
    if all((V3 / filename).is_file() for filename in ("default-walk.graphml", "default-walk.compact.json")):
        return V3 / name
    return REPLAY / name


def _v3_access_audit(graph, ways, decisions, retained):
    """Classify every V3 access=no edge at source-way/segment granularity."""
    raw_pairs = defaultdict(set)
    for way, record in ways.items():
        for u, v in pairwise(record["nodes"]):
            raw_pairs[way].update(((u, v), (v, u)))
    records = []
    for u, v, key, attrs in graph.edges(keys=True, data=True):
        if "no" not in (attrs["access"] if isinstance(attrs.get("access"), list)
                        else [attrs.get("access")]):
            continue
        osmids = attrs["osmid"] if isinstance(attrs["osmid"], list) else [attrs["osmid"]]
        no_ids = [w for w in osmids if ways[w].get("tags", {}).get("access") == "no"]
        if not no_ids:
            raise ValueError(f"missing access=no provenance for {(u, v, key)}")
        records.append({"edge": [u,v,key], "osmid": osmids,
                        "ways": [{"way": w, "foot": ways[w].get("tags", {}).get("foot"),
                                  "decision": asdict(decisions[w]),
                                  "retained_source_segments": sum(
                                      w in retained.get(pair, ()) for pair in raw_pairs[w]
                                  )}
                                 for w in no_ids]})
    groups = Counter()
    for edge in records:
        states = {item["decision"]["forward"] or item["decision"]["backward"] for item in edge["ways"]}
        groups["mixed" if len(states)>1 else "eligible_foot_exception" if True in states else "blocked"] += 1
    return dict(edges=records, groups=dict(groups))


def build():
    import osmnx as ox
    import requests
    from osmnx import _http, _overpass
    from experiments.export_compact_network import export

    OUT.mkdir(exist_ok=True)
    meta = json.loads((DATA / "metadata.json").read_text())
    source = DATA / "cache" / f"{CACHE_KEY}.json"
    blob = source.read_bytes()
    snapshot = json.loads(blob)
    ways = {e["id"]: e for e in snapshot["elements"] if e["type"] == "way"}
    nodes = {e["id"]: e for e in snapshot["elements"] if e["type"] == "node"}
    way_choices, node_choices = _decisions(ways, way_policy), _decisions(nodes, node_policy)
    settings = meta["settings"]
    call = {k:settings[k] for k in ("dist","dist_type","network_type","simplify","retain_all","truncate_by_edge")}

    requests_seen = []
    def cache_only(data):
        url = settings["overpass_url"].rstrip("/") + "/interpreter"
        url = str(requests.Request("GET",url,params=data).prepare().url)
        if hashlib.sha1(url.encode()).hexdigest() != CACHE_KEY:
            raise ValueError("requested Overpass query differs from pinned cache")
        result = _http._retrieve_from_cache(url)
        if result != snapshot:
            raise ValueError("requested cache missing or changed")
        requests_seen.append(url)
        return result

    original_constructor = ox.graph._create_graph
    audit = {}
    def construct(responses, bidirectional):
        if not bidirectional:
            raise ValueError("expected OSMnx raw candidates in original way order and reverse")
        graph = original_constructor(responses, bidirectional)
        audit["edges_before_policy"] = graph.number_of_edges()
        counts, audit["retained"] = prune(graph, way_choices, node_choices)
        audit["removed_edges"] = counts
        audit["edges_after_policy"] = graph.number_of_edges()
        return graph

    with patch.multiple(ox.settings, cache_folder=DATA / "cache", use_cache=True,
                        requests_timeout=settings["requests_timeout"],
                        overpass_url=settings["overpass_url"], all_oneway=False,
                        bidirectional_network_types=["walk"]), \
         patch.object(_overpass,"_overpass_request",cache_only):
        if walk_artifact("default-walk.graphml").parent == REPLAY:
            baseline = ox.graph.graph_from_point(CENTER, **call)
            REPLAY.mkdir(exist_ok=True)
            reference_meta = {**meta, "nodes": len(baseline), "edges": baseline.number_of_edges(),
                              "settings": {**settings, "bidirectional_network_types": ["walk"]}}
            reference_meta_path = REPLAY / "metadata.json"
            reference_meta_path.write_text(json.dumps(reference_meta, ensure_ascii=False, indent=2))
            reference_graphml = REPLAY / "default-walk.graphml"
            ox.io.save_graphml(baseline,reference_graphml)
            del baseline
            export(reference_graphml,reference_meta_path,REPLAY / "default-walk.compact.json")
        with patch.object(ox.graph,"_create_graph",construct):
            graph = ox.graph.graph_from_point(CENTER, **call)
    if not requests_seen:
        raise ValueError("expected the pinned cached response")

    graphml = OUT / "policy-walk.graphml"
    ox.io.save_graphml(graph,graphml)
    meta["nodes"], meta["edges"] = len(graph), graph.number_of_edges()
    meta["settings"] = {**settings,"bidirectional_network_types":["walk"],"all_oneway":False,
                        "offline_source_cache": source.name,"cache_sha256": hashlib.sha256(blob).hexdigest(),
                        "pedestrian_policy_version": POLICY_VERSION}
    metadata = OUT / "metadata.json"
    metadata.write_text(json.dumps(meta,ensure_ascii=False,indent=2))
    export(graphml,metadata,POLICY)
    retained = audit.pop("retained")
    v3 = ox.io.load_graphml(walk_artifact("default-walk.graphml"))
    access = _v3_access_audit(v3,ways,way_choices,retained)
    evidence = []
    for u,v,w in V03_PAIRS:
        order = ways[w]["nodes"]
        start, end = order.index(u), order.index(v)
        fragment = order[min(start, end):max(start, end) + 1]
        if start > end:
            fragment.reverse()
        evidence.append(dict(
            u=u, v=v, way=w, tags=ways[w]["tags"], decision=asdict(way_choices[w]),
            nodes=fragment,
            blocked_nodes=[n for n in fragment if not node_choices[n].public_passage],
            forward_retained=all(w in retained.get((a, b), ()) for a, b in pairwise(fragment)),
            backward_retained=all(w in retained.get((b, a), ()) for a, b in pairwise(fragment)),
        ))
    return dict(**audit, ways=_audit_counts(way_choices), nodes=_audit_counts(node_choices),
                access_no=access, V03=evidence)


def evaluate():
    import networkx as nx
    from experiments.lightweight_routing import COMPACT_PATH, LightweightRouting, load_compact_network
    from repositories.restaurant_repository import JsonRestaurantRepository
    from services.distance import estimate_walking_minutes, haversine_distance

    restaurants = JsonRestaurantRepository().list_restaurants()
    mock = [(r.latitude,r.longitude) for r in restaurants]
    overview, results, comparisons = {}, {}, {}
    for name,path in (("B", COMPACT_PATH), ("C", walk_artifact("default-walk.compact.json")), ("D", POLICY)):
        graph = load_compact_network(path)
        router = LightweightRouting(graph)
        source = router.snap_coordinates([CENTER])[0]
        weak = sorted(map(len,nx.weakly_connected_components(graph)), reverse=True)
        strong = sorted(map(len,nx.strongly_connected_components(graph)), reverse=True)
        reachable = nx.single_source_dijkstra_path_length(graph,source.node,weight="length")
        mock_results = router.route_batch(CENTER,mock)
        comparisons[name] = {r.id: dict(status=m.status, warnings=m.warnings,
                                         total_m=m.total_m) for r,m in zip(restaurants,mock_results)}
        overview[name] = dict(nodes=len(graph),edges=graph.number_of_edges(), weak_count=len(weak),
                              largest_weak=weak[0], strong_count=len(strong), largest_strong=strong[0],
                              isolated=nx.number_of_isolates(graph),
                              center_node=source.node, center_reachable=len(reachable),
                              mock_status=dict(Counter(m.status for m in mock_results)))
        results[name]={}
        for label,o,d,_,_ in CASES:
            [route]=router.route_batch(o,[d])
            results[name][label]={**asdict(route),"total_m":route.total_m,
                                   "minutes":route.walking_minutes,
                                   "snap_ids":[s.node for s in router.snap_coordinates([o,d])]}
        s, t = results[name]["V03"]["snap_ids"]
        if results[name]["V03"]["status"] == "reachable":
            results[name]["V03"]["path"] = nx.shortest_path(graph,s,t,weight="length")
    results["A"]={}
    for label,o,d,_,_ in CASES:
        straight=haversine_distance(*o,*d)
        results["A"][label]=dict(total_m=straight,minutes=estimate_walking_minutes(straight),
                                  status="straight_estimate",warnings=[])
    metrics={}
    for name, rows in results.items():
        complete=[(rows[label],m,t) for label,_,_,m,t in CASES if rows[label]["total_m"] is not None]
        missing=[label for label in rows if rows[label]["total_m"] is None]
        # Keep missing cases in the threshold denominator. Do not report partial
        # errors as comparable three-case metrics.
        metrics[name] = dict(unavailable=missing, n=len(complete), matches=[
            sum((rows[label]["minutes"] is not None and rows[label]["minutes"]<=limit)==(t<=limit)
                for label,_,_,_,t in CASES) for limit in LIMITS])
        for field, index in (("total_m",1),("minutes",2)):
            distance_errors = [(abs(x[0][field]-x[index]), x[index]) for x in complete]
            metrics[name][field] = dict(
                mae=mean(e for e,_ in distance_errors) if not missing else None,
                mape=mean(e/r*100 for e,r in distance_errors) if not missing else None)
    return dict(graphs=overview, mock=comparisons, routes=results, metrics=metrics)


def worker(path):
    start = perf_counter()
    from experiments.lightweight_routing import LightweightRouting,load_compact_network
    from experiments.benchmark_routing_memory import peak_rss
    router=LightweightRouting(load_compact_network(path))
    cold=(perf_counter()-start)*1000
    points=[tuple(p) for p in json.loads((OUT/"points.json").read_text())]
    if len(points)!=100:
        raise ValueError("expected V3 fixed sample of 100 coordinates")
    router.route_batch(CENTER,points)
    result=dict(cold_ms=cold)
    for name,limit in (("warm_ms",None),("cutoff_ms",1125)):
        samples=[]
        for _ in range(5):
            start=perf_counter()
            router.route_batch(CENTER,points,cutoff=limit)
            samples.append((perf_counter()-start)*1000)
        result[name]=samples
    gc.collect()
    result["peak_mib"]=peak_rss()
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker",type=Path,help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.worker:
        print(json.dumps(worker(args.worker)))
        return
    audit=build()
    analysis=evaluate()
    from experiments.lightweight_routing import load_compact_network
    original=load_compact_network()
    ids=Random(42).sample(sorted(original),100)
    points=[[original.nodes[n]["y"],original.nodes[n]["x"]] for n in ids]
    if (V3/"points.json").is_file() and points != json.loads((V3/"points.json").read_text()):
        raise ValueError("generated seed 42 sample differs from V3")
    (OUT/"points.json").write_text(json.dumps(points))
    paths=(("C",walk_artifact("default-walk.compact.json")),("D",POLICY))
    resources={name:dict(bytes=path.stat().st_size,runs=[]) for name,path in paths}
    for _ in range(5):
        for name,path in paths:
            output=subprocess.check_output([sys.executable,"-m",__spec__.name,"--worker",str(path)],
                                          text=True,timeout=30)
            resources[name]["runs"].append(json.loads(output))
    results=dict(policy=POLICY_VERSION, audit=audit, **analysis, resources=resources)
    (OUT/"results.json").write_text(json.dumps(results,ensure_ascii=False,indent=2))
    print("Saved",OUT/"results.json")


if __name__=="__main__":
    main()
