#!/usr/bin/env python3
"""Build the deterministic local GastroMAS knowledge index."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from gastromas_api.agent.retrieval import KnowledgeIndex, RetrievalError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a verified, same-space local GastroMAS knowledge index."
    )
    parser.add_argument("--kg-dir", type=Path, required=True)
    parser.add_argument("--index-dir", type=Path, required=True)
    args = parser.parse_args()

    started = time.perf_counter()
    try:
        index = KnowledgeIndex.build(args.kg_dir, args.index_dir)
    except RetrievalError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "status": "built",
                "version": index.manifest.version,
                "embedder": index.manifest.embedder,
                "vector_dimension": index.manifest.vector_dimension,
                "counts": index.manifest.counts,
                "elapsed_seconds": round(time.perf_counter() - started, 3),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
