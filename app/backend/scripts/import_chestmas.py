#!/usr/bin/env python3
"""Validate ChestMAS-Delivery, import an immutable snapshot and build its index."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from gastromas_api.agent.chestmas import import_chestmas_snapshot  # noqa: E402
from gastromas_api.agent.graph import GraphSnapshotError  # noqa: E402
from gastromas_api.agent.retrieval import KnowledgeIndex, RetrievalError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delivery-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=BACKEND_ROOT / "data/chestmas")
    parser.add_argument("--index-dir", type=Path, default=BACKEND_ROOT / "var/chestmas-index")
    args = parser.parse_args()
    try:
        graph = import_chestmas_snapshot(args.delivery_dir, args.output_dir)
        index = KnowledgeIndex.build(args.output_dir, args.index_dir)
    except (GraphSnapshotError, RetrievalError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps({"status": "ready", "domain": graph.domain, "kg_version": graph.version,
                      "nodes": len(graph.nodes), "edges": len(graph.edges), "documents": graph.document_count,
                      "index_counts": index.manifest.counts}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
