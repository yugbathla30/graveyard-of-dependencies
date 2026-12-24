"""Manifest parsers: package.json, requirements*.txt, pyproject.toml.

Whole-file problems raise ``ManifestError``; per-entry problems become a ``ParsedDependency``
with ``skipped_reason`` (name known) or a warning (name unknown). Nothing here executes or
installs anything.
"""
from __future__ import annotations

import json
from dataclasses import replace
import re
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote

from packaging.requirements import InvalidRequirement, Requirement

from app.domain import ManifestError, ParsedDependency, ParseResult
from app.services.normalize import normalize_name
from app.services.versions import npm_semver

try:  # Python >= 3.11
    import tomllib
except ImportError:  # pragma: no cover - 3.10
    import tomli as tomllib  # type: ignore[no-redef]

MAX_MANIFEST_BYTES = 2 * 1024 * 1024


def _clean(content: str) -> str:
    if not isinstance(content, str):
        raise ManifestError("manifest content must be text")
    return content[1:] if content.startswith("﻿") else content


# ============================================================ package.json
_NPM_SECTIONS = (
    ("dependencies", "prod"),
    ("optionalDependencies", "optional"),
    ("peerDependencies", "peer"),
    ("devDependencies", "dev"),
)
_GIT_PREFIXES = ("git+", "git://", "github:", "gitlab:", "bitbucket:", "gist:", "ssh://")
_PATH_PREFIXES = ("./", "../", "/", "~/")
_RANGE_START = tuple("0123456789^~<>=*")
MAX_PATCHES = 5  # patches of a patched package


def npm_spec(value: str) -> Tuple[Optional[str], str, Optional[str]]:
    """How package.json names a version -> (real package name or None, constraint, skipped_reason)."""
    v, name = value.strip(), None
    for _ in range(MAX_PATCHES):  # yarn: "patch:react@npm%3A18.2.0#~/fix.patch" is react 18.2.0 plus a local change
        if not v.lower().startswith("patch:"):
            break
        target = unquote(v[len("patch:"):].partition("#")[0])
        at = target.find("@", 1)
        name, v = (target[:at], target[at + 1:]) if at > 0 else (target or None, "")
    low = v.lower()
    if low.startswith("npm:"):
        spec = v[4:].strip()
        if spec == "latest" or (spec[:1] in _RANGE_START and npm_semver.is_range(spec)):  # yarn: "npm:^1.0.0"
            return name, spec, None
        at = spec.rfind("@")
        real, cons = (spec[:at], spec[at + 1:]) if at > 0 else (spec, "")
        real = real.strip()
        if not real:
            return None, "", "invalid"
        return real, cons.strip(), None
    if low.startswith(_GIT_PREFIXES):
        return name, "", "git"
    if low.startswith(("http://", "https://", "jsr:")):  # jsr.io is a registry of its own
        return name, "", "url"
    if low.startswith(("file:", "link:", "portal:", "exec:")) or v.startswith(_PATH_PREFIXES) or v in (".", ".."):
        return name, "", "path"
    if low.startswith("workspace:"):
        return name, "", "workspace"
    if "/" in v and " " not in v and not v.startswith("@"):
        return name, "", "git"  # bare "user/repo" GitHub shorthand
    return name, v, None


def parse_package_json(content: str, source_file: str = "package.json") -> ParseResult:
    try:
        data = json.loads(_clean(content))
    except (ValueError, RecursionError) as e:
        raise ManifestError(f"invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ManifestError("package.json must contain a JSON object")
    res = ParseResult(project=_project_name("npm", data.get("name")), project_version=_text(data.get("version")))
    seen: Dict[str, Tuple[int, str, bool]] = {}  # name -> position, section, declared under another name
    for key, dep_type in _NPM_SECTIONS:
        if key not in data:
            continue
        section = data[key]
        if not isinstance(section, dict):
            res.warnings.append(f"{key} is not an object; section skipped")
            continue
        for raw_name, value in section.items():
            name = str(raw_name).strip()
            if not name:
                res.warnings.append(f"{key}: entry with an empty name ignored")
                continue
            constraint, skipped = "", None
            if not isinstance(value, str):
                skipped = "invalid"
            else:
                alias, constraint, skipped = npm_spec(value)
                if alias:
                    name = alias
            normalized = normalize_name("npm", name)
            dep = ParsedDependency(name, normalized, "npm", constraint, dep_type, source_file, None, skipped)
            aliased = name != str(raw_name).strip()
            if normalized not in seen:
                seen[normalized] = (len(res.dependencies), key, aliased)
                res.dependencies.append(dep)
            elif seen[normalized][1:] == (key, True) and not aliased:  # "redux" counts more than "redux-v4": "npm:redux@4"
                res.dependencies[seen[normalized][0]] = dep
                seen[normalized] = (seen[normalized][0], key, False)
    return res


# ======================================================== PEP 508 helpers
_ARCHIVE_RE = re.compile(r"\.(whl|tar\.gz|tgz|tar\.bz2|zip)$", re.IGNORECASE)


def _pep508(line: str, dep_type: str, source_file: str) -> Tuple[Optional[ParsedDependency], Optional[str]]:
    """Parse one requirement string -> (dependency, None) or (None, problem description)."""
    if re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*://", line):
        return None, f"bare URL is not a named requirement: {line!r}"
    if line == "." or line.startswith(("./", "../", "/", "~/")):
        return None, f"local path is not a named requirement: {line!r}"
    if _ARCHIVE_RE.search(line) and not re.search(r"@|[=<>!~;]", line):
        return None, f"archive file is not a named requirement: {line!r}"
    try:
        req = Requirement(line)
    except (InvalidRequirement, ValueError):
        return None, f"could not parse requirement {line!r}"
    marker = str(req.marker) if req.marker else None
    if req.url:
        constraint, skipped = "", "url"
    else:
        constraint, skipped = str(req.specifier), None
    return (
        ParsedDependency(req.name, normalize_name("pypi", req.name), "pypi", constraint, dep_type, source_file, marker, skipped),
        None,
    )


# =================================================== requirements.txt
_COMMENT_RE = re.compile(r"(^|\s)#.*$")
_HASH_RE = re.compile(r"\s--hash(?:=|\s+)\S+")
_NESTED_RE = re.compile(r"^(-r|-c|--requirement|--constraint)(?:\s*=\s*|\s+)?(.*)$")
_EDITABLE_RE = re.compile(r"^(?:-e|--editable)(?:\s*=\s*|\s+)?(.*)$")
_EGG_RE = re.compile(r"[#&]egg=([A-Za-z0-9._-]+)")


def _logical_lines(text: str) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    buf, start = "", 0
    for i, raw in enumerate(re.split(r"\r\n|\r|\n", text), start=1):
        line = raw.rstrip()
        if not buf:
            start = i
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        out.append((start, buf + line))
        buf = ""
    if buf:
        out.append((start, buf))
    return out


def included_requirements(content: str) -> List[str]:
    """Files a requirements file refers to with ``-r`` or ``-c``, as written."""
    lines = (_NESTED_RE.match(_COMMENT_RE.sub("", line).strip()) for _, line in _logical_lines(_clean(content)))
    return [m.group(2).strip() for m in lines if m and m.group(2).strip()]


def parse_requirements_txt(content: str, source_file: str = "requirements.txt",
                           include: Optional[Callable[[str], Optional[ParseResult]]] = None) -> ParseResult:
    """``include`` returns what a file named after ``-r`` or ``-c`` contains, or None when it is not available."""
    res = ParseResult()
    seen = set()
    limits: Dict[str, str] = {}
    for lineno, logical in _logical_lines(_clean(content)):
        line = _COMMENT_RE.sub("", logical).strip()
        if not line:
            continue
        line = _HASH_RE.sub("", " " + line).strip()
        if line.startswith("-"):
            m = _NESTED_RE.match(line)
            if m and not line.startswith("--require-hashes"):
                target = m.group(2).strip()
                nested = include(target) if include else None
                if nested is None:
                    res.warnings.append(f"nested requirement file not followed: {target}")
                    continue
                if m.group(1) in ("-c", "--constraint"):  # limits versions, but installs nothing
                    limits.update((d.normalized, d.constraint) for d in nested.dependencies if d.constraint)
                    continue
                res.warnings += [f"{target}: {w}" for w in nested.warnings]
                for dep in nested.dependencies:
                    if dep.normalized not in seen:
                        seen.add(dep.normalized)
                        res.dependencies.append(replace(dep, source_file=source_file))
                continue
            m = _EDITABLE_RE.match(line)
            if m:
                target = m.group(1).strip()
                egg = _EGG_RE.search(target)
                if egg:
                    name = egg.group(1)
                    res.dependencies.append(
                        ParsedDependency(name, normalize_name("pypi", name), "pypi", "", "prod", source_file, None, "editable")
                    )
                else:
                    res.warnings.append(f"line {lineno}: editable install without #egg=name ignored: {target!r}")
                continue
            continue  # any other pip option (--index-url, --pre, ...) is irrelevant to dependency identity
        dep, problem = _pep508(line, "prod", source_file)
        if dep is None:
            res.warnings.append(f"line {lineno}: {problem}")
            continue
        if dep.normalized in seen:
            res.warnings.append(f"line {lineno}: duplicate requirement \"{dep.name}\" ignored (first occurrence kept)")
            continue
        seen.add(dep.normalized)
        res.dependencies.append(dep)
    if limits:
        res.dependencies = [d if d.skipped_reason or d.normalized not in limits
                            else replace(d, constraint=",".join(filter(None, (d.constraint, limits[d.normalized]))))
                            for d in res.dependencies]
    return res


# ======================================================== pyproject.toml
_PRIORITY = {"prod": 0, "optional": 1, "peer": 1, "dev": 2}


class _Collector:
    def __init__(self, source_file: str) -> None:
        self.source_file = source_file
        self.deps: List[ParsedDependency] = []
        self.index: Dict[str, int] = {}
        self.warnings: List[str] = []

    def add(self, dep: ParsedDependency) -> None:
        i = self.index.get(dep.normalized)
        if i is None:
            self.index[dep.normalized] = len(self.deps)
            self.deps.append(dep)
        elif _PRIORITY[dep.dep_type] < _PRIORITY[self.deps[i].dep_type]:
            self.deps[i] = dep

    def pep508_list(self, items, dep_type: str, where: str) -> None:
        if not isinstance(items, list):
            self.warnings.append(f"{where} is not a list; ignored")
            return
        for n, item in enumerate(items):
            if isinstance(item, dict) and dep_type == "dev" and "include-group" in item:
                continue  # PEP 735 group include
            if not isinstance(item, str):
                self.warnings.append(f"{where}[{n}] is not a string; ignored")
                continue
            dep, problem = _pep508(item.strip(), dep_type, self.source_file)
            if dep is None:
                self.warnings.append(f"{where}[{n}]: {problem}")
            else:
                self.add(dep)

    def poetry_table(self, table, base_type: str, where: str, allow_optional: bool) -> None:
        if not isinstance(table, dict):
            self.warnings.append(f"{where} is not a table; ignored")
            return
        for name, val in table.items():
            name = str(name).strip()
            if name == "python" or not name:
                continue
            spec = val[0] if isinstance(val, list) and val else val
            constraint, marker, skipped, dep_type = "", None, None, base_type
            if isinstance(spec, str):
                constraint = spec.strip()
            elif isinstance(spec, dict):
                for key, reason in (("git", "git"), ("path", "path"), ("url", "url")):
                    if key in spec:
                        skipped = reason
                        break
                if skipped is None and isinstance(spec.get("version"), str):
                    constraint = spec["version"].strip()
                if isinstance(spec.get("markers"), str):
                    marker = spec["markers"]
                if allow_optional and spec.get("optional") is True:
                    dep_type = "optional"
            else:
                skipped = "invalid"
            self.add(
                ParsedDependency(name, normalize_name("pypi", name), "pypi", constraint, dep_type, self.source_file, marker, skipped)
            )


def parse_pyproject(content: str, source_file: str = "pyproject.toml") -> ParseResult:
    try:
        data = tomllib.loads(_clean(content))
    except (tomllib.TOMLDecodeError, ValueError, RecursionError) as e:
        raise ManifestError(f"invalid TOML: {e}") from e
    c = _Collector(source_file)

    project = data.get("project")
    if isinstance(project, dict):
        if project.get("dependencies") is not None:
            c.pep508_list(project["dependencies"], "prod", "project.dependencies")
        opt = project.get("optional-dependencies")
        if isinstance(opt, dict):
            for group, items in opt.items():
                c.pep508_list(items, "optional", f"project.optional-dependencies.{group}")
        elif opt is not None:
            c.warnings.append("project.optional-dependencies is not a table; ignored")

    groups = data.get("dependency-groups")
    if isinstance(groups, dict):
        for group, items in groups.items():
            c.pep508_list(items, "dev", f"dependency-groups.{group}")

    tool = data.get("tool")
    poetry = tool.get("poetry") if isinstance(tool, dict) else None
    if isinstance(poetry, dict):
        if "dependencies" in poetry:
            c.poetry_table(poetry["dependencies"], "prod", "tool.poetry.dependencies", True)
        if "dev-dependencies" in poetry:
            c.poetry_table(poetry["dev-dependencies"], "dev", "tool.poetry.dev-dependencies", False)
        pgroups = poetry.get("group")
        if isinstance(pgroups, dict):
            for g, body in pgroups.items():
                if isinstance(body, dict) and "dependencies" in body:
                    c.poetry_table(body["dependencies"], "dev", f"tool.poetry.group.{g}.dependencies", False)
    if isinstance(tool, dict):
        _other_tools(c, tool)
    about = next((t for t in (project, poetry) if isinstance(t, dict) and _text(t.get("name"))), {})
    return ParseResult(c.deps, c.warnings, _project_name("pypi", about.get("name")), _text(about.get("version")))


def _text(value: object) -> Optional[str]:
    return value.strip() or None if isinstance(value, str) else None


def _project_name(ecosystem: str, name: object) -> Optional[str]:
    return normalize_name(ecosystem, _text(name)) if _text(name) else None


def _other_tools(c: _Collector, tool: dict) -> None:
    """uv and PDM: development dependencies from before PEP 735, and where uv takes packages from."""
    uv, pdm = (tool.get(k) if isinstance(tool.get(k), dict) else {} for k in ("uv", "pdm"))
    if isinstance(uv.get("dev-dependencies"), list):
        c.pep508_list(uv["dev-dependencies"], "dev", "tool.uv.dev-dependencies")
    groups = pdm.get("dev-dependencies")
    for group, items in groups.items() if isinstance(groups, dict) else ():
        if isinstance(items, list):  # "-e file:///..." entries are the project's own folders
            c.pep508_list([i for i in items if not str(i).lstrip().startswith("-e")], "dev", f"tool.pdm.dev-dependencies.{group}")
    sources = uv.get("sources")
    for name, source in sources.items() if isinstance(sources, dict) else ():
        source = source[0] if isinstance(source, list) and source else source  # one entry per platform
        i = c.index.get(normalize_name("pypi", name)) if isinstance(name, str) and name.strip() else None
        if i is None or not isinstance(source, dict):
            continue
        reason = "workspace" if source.get("workspace") is True else next((k for k in ("path", "git", "url") if k in source), None)
        if reason:  # not the package of that name on PyPI
            c.deps[i] = replace(c.deps[i], constraint="", skipped_reason=reason)


# ============================================================ dispatch
def _classify(path: str) -> Optional[str]:
    if not isinstance(path, str):
        return None
    parts = path.replace("\\", "/").split("/")
    base = parts[-1].lower()
    if base == "package.json":
        return "package.json"
    if base == "pyproject.toml":
        return "pyproject"
    if re.fullmatch(r"requirements.*\.txt", base):
        return "requirements"
    if base.endswith(".txt") and len(parts) >= 2 and parts[-2].lower() == "requirements" and "constraint" not in base:
        return "requirements"  # a constraints file limits versions, but does not name dependencies
    return None


def is_supported_manifest(path: str) -> bool:
    return _classify(path) is not None


def parse_manifest(path: str, content: str, include: Optional[Callable[[str], Optional[ParseResult]]] = None) -> ParseResult:
    kind = _classify(path)
    if kind is None:
        raise ManifestError("unsupported manifest")
    if not isinstance(content, str):
        raise ManifestError("manifest content must be text")
    if len(content.encode("utf-8", errors="surrogatepass")) > MAX_MANIFEST_BYTES:
        raise ManifestError("manifest is larger than 2 MB")
    if kind == "package.json":
        return parse_package_json(content, path)
    if kind == "pyproject":
        return parse_pyproject(content, path)
    result = parse_requirements_txt(content, path, include)
    if is_dev_requirements_path(path):
        result.dependencies = [replace(d, dep_type="dev") for d in result.dependencies]
    return result


_DEV_REQ_WORDS = ("dev", "develop", "development", "test", "tests", "testing", "doc", "docs",
                  "lint", "linting", "ci", "typing", "mypy", "bench", "benchmark", "benchmarks")


def is_dev_requirements_path(path: str) -> bool:
    """requirements-dev.txt, requirements/test.txt, docs/requirements.txt ... are development-only.

    Matches whole words of the file stem (split on - _ .) or any parent directory name,
    so 'requirements-devices.txt' or 'latest/requirements.txt' are not treated as dev."""
    parts = [x for x in re.split(r"[\\/]+", path.strip()) if x]
    if not parts:
        return False
    stem = parts[-1].rsplit(".", 1)[0].lower()
    words = set(re.split(r"[-_.]+", stem))
    dirs = {d.lower() for d in parts[:-1]}
    return bool(words & set(_DEV_REQ_WORDS)) or bool(dirs & set(_DEV_REQ_WORDS))
