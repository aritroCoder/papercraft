"""Durable folder maps, independent of the expiring bibliographic response cache."""

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class SavedMap:
    graph: object
    seeds: set[str]
    fingerprint: str
    saved: float


def folder_key(root):
    return str(Path(root).resolve())


def configuration(seeds, depth, parent_depth=0):
    values = [sorted(seeds), depth]
    if parent_depth:
        values.append(parent_depth)
    return json.dumps(values, separators=(",", ":"))


def library_fingerprint(papers):
    values = sorted((p.path, p.size, p.mtime_ns, p.title, p.authors, p.year) for p in papers)
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


class MapStore:
    def __init__(self, library):
        self.library = library
        with library.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS reference_maps (
                root TEXT NOT NULL, configuration TEXT NOT NULL, payload TEXT NOT NULL,
                saved REAL NOT NULL, used REAL NOT NULL, complete INTEGER NOT NULL,
                PRIMARY KEY (root, configuration)
            )""")

    def save(self, root, seeds, papers, graph):
        if not root or not graph.nodes:
            return False
        key = configuration(seeds, graph.depth, graph.parent_depth)
        payload = {
            "version": 1,
            "seeds": sorted(seeds),
            "fingerprint": library_fingerprint(papers),
            "graph": {
                "nodes": {key: asdict(node) for key, node in graph.nodes.items()},
                "edges": sorted(graph.edges),
                "levels": graph.levels,
                "warnings": graph.warnings,
                "depth": graph.depth,
                "parent_depth": graph.parent_depth,
                "complete": graph.complete,
                "truncated": graph.truncated,
                "interactive": graph.interactive,
            },
        }
        now = time.time()
        with self.library.connect() as db:
            # Cancellation/outages must not destroy the last finished map for these settings.
            db.execute(
                """INSERT INTO reference_maps VALUES (?,?,?,?,?,?)
                ON CONFLICT(root,configuration) DO UPDATE SET
                    payload=excluded.payload,saved=excluded.saved,used=excluded.used,
                    complete=excluded.complete
                WHERE excluded.complete OR NOT reference_maps.complete
                    OR json_extract(reference_maps.payload, '$.graph.truncated') = 1""",
                (folder_key(root), key, json.dumps(payload), now, now, int(graph.complete)),
            )
            return db.execute("SELECT changes()").fetchone()[0] > 0

    def legacy_maps(self, root, papers):
        from papercraft.references import ReferenceGraph, ReferencePaper

        fingerprint = library_fingerprint(papers)
        with self.library.connect() as db:
            rows = db.execute(
                "SELECT payload FROM reference_maps WHERE root=? ORDER BY saved",
                (folder_key(root),),
            ).fetchall()
        for row in rows:
            try:
                payload = json.loads(row["payload"])
                graph = payload["graph"]
                if (
                    payload["version"] != 1
                    or payload["fingerprint"] != fingerprint
                    or graph.get("interactive")
                ):
                    continue
                nodes = {key: ReferencePaper(**value) for key, value in graph["nodes"].items()}
                edges = {
                    (source, target)
                    for source, target in graph["edges"]
                    if source in nodes and target in nodes
                }
                yield ReferenceGraph(nodes=nodes, edges=edges)
            except (ValueError, TypeError, KeyError):
                continue

    def load(self, root, seeds=None, depth=None, parent_depth=0):
        from papercraft.references import ReferenceGraph, ReferencePaper

        if not root:
            return None
        root = folder_key(root)
        with self.library.connect() as db:
            if seeds is None:
                rows = db.execute(
                    "SELECT * FROM reference_maps WHERE root=? ORDER BY used DESC", (root,)
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM reference_maps WHERE root=? AND configuration=?",
                    (root, configuration(seeds, depth, parent_depth)),
                ).fetchall()
        for row in rows:
            try:
                payload = json.loads(row["payload"])
                if payload["version"] != 1:
                    continue
                data = payload["graph"]
                parents = data.get("parent_depth", 0)
                if (
                    not 1 <= data["depth"] <= 4
                    or not isinstance(parents, int)
                    or not 0 <= parents <= 2
                ):
                    continue
                nodes = {}
                for key, value in data["nodes"].items():
                    node = ReferencePaper(**{**value, "local_paths": tuple(value["local_paths"])})
                    if key != node.id:
                        raise ValueError("Invalid node identity")
                    nodes[key] = node
                levels = data["levels"]
                if set(levels) != set(nodes) or any(
                    not isinstance(level, int) or not -parents <= level <= data["depth"]
                    for level in levels.values()
                ):
                    continue
                edges = {tuple(edge) for edge in data["edges"]}
                if any(len(edge) != 2 or any(p not in nodes for p in edge) for edge in edges):
                    continue
                graph = ReferenceGraph(
                    nodes,
                    edges,
                    levels,
                    [
                        "Rebuild this saved map to include references beyond its old limits."
                        if warning.startswith("Map limit reached.")
                        else warning
                        for warning in data["warnings"]
                    ],
                    data["depth"],
                    data["complete"],
                    data["truncated"],
                    interactive=data.get("interactive", False),
                    parent_depth=parents,
                )
                saved = SavedMap(graph, set(payload["seeds"]), payload["fingerprint"], row["saved"])
                with self.library.connect() as db:
                    db.execute(
                        "UPDATE reference_maps SET used=? WHERE root=? AND configuration=?",
                        (time.time(), root, row["configuration"]),
                    )
                return saved
            except (ValueError, TypeError, KeyError):
                continue  # An old/corrupt snapshot never prevents opening the library.
        return None
