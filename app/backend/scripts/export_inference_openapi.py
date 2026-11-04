"""Export the ten inference operations as four Nexent-ready OpenAPI groups."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gastromas_api.inference.api import GROUPS, create_app, grouped_openapi


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    app = create_app()
    spec = app.openapi()
    spec["servers"] = [{"url": args.base_url.rstrip("/")}]
    (args.output / "openapi.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n"
    )
    for group in GROUPS:
        (args.output / f"{group}.openapi.json").write_text(
            json.dumps(
                grouped_openapi(app, group, args.base_url), ensure_ascii=False, indent=2
            )
            + "\n"
        )
    print(
        json.dumps(
            {
                "output": str(args.output),
                "groups": list(GROUPS),
                "operations": len(spec["paths"]),
            }
        )
    )


if __name__ == "__main__":
    main()
