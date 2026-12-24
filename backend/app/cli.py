"""Command line interface: ``python -m app.cli scan <path|github-url> [--json] [--fail-under N] [--ignore NAME]
[--summary FILE] [--db PATH]``.

Exit codes: 0 ok, 1 policy failure (a direct dependency is below the threshold, deprecated or has a critical
vulnerability, and is not ignored), 2 usage or scan failure.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import select

from app.core.config import Settings
from app.core.security import parse_github_repo_url
from app.db.models import Project, Scan
from app.db.session import init_db, make_engine, make_session_factory, session_scope
from app.domain import ECOSYSTEMS, InvalidRepoURL
from app.services.normalize import normalize_name

# Test hook: ``cli.provider_factory = lambda settings: fake_provider_set``.
provider_factory: Optional[Callable[[Settings], Any]] = None


def _looks_like_url(arg: str) -> bool:
    low = arg.lower()
    return low.startswith(("http://", "https://", "git@")) or low.startswith(("github.com/", "www.github.com/"))


def _collect_files(target: Path) -> List[Dict[str, str]]:
    from app.services.parsers import is_supported_manifest
    from app.workers.pipeline import MAX_MANIFESTS, _path_allowed

    files: List[Dict[str, str]] = []
    if target.is_file():
        candidates = [(target.name, target)]
    else:
        candidates = []
        for p in sorted(target.rglob("*")):
            if p.is_file():
                rel = p.relative_to(target).as_posix()
                if is_supported_manifest(rel) and _path_allowed(rel):
                    candidates.append((rel, p))
        candidates.sort(key=lambda t: (t[0].count("/"), t[0]))
        candidates = candidates[:MAX_MANIFESTS]
    for rel, p in candidates:
        if not is_supported_manifest(rel):
            raise ValueError(f"unsupported manifest: {rel}")
        if p.stat().st_size > 1_000_000:
            raise ValueError(f"{rel} is larger than 1 MB")
        files.append({"path": rel, "content": p.read_text(encoding="utf-8-sig", errors="replace")})
    return files


def _collect_included(target: Path, files: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Requirement files that are only reached through ``-r`` or ``-c`` lines. They have to be inside ``target``."""
    from app.workers.pipeline import MAX_INCLUDE_DEPTH, MAX_MANIFESTS, included_paths

    root = target.parent if target.is_file() else target
    todo = [(f["path"], f["content"]) for f in files]
    have = {p for p, _ in todo}
    out: List[Dict[str, str]] = []
    for _ in range(MAX_INCLUDE_DEPTH):
        found = []
        for rel in included_paths(todo, have):
            p = root / rel
            if len(out) + len(found) < MAX_MANIFESTS and p.is_file() and p.stat().st_size <= 1_000_000:
                found.append((rel, p.read_text(encoding="utf-8-sig", errors="replace")))
        out += [{"path": rel, "content": content} for rel, content in found]
        have |= {rel for rel, _ in found}
        todo = found
    return out


def _collect_locks(target: Path, manifests: List[str], say: Callable[[str], None]) -> List[Dict[str, Any]]:
    """Lock files next to the manifests (or above them, inside ``target``), reduced to names and versions."""
    from app.domain import ManifestError
    from app.services.parsers.locks import LOCK_FILES, MAX_LOCK_BYTES, lock_paths_for, parse_lock

    root = target.parent if target.is_file() else target
    dirs = {d for m in manifests for d in Path(m).parents}
    present = [(d / n).as_posix() for d in dirs for n in LOCK_FILES if (root / d / n).is_file()]
    locks: List[Dict[str, Any]] = []
    for rel in lock_paths_for(manifests, present):
        try:
            if (root / rel).stat().st_size > MAX_LOCK_BYTES:
                raise ManifestError(f"larger than {MAX_LOCK_BYTES // 1_000_000} MB")
            locks.append(parse_lock(rel, (root / rel).read_text(encoding="utf-8", errors="replace")).to_dict())
        except (ManifestError, OSError) as exc:
            say(f"warning: {rel} was not used: {exc}")
    return locks


def _notes(r: Dict[str, Any]) -> str:
    notes = []
    if r["deprecated"]:
        notes.append("deprecated")
    if r["archived"]:
        notes.append("archived")
    if r["critical_vulns"]:
        notes.append(f"{r['critical_vulns']} critical vuln")
    elif r["vuln_count"]:
        notes.append(f"{r['vuln_count']} vuln")
    if r["skipped_reason"]:
        notes.append(f"skipped ({r['skipped_reason']})")
    if r["deterioration_level"] in ("moderate", "high"):
        notes.append(f"deterioration {r['deterioration_level']}")
    if r["confidence"] is not None and r["confidence"] < 75 and r["classification"] != "insufficient_data":
        notes.append(f"limited data ({r['confidence']}% confidence)")
    if r["ignored"]:
        notes.append("ignored")
    return ", ".join(notes)


def _parse_ignore(values: Optional[List[str]]) -> List[tuple]:
    """``lodash``, ``npm:lodash`` or a comma/space separated list -> (ecosystem or None, name)."""
    out = []
    for part in " ".join(values or []).replace(",", " ").split():
        eco, sep, name = part.partition(":")
        out.append((eco.lower(), name) if sep and eco.lower() in ECOSYSTEMS else (None, part))
    return out


def _is_ignored(row: Dict[str, Any], ignore: List[tuple]) -> bool:
    def norm(name: str) -> str:
        try:
            return normalize_name(row["ecosystem"], name)
        except ValueError:
            return ""
    return any(eco in (None, row["ecosystem"]) and norm(name) == norm(row["name"]) for eco, name in ignore)


def _policy_reasons(r: Dict[str, Any], fail_under: Optional[int]) -> List[str]:
    reasons = []
    # Missing data never fails a build: with an upstream service down, a low number would only mean "unknown".
    if fail_under is not None and r["dvi"] is not None and r["dvi"] < fail_under \
            and r["classification"] != "insufficient_data":
        reasons.append(f"DVI {r['dvi']} is below {fail_under}")
    if r["deprecated"]:
        reasons.append("deprecated")
    if r["critical_vulns"]:
        reasons.append("critical vulnerability")
    return reasons


def _failure_text(f: Dict[str, Any]) -> str:
    text = "; ".join(f["reasons"])
    if f["critical"]:
        text += " (" + ", ".join(v["id"] + (f" fixed in {v['fixed_in']}" if v["fixed_in"] else ", no fix known")
                                 for v in f["critical"][:3]) + ")"
    return text


def _markdown(target: str, overall: Any, rows: List[Dict[str, Any]], failing: List[Dict[str, Any]],
              warnings: List[str]) -> str:
    """Summary for a GitHub Actions job page (``$GITHUB_STEP_SUMMARY``)."""
    def cell(v: Any) -> str:
        return "-" if v in (None, "") else str(v).replace("|", "\\|").replace("\n", " ")

    out = ["## Dependency health", "",
           f"**{'Failed' if failing else 'Passed'}**: {len(rows)} direct dependencies in `{target}`, overall DVI "
           f"{overall if overall is not None else 'n/a'}.", ""]
    if failing:
        out += [f"- **{f['name']}**: {_failure_text(f)}" for f in failing] + [""]
    out += ["| Package | Version | Latest | DVI | Class | Notes |", "|---|---|---|---:|---|---|"]
    out += ["| " + " | ".join(cell(x) for x in (r["name"], r["resolved_version"], r["latest_version"], r["dvi"],
                                               r["classification"], _notes(r))) + " |" for r in rows]
    if warnings:
        out += ["", "<details><summary>Scan warnings</summary>", ""] + [f"- {cell(w)}" for w in warnings] + ["", "</details>"]
    return "\n".join(out) + "\n"


def _table(rows: List[Dict[str, Any]]) -> str:
    head = ("PACKAGE", "VERSION", "DVI", "CLASS", "NOTES")
    body = [(r["name"], r["resolved_version"] or "-", "-" if r["dvi"] is None else str(r["dvi"]),
             r["classification"] or "-", _notes(r)) for r in rows]
    widths = [max(len(str(x[i])) for x in [head] + body) for i in range(5)]
    fmt = "  ".join("{:<%d}" % w for w in widths[:-1]) + "  {}"
    return "\n".join([fmt.format(*head)] + [fmt.format(*b).rstrip() for b in body])


async def _run(args, settings: Settings, say) -> int:
    from app.api.v1.common import dep_vulns, dependency_row, deps_with_packages
    from app.services.providers.base import build_providers
    from app.services.providers.http import HttpClient
    from app.workers.assess import PipelineContext, utcnow
    from app.workers.pipeline import run_scan

    target = args.target
    scan_input: Optional[dict] = None
    if _looks_like_url(target):
        try:
            owner, repo = parse_github_repo_url(target)
        except InvalidRepoURL as exc:
            say(f"error: invalid GitHub repository URL: {exc}")
            return 2
        source_type, source_ref, name = "github", f"https://github.com/{owner}/{repo}".lower(), f"{owner}/{repo}"
    else:
        path = Path(target).expanduser()
        if not path.exists():
            say(f"error: path not found: {target}")
            return 2
        try:
            files = _collect_files(path)
        except (ValueError, OSError) as exc:
            say(f"error: {exc}")
            return 2
        if not files:
            say("error: no supported manifests found (package.json, requirements*.txt, pyproject.toml)")
            return 2
        source_type, source_ref, name = "upload", "upload:cli", path.name or "project"
        scan_input = {"files": files, "included": _collect_included(path, files),
                      "locks": _collect_locks(path, [f["path"] for f in files], say)}

    engine = make_engine(settings.database_url)
    http = None
    try:
        init_db(engine)
        factory = make_session_factory(engine)
        if provider_factory is not None:
            providers = provider_factory(settings)
        else:
            http = HttpClient(settings)
            providers = build_providers(settings, http)
        ctx = PipelineContext(settings=settings, session_factory=factory, providers=providers)
        now = utcnow()
        with session_scope(factory) as s:
            project = s.scalar(select(Project).where(Project.source_type == source_type, Project.source_ref == source_ref))
            if project is None:
                project = Project(name=name, source_type=source_type, source_ref=source_ref, created_at=now)
                s.add(project)
                s.flush()
            scan = Scan(project_id=project.id, status="queued", created_at=now, input=scan_input)
            s.add(scan)
            s.flush()
            scan_id = scan.id
        await run_scan(scan_id, ctx)
        with session_scope(factory) as s:
            scan = s.get(Scan, scan_id)
            if scan.status == "failed":
                say(f"error: scan failed: {scan.error}")
                return 2
            warnings = list(scan.warnings or [])
            locks_used = sorted({m["lock"] for m in scan.manifests or [] if m.get("lock")})
            status = scan.status
            rows = []
            failing = []
            ignore = _parse_ignore(args.ignore)
            for d, p in deps_with_packages(s, scan_id):
                if not d.direct:
                    continue
                r = dependency_row(d, p)
                vulns = dep_vulns(d, p)
                critical = [{"id": v["id"], "fixed_in": v.get("fixed_in")} for v in vulns if v.get("severity") == "critical"]
                r["critical_vulns"] = len(critical)
                r["ignored"] = _is_ignored(r, ignore)
                rows.append(r)
                reasons = _policy_reasons(r, args.fail_under)
                if reasons and not r["ignored"]:
                    failing.append({"name": r["name"], "ecosystem": r["ecosystem"], "reasons": reasons, "critical": critical})
            summary = (scan.summary or {})
        rows.sort(key=lambda r: (r["dvi"] is None, r["dvi"] if r["dvi"] is not None else 0, r["name"].lower()))
        order = {(r["ecosystem"], r["name"]): i for i, r in enumerate(rows)}
        failing.sort(key=lambda f: order[(f["ecosystem"], f["name"])])
        if args.summary:
            try:
                with open(args.summary, "a", encoding="utf-8") as fh:
                    fh.write(_markdown(name, summary.get("overall_dvi"), rows, failing, warnings))
            except OSError as exc:
                say(f"warning: could not write the summary: {exc}")
        if args.json:
            print(json.dumps({"target": target, "status": status, "overall_dvi": summary.get("overall_dvi"),
                              "lock_files": locks_used, "warnings": warnings, "dependencies": rows, "failing": failing,
                              "passed": not failing}, indent=2, default=str))
        else:
            overall = summary.get("overall_dvi")
            print(f"Scan {status}: {len(rows)} direct dependencies, overall DVI {overall if overall is not None else 'n/a'}")
            print("Versions from " + ", ".join(locks_used) if locks_used
                  else "No lock file found: versions are the newest ones your constraints allow")
            print(_table(rows))
            for w in warnings:
                print(f"warning: {w}", file=sys.stderr)
            for f in failing:
                print(f"FAIL {f['name']}: {_failure_text(f)}", file=sys.stderr)
        return 1 if failing else 0
    finally:
        if http is not None:
            await http.aclose()
        engine.dispose()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.cli", description="Dependency health scanner")
    sub = p.add_subparsers(dest="command", required=True)
    sc = sub.add_parser("scan", help="scan a manifest, a directory or a public GitHub repository")
    sc.add_argument("target", help="path to a manifest or directory, or a GitHub repository URL")
    sc.add_argument("--json", action="store_true", help="print machine-readable JSON")
    sc.add_argument("--fail-under", type=int, default=None, metavar="N", help="exit 1 if a direct dependency has DVI < N")
    sc.add_argument("--ignore", action="append", default=None, metavar="NAME",
                    help="never fail because of this package (repeatable, or a comma-separated list; "
                         "'npm:name' or 'pypi:name' limits it to one ecosystem)")
    sc.add_argument("--summary", default=None, metavar="FILE", help="append a Markdown summary to FILE")
    sc.add_argument("--db", default=None, metavar="PATH", help="SQLite file to use (default: temporary)")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:  # argparse: usage errors exit with 2
        return int(exc.code) if isinstance(exc.code, int) else 2
    if args.fail_under is not None and not 0 <= args.fail_under <= 100:
        print("error: --fail-under must be between 0 and 100", file=sys.stderr)
        return 2
    settings = Settings.from_env()
    tmp: Optional[str] = None
    if args.db:
        settings.database_url = f"sqlite:///{Path(args.db).expanduser().resolve()}"
    else:
        tmp = tempfile.mkdtemp(prefix="graveyard-cli-")
        settings.database_url = f"sqlite:///{Path(tmp) / 'scan.db'}"

    def say(msg: str) -> None:
        print(msg, file=sys.stderr)

    try:
        return asyncio.run(_run(args, settings, say))
    except KeyboardInterrupt:
        return 2
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
