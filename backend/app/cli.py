"""Command line interface: ``python -m app.cli scan <path|github-url> [--json] [--fail-under N] [--db PATH]``.

Exit codes: 0 ok, 1 policy failure (a direct dependency is below the threshold, deprecated or has a critical
vulnerability), 2 usage or scan failure.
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
from app.domain import InvalidRepoURL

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


def _table(rows: List[Dict[str, Any]]) -> str:
    head = ("PACKAGE", "VERSION", "DVI", "CLASS", "NOTES")
    body = []
    for r in rows:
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
        body.append((r["name"], r["resolved_version"] or "-", "-" if r["dvi"] is None else str(r["dvi"]),
                     r["classification"] or "-", ", ".join(notes)))
    widths = [max(len(str(x[i])) for x in [head] + body) for i in range(5)]
    fmt = "  ".join("{:<%d}" % w for w in widths[:-1]) + "  {}"
    return "\n".join([fmt.format(*head)] + [fmt.format(*b).rstrip() for b in body])


async def _run(args, settings: Settings, say) -> int:
    from app.api.v1.common import dependency_row, deps_with_packages, latest_done_scan, sig_vulns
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
        scan_input = {"files": files}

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
            status = scan.status
            rows = []
            for d, p in deps_with_packages(s, scan_id):
                if not d.direct:
                    continue
                r = dependency_row(d, p)
                vulns = sig_vulns(p, d.resolved_version or (p.latest_version if p else None)) if p else []
                r["critical_vulns"] = sum(1 for v in vulns if v.get("severity") == "critical")
                rows.append(r)
            summary = (scan.summary or {})
        rows.sort(key=lambda r: (r["dvi"] is None, r["dvi"] if r["dvi"] is not None else 0, r["name"].lower()))
        failing = []
        for r in rows:
            reasons = []
            if args.fail_under is not None and r["dvi"] is not None and r["dvi"] < args.fail_under:
                reasons.append(f"DVI {r['dvi']} is below {args.fail_under}")
            if r["deprecated"]:
                reasons.append("deprecated")
            if r["critical_vulns"]:
                reasons.append("critical vulnerability")
            if reasons:
                failing.append({"name": r["name"], "ecosystem": r["ecosystem"], "reasons": reasons})
        if args.json:
            print(json.dumps({"target": target, "status": status, "overall_dvi": summary.get("overall_dvi"),
                              "warnings": warnings, "dependencies": rows, "failing": failing,
                              "passed": not failing}, indent=2, default=str))
        else:
            overall = summary.get("overall_dvi")
            print(f"Scan {status}: {len(rows)} direct dependencies, overall DVI {overall if overall is not None else 'n/a'}")
            print(_table(rows))
            for w in warnings:
                print(f"warning: {w}", file=sys.stderr)
            for f in failing:
                print(f"FAIL {f['name']}: {'; '.join(f['reasons'])}", file=sys.stderr)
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
