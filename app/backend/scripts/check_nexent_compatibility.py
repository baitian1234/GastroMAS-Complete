"""Check the exported APIs with the deployed Nexent FastMCP converter version.

FastMCP is optional and must be installed in a separate environment, for example:
  python3 -m venv /tmp/chestmas-mcp-check
  /tmp/chestmas-mcp-check/bin/pip install fastmcp==2.14.7 httpx==0.28.1
  /tmp/chestmas-mcp-check/bin/python app/backend/scripts/check_nexent_compatibility.py

Add --live-base-url http://127.0.0.1:8001 --key-file /private/path/config.json
to exercise the real local kg_only service through in-process MCP clients. The
JSON key file must contain INFERENCE_API_KEY; the key is never written to the
report. Live checks create fresh synthetic case rounds in the service's store.
The live image check expects the image model to be disabled. No backend runtime
dependencies are upgraded, no remote Nexent configuration is changed, and the
report contains only schema metadata and synthetic verification counts.

Nexent's inspected adapter uses a 120-second HTTP timeout and mounts services
under service_name, yielding <service_name>_<operationId> MCP tool names.
"""

from __future__ import annotations

import argparse
import asyncio
from contextlib import AsyncExitStack
from datetime import UTC, datetime
import hashlib
import importlib.metadata
import ipaddress
import json
import os
from pathlib import Path
import platform
import sys
from urllib.parse import urlsplit
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[3]
FAST_MCP_VERSION = "2.14.7"
HTTP_TIMEOUT_SECONDS = 120.0
GROUPS = {
    "case-data": ("M1case_data", ("extract_text", "infer_images")),
    "graph-engine": (
        "M2graph_engine",
        ("map_evidence_nodes", "expand_reasoning_paths"),
    ),
    "cross-layer-reasoning": ("M4cross_layer_reasoning", ("infer_cross_layer",)),
    "critic-verification": (
        "M3critic_verification",
        (
            "get_case_run",
            "critic_review",
            "verify_support",
            "need_more_info",
            "get_missing_info",
        ),
    ),
}
PNG_BASE64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="


class CompatibilityError(RuntimeError):
    """Failure messages contain check names only, never private credentials."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CompatibilityError(message)


def resolve_schema(spec: dict, schema: dict) -> dict:
    visited = set()
    while "$ref" in schema:
        ref = schema["$ref"]
        require(
            ref.startswith("#/") and ref not in visited, "Unsupported schema reference"
        )
        visited.add(ref)
        schema = spec
        for part in ref[2:].split("/"):
            schema = schema[part.replace("~1", "/").replace("~0", "~")]
    return schema


def check_local_references(value) -> None:
    if isinstance(value, dict):
        if "$ref" in value:
            require(
                value["$ref"].startswith("#/"),
                "External schema references are unsupported",
            )
        for child in value.values():
            check_local_references(child)
    elif isinstance(value, list):
        for child in value:
            check_local_references(child)


def live_key(args) -> str:
    parsed = urlsplit(args.live_base_url)
    require(
        parsed.scheme in {"http", "https"}
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment,
        "Invalid local service URL",
    )
    try:
        loopback = ipaddress.ip_address(parsed.hostname or "").is_loopback
    except ValueError:
        loopback = parsed.hostname == "localhost"
    require(loopback, "Live compatibility checks must target a loopback service")
    if args.key_file is not None:
        key = json.loads(args.key_file.read_text())["INFERENCE_API_KEY"]
    else:
        key = os.environ.get("INFERENCE_API_KEY", "")
    require(
        isinstance(key, str) and len(key) >= 32,
        "A configured API key is required for live checks",
    )
    return key


async def check_exports(args) -> dict:
    try:
        import httpx
        from fastmcp import Client, FastMCP
        from jsonschema import Draft202012Validator
    except ImportError:
        raise CompatibilityError(
            "Install FastMCP 2.14.7 and httpx in an isolated checker environment"
        ) from None

    version = importlib.metadata.version("fastmcp")
    require(version == FAST_MCP_VERSION, f"Expected FastMCP {FAST_MCP_VERSION}")
    key = (
        live_key(args)
        if args.live_base_url
        else "synthetic-checker-key-not-used-for-network"
    )
    base_url = (
        args.live_base_url.rstrip("/")
        if args.live_base_url
        else "http://synthetic.invalid"
    )
    report = {
        "checked_at": datetime.now(UTC).isoformat(),
        "fastmcp_version": version,
        "python_version": platform.python_version(),
        "converter": "FastMCP.from_openapi(openapi_spec, client, name)",
        "http_timeout_seconds": HTTP_TIMEOUT_SECONDS,
        "service_mount_naming": "<service_name>_<operationId>",
        "auth_header": "X-API-Key",
        "auth_is_tool_argument": False,
        "route_overrides": False,
        "groups": [],
        "live_api_checked": bool(args.live_base_url),
        "external_model_called": False,
    }
    async with AsyncExitStack() as stack:
        root_mcp = FastMCP("ChestMAS_Nexent_compatibility")
        operation_names = {}
        for group, (service_name, expected_operations) in GROUPS.items():
            path = args.schema_dir / f"{group}.openapi.json"
            raw = path.read_bytes()
            spec = json.loads(raw)
            check_local_references(spec)
            require(spec["openapi"].startswith("3."), f"{group}: OpenAPI 3.x required")
            schemes = spec.get("components", {}).get("securitySchemes", {})
            auth_schemes = {
                name
                for name, definition in schemes.items()
                if definition.get("type") == "apiKey"
                and definition.get("in") == "header"
                and definition.get("name") == "X-API-Key"
            }
            require(bool(auth_schemes), f"{group}: X-API-Key security scheme missing")
            operations = {
                operation["operationId"]: operation
                for item in spec["paths"].values()
                for method, operation in item.items()
                if method.lower()
                in {"get", "post", "put", "patch", "delete", "head", "options"}
            }
            require(
                set(operations) == set(expected_operations),
                f"{group}: unexpected operation IDs",
            )
            spec["servers"] = [{"url": base_url}]
            transport = (
                None
                if args.live_base_url
                else httpx.MockTransport(
                    lambda _request: httpx.Response(
                        503, json={"code": "SCHEMA_CHECK_ONLY"}
                    )
                )
            )
            http_client = await stack.enter_async_context(
                httpx.AsyncClient(
                    base_url=base_url,
                    timeout=HTTP_TIMEOUT_SECONDS,
                    headers={"X-API-Key": key},
                    transport=transport,
                    trust_env=False,
                )
            )
            server = FastMCP.from_openapi(
                openapi_spec=spec, client=http_client, name=service_name
            )
            tools = await server.get_tools()
            require(
                set(tools) == set(expected_operations),
                f"{group}: tool conversion mismatch",
            )
            tool_records = []
            for name, tool in tools.items():
                operation = operations[name]
                security = operation.get("security", spec.get("security", []))
                require(
                    any(
                        auth_schemes.intersection(requirement)
                        for requirement in security
                    ),
                    f"{name}: operation lacks authentication",
                )
                Draft202012Validator.check_schema(tool.parameters)
                body = resolve_schema(
                    spec,
                    operation["requestBody"]["content"]["application/json"]["schema"],
                )
                fields = set(tool.parameters.get("properties", {}))
                require(
                    fields == set(body.get("properties", {})),
                    f"{name}: request body was not flattened",
                )
                require(
                    all(
                        field.lower().replace("_", "-")
                        not in {"x-api-key", "api-key", "apikey"}
                        for field in fields
                    ),
                    f"{name}: API key exposed as a tool argument",
                )
                require(
                    set(tool.parameters.get("required", []))
                    == set(body.get("required", [])),
                    f"{name}: required fields changed during conversion",
                )
                encoded_schema = json.dumps(
                    tool.parameters, sort_keys=True, separators=(",", ":")
                ).encode()
                tool_records.append(
                    {
                        "operation_id": name,
                        "mounted_tool_name": f"{service_name}_{name}",
                        "input_fields": sorted(fields),
                        "required_fields": sorted(tool.parameters.get("required", [])),
                        "input_schema_sha256": hashlib.sha256(
                            encoded_schema
                        ).hexdigest(),
                        "body_flattened": True,
                        "schema_validated": True,
                    }
                )
                operation_names[name] = f"{service_name}_{name}"
            root_mcp.mount(server, service_name)
            report["groups"].append(
                {
                    "group": group,
                    "service_name": service_name,
                    "schema_file": path.name,
                    "schema_sha256": hashlib.sha256(raw).hexdigest(),
                    "openapi_version": spec["openapi"],
                    "tool_count": len(tools),
                    "tools": sorted(
                        tool_records, key=lambda item: item["operation_id"]
                    ),
                    "passed": True,
                }
            )
        mounted = await root_mcp.get_tools()
        require(
            set(mounted) == set(operation_names.values()), "Mounted tool names changed"
        )
        report["total_tools"] = len(mounted)
        require(report["total_tools"] == 10, "Expected ten inference tools")
        if args.live_base_url:
            async with Client(root_mcp) as mcp_client:
                report["live_checks"] = await check_live(
                    mcp_client, operation_names, http_client
                )
        report["passed"] = True
    return report


async def check_live(client, names: dict, http_client) -> dict:
    response = await http_client.get("/health/ready")
    require(response.status_code == 200, "Local service is not ready")
    ready = response.json()
    require(
        ready.get("mode") == "kg_only", "Live compatibility checks require kg_only mode"
    )
    kg_version = ready["kg_version"]
    checks = []

    async def call(operation, arguments, expected_error=None):
        result = await client.call_tool(
            names[operation],
            arguments,
            timeout=HTTP_TIMEOUT_SECONDS,
            raise_on_error=False,
        )
        if expected_error:
            text = " ".join(getattr(item, "text", "") for item in result.content)
            require(
                result.is_error and expected_error in text,
                f"{operation}: expected error not returned",
            )
            checks.append(
                {
                    "operation": operation,
                    "expected_error": expected_error,
                    "passed": True,
                }
            )
            return None
        require(not result.is_error, f"{operation}: MCP call failed")
        output = result.structured_content
        require(
            isinstance(output, dict),
            f"{operation}: structured object response required",
        )
        checks.append({"operation": operation, "passed": True})
        return output

    case_id = "mcp-compat-" + uuid4().hex[:16]
    text = "咳嗽、呼吸困难，影像报告提示肺实变，无胸腔积液。"
    extracted = await call(
        "extract_text", {"source_id": "synthetic-text", "text": text}
    )
    require(
        extracted["text"] == text and bool(extracted["segments"]),
        "Original text/source spans changed",
    )
    evidence = [
        {
            "evidence_id": "obs-cough",
            "name": "cough",
            "source_span": "咳嗽",
            "source_id": "synthetic-text",
            "polarity": "positive",
        },
        {
            "evidence_id": "obs-dyspnea",
            "name": "dyspnea",
            "source_span": "呼吸困难",
            "source_id": "synthetic-text",
            "polarity": "positive",
        },
        {
            "evidence_id": "obs-consolidation",
            "name": "consolidation",
            "source_span": "肺实变",
            "source_id": "synthetic-text",
            "polarity": "positive",
        },
        {
            "evidence_id": "obs-effusion",
            "name": "pleural effusion",
            "source_span": "无胸腔积液",
            "source_id": "synthetic-text",
            "polarity": "negative",
        },
    ]
    mapping = {
        "request_id": "map-" + case_id,
        "case_id": case_id,
        "kg_version": kg_version,
        "case_text": text,
        "evidence": evidence,
    }
    run = await call("map_evidence_nodes", mapping)
    require(
        run["revision"] == 1 and run["round_number"] == 1,
        "Initial round/revision mismatch",
    )
    require(
        len(run["mapped_evidence"]) == 4 and not run["unmapped_evidence_ids"],
        "Synthetic evidence failed to map",
    )
    require(
        any(
            item["evidence_id"] == "obs-effusion" and item["polarity"] == "negative"
            for item in run["mapped_evidence"]
        ),
        "Negative observation polarity lost",
    )
    query = {"run_id": run["run_id"], "kg_version": kg_version}
    await call(
        "infer_cross_layer",
        {
            **query,
            "request_id": "early-" + case_id,
            "expected_revision": 1,
            "source_layer": "Mechanism",
            "target_layer": "Decision",
        },
        "STAGE_ORDER_INVALID",
    )
    contexts = {}
    revisions = [1]
    for source, target in (("Evidence", "Mechanism"), ("Mechanism", "Decision")):
        layers = {"source_layer": source, "target_layer": target}
        context = await call("expand_reasoning_paths", {**query, **layers})
        require(bool(context["paths"]), f"{source} to {target}: support paths missing")
        contexts[f"{source}_to_{target}"] = len(context["paths"])
        command = {
            **query,
            **layers,
            "request_id": source.lower() + "-" + case_id,
            "expected_revision": run["revision"],
        }
        run = await call("infer_cross_layer", command)
        require(
            run["revision"] == command["expected_revision"] + 1,
            "Stage revision did not advance",
        )
        revisions.append(run["revision"])
        if source == "Evidence":
            repeated = await call("infer_cross_layer", command)
            require(repeated == run, "Idempotent stage retry changed the result")
            await call(
                "infer_cross_layer",
                {**command, "request_id": "stale-" + case_id},
                "REVISION_CONFLICT",
            )
    require(
        run["mechanism_stage"] is not None and run["decision_stage"] is not None,
        "Independent stages missing",
    )
    reviewed = await call(
        "critic_review",
        {
            **query,
            "request_id": "review-" + case_id,
            "expected_revision": run["revision"],
        },
    )
    require(reviewed["revision"] == 4, "Critic revision mismatch")
    require(
        reviewed["review"]["needs_clinician_review"]
        and not reviewed["review"]["can_conclude"],
        "kg_only review must retain the clinical review boundary",
    )
    revisions.append(reviewed["revision"])
    verified = await call("verify_support", query)
    require(
        verified["structural_support_valid"] and verified["sources_resolved"],
        "Support/source verification failed",
    )
    require(
        verified["clinical_correctness_verified"] is False,
        "Structural verification claimed clinical correctness",
    )
    fetched = await call("get_case_run", query)
    require(fetched == reviewed, "Saved round differs from review result")
    needed = await call("need_more_info", query)
    missing = await call("get_missing_info", query)
    require(
        needed == missing and needed["needs_clinician_review"],
        "Missing-info/review boundary differs",
    )
    followup = await call(
        "map_evidence_nodes",
        {
            **mapping,
            "request_id": "followup-" + case_id,
            "parent_run_id": run["run_id"],
        },
    )
    require(
        followup["run_id"] != run["run_id"]
        and followup["round_number"] == 2
        and followup["parent_run_id"] == run["run_id"]
        and followup["revision"] == 1
        and followup["mechanism_stage"] is None
        and followup["decision_stage"] is None
        and followup["review"] is None,
        "Follow-up reused prior inference state",
    )
    await call(
        "get_case_run",
        {**query, "kg_version": "unavailable-compatibility-version"},
        "KG_VERSION_MISMATCH",
    )
    await call(
        "infer_images",
        {
            "source_id": "synthetic-image",
            "image_base64": PNG_BASE64,
            "mime_type": "image/png",
        },
        "IMAGE_MODEL_NOT_CONFIGURED",
    )
    require(
        {item["operation"] for item in checks} == set(names),
        "Not all ten MCP tools were exercised",
    )
    return {
        "mode": "kg_only",
        "endpoint_scope": "loopback",
        "synthetic_case_id": case_id,
        "kg_version": kg_version,
        "nodes": ready["nodes"],
        "edges": ready["edges"],
        "documents": ready["documents"],
        "successful_revisions": revisions,
        "round_numbers": [1, followup["round_number"]],
        "mapped_observations": 4,
        "negative_polarity_preserved": True,
        "paths_by_layer": contexts,
        "paths_verified": verified["paths_checked"],
        "sources_resolved": True,
        "clinical_correctness_verified": False,
        "requires_clinician_review": True,
        "missing_info_count": len(missing["items"]),
        "followup_resets_stages": True,
        "image_model_status": "IMAGE_MODEL_NOT_CONFIGURED",
        "calls": checks,
        "passed": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema-dir", type=Path, default=ROOT / "docs/nexent/openapi")
    parser.add_argument(
        "--output", type=Path, default=ROOT / "docs/nexent/compatibility-result.json"
    )
    parser.add_argument(
        "--live-base-url",
        help="Optional loopback kg_only API; creates synthetic case rounds",
    )
    parser.add_argument(
        "--key-file", type=Path, help="Private JSON file containing INFERENCE_API_KEY"
    )
    args = parser.parse_args()
    try:
        report = asyncio.run(check_exports(args))
    except CompatibilityError as error:
        print(json.dumps({"passed": False, "error": str(error)}), file=sys.stderr)
        return 1
    except Exception as error:
        # HTTP and parser exceptions can contain endpoint, body or credential
        # details. Report the exception class only; never serialize that object.
        print(
            json.dumps({"passed": False, "error": type(error).__name__}),
            file=sys.stderr,
        )
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(
        json.dumps(
            {
                "passed": True,
                "fastmcp_version": report["fastmcp_version"],
                "tool_counts": {
                    item["group"]: item["tool_count"] for item in report["groups"]
                },
                "live_api_checked": report["live_api_checked"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
