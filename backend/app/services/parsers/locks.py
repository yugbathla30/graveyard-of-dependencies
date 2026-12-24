"""Lock files: which version is really installed.

A manifest says ``^4.0.0``; only the lock file says ``4.17.10``. The security score depends on that
difference. Supported: package-lock.json / npm-shrinkwrap.json (v1 to v3), yarn.lock (classic and berry),
pnpm-lock.yaml (v5 to v9, and v13), bun.lock, poetry.lock, uv.lock and pdm.lock.

Files are only read as text. A parsed lock is reduced to names and versions, so it is small enough to be
stored with the scan and reused by monitoring.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from packaging.version import InvalidVersion, Version

from app.domain import ManifestError
from app.services.normalize import normalize_name
from app.services.versions import allows, npm_semver

try:  # Python >= 3.11
    import tomllib
except ImportError:  # pragma: no cover - 3.10
    import tomli as tomllib  # type: ignore[no-redef]

MAX_LOCK_BYTES = 5_000_000

LOCK_FILES = {
    "npm-shrinkwrap.json": "npm", "package-lock.json": "npm", "yarn.lock": "npm", "pnpm-lock.yaml": "npm", "bun.lock": "npm",
    "poetry.lock": "pypi", "uv.lock": "pypi", "pdm.lock": "pypi",
}
_ORDER = {name: i for i, name in enumerate(LOCK_FILES)}


def _split(path: str) -> Tuple[str, str]:
    head, _, base = path.replace("\\", "/").rpartition("/")
    return head, base


def is_lock_file(path: str) -> bool:
    return isinstance(path, str) and _split(path)[1] in LOCK_FILES


@dataclass
class LockFile:
    path: str
    ecosystem: str
    # directory (relative to the lock file, "" = its own) -> name -> versions a manifest there gets. There are several
    # when a package is also installed under other names ("redux-v4": "npm:redux@4"); those follow the plain one.
    # For Python locks only the directories matter: every member shares one environment.
    direct: Dict[str, Dict[str, List[str]]] = field(default_factory=dict)
    ranges: Dict[str, str] = field(default_factory=dict)       # yarn: "name@range" -> version
    versions: Dict[str, List[str]] = field(default_factory=dict)  # name -> every locked version, hoisted first
    local: List[str] = field(default_factory=list)  # packages that are folders of the project, not downloads
    # pnpm and bun: what "catalog:" in a manifest stands for: catalog -> name in the manifest -> [package, version]
    catalogs: Dict[str, Dict[str, List[str]]] = field(default_factory=dict)
    forced: List[str] = field(default_factory=list)  # pnpm and bun: packages whose version the project overrides

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "LockFile":
        direct = {where: {n: v if isinstance(v, list) else [v] for n, v in deps.items()}
                  for where, deps in (d.get("direct") or {}).items()}
        return cls(d["path"], d["ecosystem"], direct, d.get("ranges") or {}, d.get("versions") or {},
                   d.get("local") or [], d.get("catalogs") or {}, d.get("forced") or [])

    def _add_direct(self, directory: str, name: str, version: str, alias: bool) -> None:
        have = self.direct.setdefault(directory, {}).setdefault(name, [])
        if version not in have:
            have.insert(len(have) if alias else 0, version)

    def _relative(self, manifest_path: str) -> Optional[str]:
        """Directory of the manifest relative to this lock file, or None when it lies outside."""
        base, here = _split(manifest_path)[0], _split(self.path)[0]
        if base == here:
            return ""
        if not here:
            return base
        return base[len(here) + 1:] if base.startswith(here + "/") else None

    def direct_versions(self, manifest_path: str, name: str, constraint: str) -> List[str]:
        """Versions of a dependency declared in ``manifest_path``, the likeliest first. Empty when this lock does not say."""
        rel = self._relative(manifest_path)
        if rel is None:
            return []
        if self.ecosystem == "pypi":
            # Requirements files are not what these tools lock, and a project in a subdirectory (an example, say)
            # has its own environment unless the lock lists it as a workspace member.
            if _split(manifest_path)[1].lower() != "pyproject.toml" or rel not in self.direct:
                return []
            return self.versions.get(name) or []
        if self.ranges:
            exact = self.ranges.get(f"{name}@{constraint}")
            if exact is None and constraint.startswith("catalog:"):  # the range is defined elsewhere
                known = self.versions.get(name) or []
                return known if len(known) == 1 else []
            return [exact] if exact else []
        if rel not in self.direct:
            return []  # not a member of this workspace
        return self.direct[rel].get(name) or self.direct.get("", {}).get(name) or []

    def is_override(self, name: str) -> bool:
        """May the installed version lie outside the range in the manifest? A yarn lock file lists every range with the
        version it got, so there it always means that the project overrides it ("resolutions")."""
        return bool(self.ranges) or name in self.forced

    def any_version(self, name: str, constraint: str) -> Optional[str]:
        """Version of a transitive dependency: a locked one that fits ``constraint``."""
        if self.ranges and f"{name}@{constraint}" in self.ranges:
            return self.ranges[f"{name}@{constraint}"]
        return next((v for v in self.versions.get(name) or [] if allows(self.ecosystem, constraint, v) is not False), None)


class _Versions:
    """Collects name -> versions, keeping first-seen order without duplicates."""

    def __init__(self) -> None:
        self.map: Dict[str, List[str]] = {}

    def add(self, name: str, version: str) -> None:
        seen = self.map.setdefault(name, [])
        if version not in seen:
            seen.append(version)


def _npm_ok(version: Any) -> bool:
    return isinstance(version, str) and npm_semver.parse_version(version) is not None


# ---------------------------------------------------------------- npm
def _npm_lock(path: str, text: str) -> LockFile:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise ManifestError(f"invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ManifestError("lock file must contain a JSON object")
    lock = LockFile(path, "npm")
    hoisted, nested = _Versions(), _Versions()
    packages = data.get("packages")
    if isinstance(packages, dict):  # v2, v3: keyed by install path
        lock.direct[""] = {}
        for key, entry in packages.items():
            if not isinstance(entry, dict):
                continue
            where, marker, name = key.rpartition("node_modules/")
            if entry.get("link"):
                if marker and name not in lock.local:
                    lock.local.append(name)
                continue
            if not marker:
                lock.direct.setdefault(key, {})  # the project itself or a workspace member
                continue
            real = entry["name"] if isinstance(entry.get("name"), str) else name  # differs for an aliased install
            if not _npm_ok(entry.get("version")):
                continue
            top = "node_modules/" not in where
            (hoisted if top and not where else nested).add(real, entry["version"])
            if top:
                lock._add_direct(where.rstrip("/"), real, entry["version"], alias=real != name)
    elif isinstance(data.get("dependencies"), dict):  # v1: nested tree
        lock.direct[""] = {}
        stack: List[Tuple[Dict[str, Any], bool]] = [(data["dependencies"], True)]
        while stack:
            deps, top = stack.pop()
            for name, entry in deps.items():
                if not isinstance(entry, dict):
                    continue
                version = entry.get("version")
                alias = isinstance(version, str) and version.startswith("npm:")
                if alias:
                    name, _, version = version[4:].rpartition("@")
                if name and _npm_ok(version):
                    (hoisted if top else nested).add(name, version)
                    if top:
                        lock._add_direct("", name, version, alias)
                if isinstance(entry.get("dependencies"), dict):
                    stack.append((entry["dependencies"], False))
    for name, vs in nested.map.items():
        for v in vs:
            hoisted.add(name, v)
    lock.versions = hoisted.map
    return lock


# ---------------------------------------------------------------- yarn
_YARN_VERSION = re.compile(r'^  version:? "?([^"\s]+)"?\s*$')
_YARN_RESOLUTION = re.compile(r'^  resolution: "?((?:@[^/"]+/)?[^@"]+)@npm:')


def _yarn_lock(path: str, text: str) -> LockFile:
    lock, seen = LockFile(path, "npm"), _Versions()
    specs: List[str] = []
    version: Optional[str] = None
    real: Optional[str] = None

    def flush() -> None:
        if not specs or not _npm_ok(version):
            return
        if str(version).endswith("-use.local"):  # a workspace member
            lock.local.extend({n for spec in specs if (n := spec[:max(spec.find("@", 1), 0)])} - set(lock.local))
            return
        for spec in specs:
            at = spec.find("@", 1)
            if at < 0:
                continue
            name, rng = spec[:at], spec[at + 1:]
            if rng.startswith("npm:"):
                rng = rng[4:]
                alias = rng.rfind("@")
                if alias > 0:  # "alias@npm:real@range"
                    name, rng = rng[:alias], rng[alias + 1:]
            name = real or name
            lock.ranges[f"{name}@{rng}"] = version  # type: ignore[assignment]
            seen.add(name, version)  # type: ignore[arg-type]

    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if not line.startswith(" "):
            flush()
            specs, version, real = [s.strip().strip('"') for s in line.rstrip().rstrip(":").split(",")], None, None
            continue
        if version is None and (m := _YARN_VERSION.match(line)):
            version = m.group(1)
        elif m := _YARN_RESOLUTION.match(line):
            real = m.group(1)
    flush()
    lock.versions = seen.map
    return lock


# ---------------------------------------------------------------- bun
_TRAILING_COMMA = re.compile(r'("(?:[^"\\]|\\.)*")|,(?=\s*[}\]])')


def _loose_json(text: str) -> Any:
    """JSON with a comma after the last entry of a list or an object."""
    return json.loads(_TRAILING_COMMA.sub(lambda m: m.group(1) or "", text))


def _override_name(key: str) -> str:
    """"react", "react@>=18" and "parent>react" all override react."""
    name = re.split(r"(?<=[^ |@])>", key)[-1]  # not the ">" of a range
    return name[:name.find("@", 1)] if "@" in name[1:] else name


def _bun_lock(path: str, text: str) -> LockFile:
    data = _loose_json(text)
    lock, hoisted, nested = LockFile(path, "npm"), _Versions(), _Versions()
    members: Dict[str, str] = {}
    for where, project in data["workspaces"].items():
        lock.direct[where] = {}
        if where and project.get("name"):
            members[project["name"]] = where
    lock.local = list(members)
    installed: Dict[str, List[str]] = {}
    for key, entry in data["packages"].items():  # "react", or "web/react" for the copy that only web gets
        real, _, version = entry[0].rpartition("@")
        if not real or not _npm_ok(version):  # a folder, a git reference or a link
            continue
        *parents, name = re.findall(r"(?:@[^/]+/)?[^/]+", key)
        (nested if parents else hoisted).add(real, version)
        where = "" if not parents else members.get(parents[0]) if len(parents) == 1 else None
        if where is not None:
            lock._add_direct(where, real, version, alias=real != name)
        if not parents:
            installed[name] = [real, version]
    for name, vs in nested.map.items():
        for v in vs:
            hoisted.add(name, v)
    lock.versions = hoisted.map
    lock.forced = [_override_name(k) for k in data.get("overrides") or {}]
    for catalog, entries in {"default": data.get("catalog"), **(data.get("catalogs") or {})}.items():
        if entries:
            lock.catalogs[catalog] = {name: installed[name] for name in entries if name in installed}
    return lock


# ---------------------------------------------------------------- pnpm
_PNPM_DEPS = {"dependencies", "devDependencies", "optionalDependencies"}
_PNPM_PACKAGE = re.compile(r"^/?((?:@[^/@]+/)?[^/@]+)[@/](\d[^(_:]*)")


def _pnpm_version(value: str) -> str:
    """Strip quotes and the peer suffix: ``1.2.3(react@18.0.0)`` (v6+) or ``1.2.3_react@18.0.0`` (v5)."""
    return re.split(r"[(_]", value.strip().strip("'\""), maxsplit=1)[0]


def _pnpm_lock(path: str, text: str) -> LockFile:
    """A file may hold several YAML documents; their entries are merged."""
    lock, seen = LockFile(path, "npm"), _Versions()
    for document in re.split(r"(?m)^---[ \t]*$", text):
        (_pnpm_json if document.lstrip().startswith("{") else _pnpm_yaml)(lock, seen, document)
    lock.versions = seen.map
    return lock


def _pnpm_json(lock: LockFile, seen: _Versions, text: str) -> None:
    """Format 13, which pnpm 12 can write and pnpm 13 is going to write: JSON with trailing commas."""
    data = _loose_json(text)
    for where, project in data["projects"].items():
        importer = "" if where == "." else where
        lock.direct.setdefault(importer, {})
        for group in _PNPM_DEPS:
            for name, entry in (project.get(group) or {}).items():
                _pnpm_direct(lock, importer, name, str(entry.get("version") if isinstance(entry, dict) else entry))
    for key in data.get("packages") or {}:
        _pnpm_package(seen, key)
    lock.forced += [_override_name(k) for k in (data.get("settings") or {}).get("overrides") or {}]
    for catalog, entries in (data.get("catalogs") or {}).items():
        for name, entry in entries.items():
            for key in ("specifier", "version"):
                _pnpm_catalog(lock, catalog, name, key, str(entry.get(key)))


def _pnpm_yaml(lock: LockFile, seen: _Versions, text: str) -> None:
    """pnpm writes very regular YAML (two-space indent, one key per line), so a line reader is enough."""
    section = importer = group = dep = ""
    base = 0  # indent of an importer's keys: 4 inside ``importers:``, 0 for a single project
    for raw in text.splitlines():
        line = raw.rstrip()
        body = line.lstrip(" ")
        if not body or body.startswith("#"):
            continue
        indent = len(line) - len(body)
        key, _, value = body.partition(": ") if ": " in body else (body.rstrip(":"), "", "")
        key = key.strip("'\"")
        if indent == 0:
            section, group, dep = key, "", ""
            if key in _PNPM_DEPS:
                section, importer, group, base = "importers", "", key, 0
                lock.direct.setdefault("", {})
            continue
        if section == "catalogs":
            if indent == 2:
                group = key
            elif indent == 4:
                dep = key
            else:
                _pnpm_catalog(lock, group, dep, key, value)
        elif section == "overrides" and indent == 2:
            lock.forced.append(_override_name(key))
        elif section == "packages" and indent == 2:
            _pnpm_package(seen, key)
        elif section == "importers":
            if indent == 2 and not group:
                importer, base = ("" if key == "." else key), 4
                lock.direct.setdefault(importer, {})
            elif base == 4 and indent == 2:
                importer, group = ("" if key == "." else key), ""
                lock.direct.setdefault(importer, {})
            elif base == 4 and indent == 4:
                group = key if key in _PNPM_DEPS else "-"
            elif group in _PNPM_DEPS and indent == base + 2:
                dep = key
                if value:  # v5: "name: 1.2.3"
                    _pnpm_direct(lock, importer, dep, value)
            elif group in _PNPM_DEPS and indent == base + 4 and key == "version":
                _pnpm_direct(lock, importer, dep, value)


def _pnpm_package(seen: _Versions, key: str) -> None:
    m = _PNPM_PACKAGE.match(key)
    if m and _npm_ok(m.group(2)):
        seen.add(m.group(1), m.group(2))


def _pnpm_catalog(lock: LockFile, catalog: str, name: str, key: str, value: str) -> None:
    """``specifier`` comes before ``version``. It says "npm:real-name@^1" when the catalog gives a package another name."""
    value = value.strip("'\"")
    if key == "specifier" and value.startswith("npm:"):
        lock.catalogs.setdefault(catalog, {})[name] = [value[4:].rpartition("@")[0] or name]
    elif key == "version" and _npm_ok(_pnpm_version(value)):
        lock.catalogs.setdefault(catalog, {}).setdefault(name, [name]).append(_pnpm_version(value))


def _pnpm_direct(lock: LockFile, importer: str, name: str, value: str) -> None:
    value = value.strip().strip("'\"")
    if value.startswith(("link:", "file:", "workspace:")):
        if name not in lock.local:
            lock.local.append(name)
        return
    alias = None if _npm_ok(_pnpm_version(value)) else _PNPM_PACKAGE.match(value)
    if alias:  # "real-name@1.2.3" or "/real-name/1.2.3"
        name, value = alias.group(1), alias.group(2)
    version = _pnpm_version(value)
    if _npm_ok(version):  # git references are not registry versions
        lock._add_direct(importer, name, version, alias=alias is not None)


# ---------------------------------------------------------------- Python
def _toml_lock(path: str, text: str) -> LockFile:
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError, RecursionError) as e:
        raise ManifestError(f"invalid TOML: {e}") from e
    found: Dict[str, List[Version]] = {}
    members: Dict[str, Dict[str, List[str]]] = {"": {}}
    local: List[str] = []
    packages = data.get("package")
    for p in packages if isinstance(packages, list) else []:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str):
            continue
        source = p.get("source")
        if isinstance(source, dict) and ({"directory", "editable", "virtual"} & set(source) or source.get("type") == "directory"):
            local.append(normalize_name("pypi", p["name"]))
        if not isinstance(p.get("version"), str):
            continue
        if isinstance(source, dict) and {"git", "path", "directory", "editable", "virtual", "url"} & set(source):
            own = source.get("editable") or source.get("virtual")
            if isinstance(own, str):  # uv: the project itself (".") or a workspace member ("packages/web")
                members["" if own == "." else own.strip("/")] = {}
            continue  # not installed from the index
        try:
            found.setdefault(normalize_name("pypi", p["name"]), []).append(Version(p["version"]))
        except (InvalidVersion, ValueError):
            continue
    # One package can be locked at several versions for different Python versions: newest first.
    return LockFile(path, "pypi", direct=members, versions={n: [str(v) for v in sorted(set(vs), reverse=True)] for n, vs in found.items()},
                    local=local)


_READERS = {"npm-shrinkwrap.json": _npm_lock, "package-lock.json": _npm_lock, "yarn.lock": _yarn_lock,
            "pnpm-lock.yaml": _pnpm_lock, "bun.lock": _bun_lock, "poetry.lock": _toml_lock, "uv.lock": _toml_lock, "pdm.lock": _toml_lock}


def parse_lock(path: str, content: str) -> LockFile:
    """Raises ``ManifestError`` when the file cannot be read or holds no usable versions."""
    base = _split(path)[1]
    if base not in _READERS:
        raise ManifestError("unsupported lock file")
    if not isinstance(content, str):
        raise ManifestError("lock file content must be text")
    if len(content) > MAX_LOCK_BYTES:
        raise ManifestError(f"lock file is larger than {MAX_LOCK_BYTES // 1_000_000} MB")
    try:
        lock = _READERS[base](path, content.lstrip("\ufeff"))
    except ManifestError:
        raise
    except Exception as exc:  # noqa: BLE001 - a lock file is optional input: whatever is wrong with it, scans go on
        raise ManifestError(f"unexpected structure ({type(exc).__name__})") from exc
    if not lock.versions and not any(lock.direct.values()) and not lock.local:
        raise ManifestError("no locked versions found")
    return lock


# ---------------------------------------------------------------- choosing
def lock_paths_for(manifests: Iterable[str], available: Iterable[str]) -> List[str]:
    """Lock files that can apply to these manifests: in the same directory or in a parent directory."""
    manifests = list(manifests)
    dirs = set()
    for m in manifests:
        parts = _split(m)[0].split("/") if _split(m)[0] else []
        dirs |= {"/".join(parts[:i]) for i in range(len(parts) + 1)}
    ecosystems = {"npm" if _split(m)[1] == "package.json" else "pypi" for m in manifests}
    found = [p for p in available if is_lock_file(p) and _split(p)[0] in dirs and LOCK_FILES[_split(p)[1]] in ecosystems]
    return sorted(found, key=lambda p: (p.count("/"), _split(p)[0], _ORDER[_split(p)[1]]))


def catalog_entry(locks: List[LockFile], manifest_path: str, name: str, constraint: str) -> Tuple[str, Optional[str]]:
    """The package behind ``"<name>": "catalog:<catalog>"`` in a pnpm project, and its version. A catalog can give a
    package another name: in Ghost, "typescript" is ``@typescript/typescript6``."""
    catalog = constraint.partition(":")[2].strip() or "default"
    for lock in sorted(locks, key=lambda k: -len(_split(k.path)[0])):
        entry = lock.catalogs.get(catalog, {}).get(name)
        if entry and len(entry) == 2 and lock._relative(manifest_path) is not None:
            return entry[0], entry[1]
    return name, None


def locked_version(locks: List[LockFile], manifest_path: str, ecosystem: str, name: str,
                   constraint: str) -> Tuple[Optional[str], Optional[LockFile], bool]:
    """-> (version, lock file it came from, lock file is out of date).

    The nearest lock file wins; two in one directory are tried in the order of ``LOCK_FILES``. When a package is locked at
    several versions, the one that fits is used. If none fits and the project does not override the version, the
    manifest was edited after locking; that is then reported as out of date and not used."""
    nearest = sorted((k for k in locks if k.ecosystem == ecosystem),
                     key=lambda k: (-len(_split(k.path)[0]), _ORDER.get(_split(k.path)[1], len(_ORDER))))
    for lock in nearest:
        found = lock.direct_versions(manifest_path, name, constraint)
        if not found:
            continue
        fits = next((v for v in found if allows(ecosystem, constraint, v) is not False), None)
        if fits is None and not lock.is_override(name):
            return None, lock, _split(lock.path)[0] == _split(manifest_path)[0]
        return fits or found[0], lock, False
    return None, None, False
