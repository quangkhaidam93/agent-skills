#!/usr/bin/env python3
"""Sort code-review findings by severity, compute summary stats, and export a Markdown table."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
SEVERITY_LABELS = ("Critical", "High", "Medium", "Low")


def normalize_severity(raw: str) -> str:
    """Normalize severity string to canonical title case."""
    key = raw.strip().lower()
    for label in SEVERITY_LABELS:
        if label.lower() == key:
            return label
    return "Low"


def escape_cell(text: str) -> str:
    """Escape pipe characters and collapse newlines for clean Markdown table cells."""
    return " ".join(str(text).replace("|", "\\|").splitlines()).strip()


def build_report(payload: dict[str, Any]) -> str:
    """Build sorted Markdown summary + table report from review findings JSON."""
    findings: list[dict[str, Any]] = payload.get("findings", [])
    sorted_findings = sorted(
        findings,
        key=lambda item: (
            SEVERITY_ORDER.get(str(item.get("severity", "low")).strip().lower(), 99),
            str(item.get("location", "")),
        ),
    )

    counts = {label: 0 for label in SEVERITY_LABELS}
    for item in sorted_findings:
        sev = normalize_severity(str(item.get("severity", "Low")))
        counts[sev] += 1

    scope = payload.get("scope", "Code Review")
    files_reviewed = payload.get("files_reviewed", 0)
    skipped_generated = payload.get("skipped_generated", 0)

    lines = [
        "# Code Review Report",
        "",
        "## Review Summary",
        f"- **Scope:** {scope}",
        f"- **Files Reviewed:** {files_reviewed} (skipped {skipped_generated} generated files)",
        (
            f"- **Total Issues:** {len(sorted_findings)} "
            f"(`Critical`: {counts['Critical']} | `High`: {counts['High']} | "
            f"`Medium`: {counts['Medium']} | `Low`: {counts['Low']})"
        ),
        "",
        "## Findings (Sorted by Severity)",
        "",
        "| Severity | Location | Issue | Recommended Fix |",
        "|---|---|---|---|",
    ]

    if not sorted_findings:
        lines.append("| None | - | No issues found. | - |")
    else:
        for item in sorted_findings:
            sev = normalize_severity(str(item.get("severity", "Low")))
            loc = f"`{escape_cell(item.get('location', '-'))}`"
            issue = escape_cell(item.get("issue", ""))
            fix = escape_cell(item.get("fix", ""))
            lines.append(f"| {sev} | {loc} | {issue} | {fix} |")

    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Sort review findings and export Markdown table.")
    parser.add_argument("--input", help="Path to findings JSON (reads stdin if omitted)")
    parser.add_argument("--output", help="Optional path to write Markdown report file")
    args = parser.parse_args()

    try:
        raw = Path(args.input).read_text(encoding="utf-8") if args.input else sys.stdin.read()
        payload = json.loads(raw)
        report = build_report(payload)
        if args.output:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(report, encoding="utf-8")
            print(json.dumps({"status": "exported", "output": str(out_path)}, indent=2))
        else:
            print(report)
        return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
