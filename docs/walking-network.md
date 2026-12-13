# Walking Network Routing &amp; Performance

## Problem

"Within 15 minutes' walk" is the most important filter for students, but straight-line distance is a
poor proxy on and around campus. Buildings, fences, crossings and one-way streets add detours. A full GIS stack (OSMnx, GeoPandas, Shapely, pyproj) is also heavy for a
512 MiB container that must start quickly from zero.

The engine therefore had to:

- estimate walking distance more accurately than straight lines;
- fit in memory and start fast on Cloud Run;
- answer all candidates for one request in milliseconds;
- report clearly when a destination is unreachable or a location cannot be placed on the graph.

## Design decisions

| Decision | Reason |
|---|---|
| Build the graph offline with OSMnx; ship a compact JSON with nodes, directed edges and lengths | The runtime needs only NetworkX, NumPy and SciPy. No GIS stack in the image |
| Keep every node and edge direction; keep only the shortest parallel edge per ordered pair | Shortest paths and reachability stay identical while the file shrinks |
| Nearest-node lookup with a SciPy `cKDTree` on 3-D unit-sphere coordinates | Chord length is monotonic in great-circle distance, so the nearest node is exact and fast |
| One single-source Dijkstra per request, with a distance cutoff | All candidates are answered by one search from the user's location |
| Explicit result states instead of silent fallbacks | `ok`, `beyond_cutoff`, `snap_too_far`, `unreachable`, `unreachable_or_beyond_cutoff`, `network_unavailable` |
| Verify the asset by a content checksum at load | Prevents running with an unapproved or corrupted graph |
| Choose network **C** (OSMnx default `walk` profile) | Best agreement with reference routes among the tested candidates (below) |

## Implementation

```mermaid
flowchart LR
    subgraph Offline[Offline build · experiments/]
        O[OSM Overpass<br>2.5 km box around NTU] --> X[OSMnx walk graph<br>GraphML]
        X --> CJ[Compact JSON export<br>checksum + metadata]
    end
    subgraph Runtime[Runtime · services/walking_network.py]
        CJ --> G[NetworkX DiGraph]
        CJ --> K[cKDTree index<br>isolated nodes excluded]
        Q[origin + candidates] --> K
        K --> DJ[1 × Dijkstra with cutoff]
        G --> DJ
        DJ --> R[distance, minutes, status per restaurant]
    end
```

- **Distance** = straight-line connector from the origin to its nearest node + graph distance +
  connector from the restaurant's nearest node. Walking time uses 75 m/min.
- **Snap threshold** = 150 m. Beyond that, the result is `snap_too_far` and names which end failed.
- **Cutoff**: the search stops at the walking limit, widened by one floating-point step. Final
  inclusion is decided on the unrounded total.
- The graph and index are loaded once per process and per asset path, then reused. The distance
  provider is injected into the recommender (`DISTANCE_METHOD=haversine | walking_network`), so the
  recommendation code does not depend on the routing implementation.

## Validation

1. **Equivalence of the compact format.** Every node, coordinate and directed endpoint pair was compared
   with the source GraphML. Full shortest-path maps from 10 seeded origins matched exactly: 19,462
   reachable nodes each, with a maximum difference of 0 m.
2. **Root-cause analysis of a bad route.** One reference route (V03) came out 1,673 m on the first graph
   versus about 750 m in Google Maps. Replaying the same Overpass cache showed the proof of concept had
   overridden OSMnx's default so that ordinary one-way streets also restricted pedestrians. Restoring
   the default (network C) brought V03 to 877 m.
3. **External comparison.** Four methods were compared against Valhalla on 8 public routes, and
   separately against 3 Google Maps phone screenshots:
   - A · straight line;
   - B · the original directed graph;
   - C · the OSMnx `walk` default;
   - D · a stricter custom pedestrian-access policy.
4. **Integration tests** use offline micro-graphs: snap failures, isolated nodes, unreachable
   components, cutoff boundaries, corrupted assets and no silent fallback.

## Results

**Accuracy against Valhalla reference routes**: the 7 routes where every method returned a result.

| Method | Coverage | Distance MAE / MAPE | Time MAE / MAPE |
|---|---:|---:|---:|
| A · straight line | 8 / 8 | 220.35 m / 24.00% | 2.18 min / 19.04% |
| B · original directed graph | 8 / 8 | 296.04 m / 34.61% | 4.00 min / 39.09% |
| **C · OSMnx `walk` (production)** | 8 / 8 | **78.46 m / 8.70%** | **1.00 min / 9.48%** |
| D · strict pedestrian policy | 7 / 8 | 117.56 m / 13.66% | 1.62 min / 15.72% |

Against the three Google Maps screenshots, C matched the 5/10/15/20-minute threshold decision in
11 of 12 cases; straight-line distance matched in 9 of 12.

**Lighter runtime.** One benchmark batch on graph B: same GraphML, 5 fresh processes, medians.

| | Full OSMnx stack | Compact runtime |
|---|---:|---:|
| Graph file | 19.97 MiB GraphML | **2.78 MiB** JSON (−86%) |
| Peak RSS | 511.00 MiB | **122.48 MiB** (−76%) |
| Cold-ready (import + load + index) | 1,935 ms | **307 ms** |
| Warm nearest-node lookup, 101 points | 15.52 ms | **0.44 ms** |
| Warm 100-destination batch, 1,125 m cutoff | 22.01 ms | **3.61 ms** |

**Production graph C in the recommendation engine.** Separate integration measurement.

| Metric | Value |
|---|---:|
| Nodes / directed edges / isolated nodes excluded from the index | 20,019 / 56,261 / 16 |
| Compact JSON | 2.98 MiB |
| First initialization | 491.80 ms |
| Process peak RSS | 138.00 MiB |
| 100-destination warm batch (no cutoff / 1,125 m) | 19.33 ms / 4.24 ms |
| Full recommendation on 30 mock restaurants, 5–20 min limits | 1.17–7.16 ms |

All three resource targets were met: peak RSS under 250 MiB, file under 5 MiB, warm 100-point batch
under 100 ms. The figures above come from different experiment batches. Each table should be read
on its own; values are not comparable across tables.

## Limitations

- Validation used reference routing engines (Valhalla) and three phone screenshots. **No on-site
  walking measurements** were made, and Valhalla also uses OSM data, so agreement does not
  independently validate the map.
- Network C ignores some explicit pedestrian restrictions (`oneway:foot`, gates, `access=no`). The
  stricter policy D handles them but disconnects parts of the graph, so it stays experimental.
- Some restaurants use building centroids or address points rather than entrances.
- Benchmarks ran locally on macOS ARM64 with Python 3.13. On Cloud Run, the only check was that the
  startup probe succeeds on the first attempt.
- Map data © OpenStreetMap contributors (ODbL). The generated graph is a derived database; check
  ODbL obligations before redistributing it.

The build, export and benchmark code is in [`experiments/`](../experiments) and the runtime in
[`services/walking_network.py`](../services/walking_network.py). The validation scripts, route
cases and full experiment logs stay in the team's private project repository, because they include
Google Maps lookups and catalog data that are not cleared for redistribution.
