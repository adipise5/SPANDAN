"""Command-line interface for building and validating a SPANDAN KB."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .pipeline import (
    add_source,
    build_kb,
    deidentify_file,
    extract_sources,
    import_rows,
    initialize_kb,
    package_kb,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m spandan.kb",
        description="Build, validate and package SPANDAN's cited legal knowledge base.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="Create an empty versioned KB workspace.")
    init.add_argument("root", type=Path)
    init.add_argument("--version", default="kb_v1")

    source = commands.add_parser("add-source", help="Copy or download and register one source.")
    source.add_argument("root", type=Path)
    source.add_argument("--source-id", required=True)
    source.add_argument("--title", required=True)
    source.add_argument("--publisher", required=True)
    source.add_argument("--authority-tier", type=int, required=True, choices=range(1, 6))
    source.add_argument("--licence", required=True)
    source.add_argument("--accessed", help="ISO access date; defaults to today.")
    source.add_argument("--url", required=True, help="Official HTTPS source URL stored in provenance.")
    source.add_argument("--file", type=Path,
                        help="Use an existing download; otherwise fetch the official URL.")

    extract = commands.add_parser("extract", help="Extract registered source text for citation checks.")
    extract.add_argument("root", type=Path)
    extract.add_argument("--source-id", action="append", dest="source_ids")

    statute = commands.add_parser("import-statute", help="Import draft provisions from reviewed source offsets.")
    statute.add_argument("root", type=Path)
    statute.add_argument("manifest", type=Path)

    rows = commands.add_parser("import-rows", help="Append sourced draft rows to a rule table.")
    rows.add_argument("root", type=Path)
    rows.add_argument("table", help="KB-relative table path, such as law/schedule.jsonl.")
    rows.add_argument("input", type=Path)

    deidentify = commands.add_parser("deidentify", help="Mask identifiers in a UTF-8 text case file.")
    deidentify.add_argument("input", type=Path)
    deidentify.add_argument("output", type=Path)

    build = commands.add_parser("build", help="Generate derived tables, reports and release metadata.")
    build.add_argument("root", type=Path)
    build.add_argument("--version")
    build.add_argument("--json", action="store_true", dest="as_json")

    validate = commands.add_parser("validate", help="Run all release checks without changing the KB.")
    validate.add_argument("root", type=Path)
    validate.add_argument("--json", action="store_true", dest="as_json")

    package = commands.add_parser("package", help="Create a deterministic release ZIP.")
    package.add_argument("root", type=Path)
    package.add_argument("--output", type=Path)
    package.add_argument("--allow-incomplete", action="store_true",
                         help="Permit a draft package even when release validation fails.")
    return parser


def _report_dict(report: Any) -> dict[str, Any]:
    if hasattr(report, "model_dump"):
        return report.model_dump(mode="json")
    if hasattr(report, "as_dict"):
        return report.as_dict()
    if hasattr(report, "to_dict"):
        return report.to_dict()
    if isinstance(report, dict):
        return report
    findings = []
    for finding in getattr(report, "findings", []):
        if hasattr(finding, "model_dump"):
            findings.append(finding.model_dump(mode="json"))
        elif hasattr(finding, "as_dict"):
            findings.append(finding.as_dict())
        elif isinstance(finding, dict):
            findings.append(finding)
        else:
            findings.append(vars(finding))
    return {
        "ok": _report_ok(report),
        "findings": findings,
        "counts": getattr(report, "counts", {}),
    }


def _report_ok(report: Any) -> bool:
    for name in ("ok", "valid", "passed"):
        value = getattr(report, name, None)
        if isinstance(value, bool):
            return value
    payload = report if isinstance(report, dict) else _report_dict_shallow(report)
    if isinstance(payload.get("ok"), bool):
        return payload["ok"]
    return not any(item.get("severity") == "error" for item in payload.get("findings", []))


def _report_dict_shallow(report: Any) -> dict[str, Any]:
    if isinstance(report, dict):
        return report
    if hasattr(report, "model_dump"):
        return report.model_dump(mode="json")
    findings = []
    for item in getattr(report, "findings", []):
        findings.append(item if isinstance(item, dict) else vars(item))
    return {"findings": findings}


def _print_report(report: Any, as_json: bool) -> None:
    payload = _report_dict(report)
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return
    summary = getattr(report, "summary", None)
    if callable(summary):
        print(summary())
        return
    findings = payload.get("findings", [])
    errors = sum(item.get("severity") == "error" for item in findings)
    warnings = sum(item.get("severity") == "warning" for item in findings)
    print(f"KB validation: {'PASS' if _report_ok(report) else 'FAIL'} ({errors} errors, {warnings} warnings)")
    for item in findings:
        location = item.get("path") or item.get("file") or "KB"
        line = f":{item['line']}" if item.get("line") else ""
        code = f" [{item['code']}]" if item.get("code") else ""
        print(f"{str(item.get('severity', 'info')).upper()}: {location}{line}{code} {item.get('message', '')}")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init":
            root = initialize_kb(args.root, args.version)
            print(root)
            return 0
        if args.command == "add-source":
            row = add_source(
                args.root,
                source_id=args.source_id,
                title=args.title,
                publisher=args.publisher,
                authority_tier=args.authority_tier,
                licence=args.licence,
                accessed=args.accessed,
                file=args.file,
                url=args.url,
            )
            print(json.dumps(row, ensure_ascii=False, indent=2))
            return 0
        if args.command == "extract":
            result = extract_sources(args.root, args.source_ids)
            print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
            return 0
        if args.command == "import-statute":
            from .statutes import import_statute

            print(f"Imported {import_statute(args.root, args.manifest)} draft provisions.")
            return 0
        if args.command == "import-rows":
            print(f"Imported {import_rows(args.root, args.table, args.input)} draft rows.")
            return 0
        if args.command == "deidentify":
            counts = deidentify_file(args.input, args.output)
            print(json.dumps({"output": str(args.output.resolve()), "replacements": counts}, indent=2))
            return 0
        if args.command == "build":
            report = build_kb(args.root, args.version)
            _print_report(report, args.as_json)
            return 0 if _report_ok(report) else 1
        if args.command == "validate":
            from .validate import validate_kb

            report = validate_kb(args.root)
            _print_report(report, args.as_json)
            return 0 if _report_ok(report) else 1
        if args.command == "package":
            output = package_kb(args.root, args.output, allow_incomplete=args.allow_incomplete)
            print(output)
            return 0
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    raise AssertionError(f"Unhandled command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())

