"""Start the local inference service using a private JSON environment file."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    values = json.loads(args.env_file.read_text())
    if not isinstance(values, dict) or any(
        not isinstance(k, str) or not isinstance(v, str) for k, v in values.items()
    ):
        raise ValueError("environment file must contain string values")
    if any(not k.startswith(("INFERENCE_", "GASTROMAS_", "DEEPSEEK_")) for k in values):
        raise ValueError("unsupported environment name")
    os.environ.update(values)
    import uvicorn

    uvicorn.run(
        "gastromas_api.inference.main:app",
        host=args.host,
        port=args.port,
        access_log=False,
    )


if __name__ == "__main__":
    main()
