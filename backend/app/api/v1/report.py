"""Project report builders (Markdown / JSON)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List


def _cell(v: Any) -> str:
    if v is None:
        return "n/a"
    return str(v).replace("|", "\\|").replace("\n", " ")


def build_report(project: Dict[str, Any], scan: Dict[str, Any], health: Dict[str, Any], rows: List[Dict[str, Any]],
                 generated_at: datetime) -> Dict[str, Any]:
    return {"generated_at": generated_at.isoformat(), "project": project, "scan": scan, "health": health,
            "dependencies": rows,
            "notes": ["DVI (Dependency Vitality Index) is an evidence-based maintenance-health score from public "
                      "registry, GitHub and OSV data. It is not a prediction or a guarantee.",
                      "Missing data is shown as n/a and lowers the confidence value; it is never treated as zero."]}


def to_markdown(report: Dict[str, Any]) -> str:
    p, sc, h, rows = report["project"], report["scan"], report["health"], report["dependencies"]
    out: List[str] = [f"# Dependency health report: {p['name']}", "",
                      f"- Source: {p['source_ref']}", f"- Generated: {report['generated_at']}",
                      f"- Scan: #{sc['id']} ({sc['status']})", ""]
    out += ["## Summary", "",
            f"- Overall DVI (direct dependencies): {_cell(h.get('overall_dvi'))}"
            + (f" ({h['classification']})" if h.get("classification") else ""),
            f"- Packages: {h['total']} ({h['direct']} direct, {h['transitive']} transitive)",
            f"- With known vulnerabilities: {h['vulnerable']}; deprecated: {h['deprecated']}; archived repos: {h['archived']}",
            "", "| Classification | Count |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in h["counts"].items()]
    if sc.get("warnings"):
        out += ["", "## Scan warnings", ""] + [f"- {_cell(w)}" for w in sc["warnings"]]
    if h["top_risks"]:
        out += ["", "## Top risks", ""] + [
            f"- {r['name']} ({r['ecosystem']}): DVI {_cell(r['dvi'])}, {_cell(r['classification'])}" for r in h["top_risks"]]
    out += ["", "## Dependencies", "", "| Package | Eco | Version | Latest | DVI | Class | Vulns | Direct | Notes |",
            "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        notes = []
        if r["deprecated"]:
            notes.append("deprecated")
        if r["archived"]:
            notes.append("repo archived")
        if r["skipped_reason"]:
            notes.append(f"skipped ({r['skipped_reason']})")
        if r["deterioration_level"] in ("moderate", "high"):
            notes.append(f"deterioration {r['deterioration_level']}")
        out.append("| " + " | ".join(_cell(x) for x in (
            r["name"], r["ecosystem"], r["resolved_version"], r["latest_version"], r["dvi"], r["classification"],
            r["vuln_count"], "yes" if r["direct"] else "no", ", ".join(notes))) + " |")
    out += ["", "## Notes", ""] + [f"- {n}" for n in report["notes"]]
    return "\n".join(out) + "\n"
