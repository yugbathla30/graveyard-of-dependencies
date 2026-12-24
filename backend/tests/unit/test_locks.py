from __future__ import annotations

import json

import pytest

from app.domain import ManifestError
from app.services.parsers.locks import LockFile, _override_name, catalog_entry, is_lock_file, lock_paths_for, locked_version, parse_lock
from app.services.versions import allows

NPM_V3 = json.dumps({"lockfileVersion": 3, "packages": {
    "": {"dependencies": {"lodash": "^4.0.0"}},
    "packages/web": {"name": "web"},
    "node_modules/web": {"resolved": "packages/web", "link": True},
    "node_modules/lodash": {"version": "4.17.10"},
    "node_modules/@scope/a": {"version": "1.2.3"},
    "node_modules/short": {"name": "real-name", "version": "2.0.0"},
    "node_modules/ms": {"version": "2.1.3"},
    "node_modules/debug/node_modules/ms": {"version": "2.0.0"},
    "node_modules/from-git": {"version": "git+ssh://x"},
    "packages/web/node_modules/lodash": {"version": "3.10.1"},
}})
NPM_V1 = json.dumps({"lockfileVersion": 1, "dependencies": {
    "lodash": {"version": "4.17.10"},
    "alias": {"version": "npm:@real/pkg@1.0.0"},
    "debug": {"version": "2.6.9", "dependencies": {"ms": {"version": "2.0.0"}}},
    "gitdep": {"version": "github:a/b#123"},
}})
YARN_1 = '''# yarn lockfile v1


"@babel/core@^7.0.0", "@babel/core@^7.1.0":
  version "7.2.3"
  resolved "https://registry.yarnpkg.com/x"
  dependencies:
    lodash "^4.17.10"
    version "^9.9.9"

lodash@^4.0.0, lodash@^4.17.10:
  version "4.17.11"

lodash@^3.0.0:
  version "3.10.1"

"alias@npm:real@^1.0.0":
  version "1.5.0"
'''
YARN_BERRY = '''__metadata:
  version: 8

"lodash@npm:^4.0.0, lodash@npm:^4.17.10":
  version: 4.17.11
  resolution: "lodash@npm:4.17.11"
  dependencies:
    x: "npm:^1.0.0"
  languageName: node

"react@npm:~18.0.0":
  version: 18.0.1
  resolution: "react@npm:18.0.1"

"web@workspace:packages/web":
  version: 0.0.0-use.local
  resolution: "web@workspace:packages/web"
'''
PNPM_9 = '''---
lockfileVersion: '9.0'

importers:

  .:
    configDependencies: {}
    packageManagerDependencies:
      pnpm:
        specifier: 10.0.0
        version: 10.0.0

packages:

  pnpm@10.0.0:
    resolution: {integrity: sha512-x}

---
lockfileVersion: '9.0'

settings:
  autoInstallPeers: true

catalogs:
  default:
    react:
      specifier: ^18.0.0
      version: 18.2.0

importers:

  .:
    dependencies:
      '@scope/a':
        specifier: ^1.0.0
        version: 1.2.3(react@18.2.0)
      lodash:
        specifier: ^4.0.0
        version: 4.17.10
      short:
        specifier: npm:real-name@^2.0.0
        version: real-name@2.0.0
    devDependencies:
      web:
        specifier: workspace:*
        version: link:packages/web

  packages/web:
    dependencies:
      lodash:
        specifier: ^3.0.0
        version: 3.10.1

packages:

  '@scope/a@1.2.3':
    resolution: {integrity: sha512-x}
    peerDependencies:
      react: ^18.0.0

  lodash@3.10.1:
    resolution: {integrity: sha512-x}

  lodash@4.17.10:
    resolution: {integrity: sha512-x}

snapshots:

  lodash@9.9.9: {}
'''
PNPM_6 = '''lockfileVersion: '6.0'

dependencies:
  '@scope/a':
    specifier: ^1.0.0
    version: 1.2.3(react@18.2.0)

devDependencies:
  lodash:
    specifier: ^4.0.0
    version: 4.17.10

packages:

  /@scope/a@1.2.3(react@18.2.0):
    resolution: {integrity: sha512-x}
    dev: false

  /lodash@4.17.10:
    resolution: {integrity: sha512-x}
'''
PNPM_5 = '''lockfileVersion: 5.4

specifiers:
  lodash: ^4.0.0

dependencies:
  '@scope/a': 1.2.3_react@18.2.0
  lodash: 4.17.10

packages:

  /@scope/a/1.2.3_react@18.2.0:
    resolution: {integrity: sha512-x}

  /lodash/4.17.10:
    resolution: {integrity: sha512-x}
'''
POETRY = '''[[package]]
name = "Requests"
version = "2.19.0"

[[package]]
name = "numpy"
version = "1.26.0"

[[package]]
name = "numpy"
version = "2.1.0"

[[package]]
name = "fork"
version = "1.0"
[package.source]
type = "git"
url = "https://x"

[metadata]
lock-version = "2.0"
'''
UV = '''version = 1
[[package]]
name = "demo"
version = "0.1.0"
source = { editable = "." }

[[package]]
name = "requests"
version = "2.19.0"
source = { registry = "https://pypi.org/simple" }
'''


def pick(lock, manifest, name, constraint):
    return locked_version([lock], manifest, lock.ecosystem, name, constraint)[0]


def test_names():
    assert is_lock_file("a/b/package-lock.json") and is_lock_file("uv.lock")
    assert not is_lock_file("package.json") and not is_lock_file("Pipfile.lock") and not is_lock_file("x-yarn.lock")


def test_npm_v3():
    lock = parse_lock("package-lock.json", NPM_V3)
    assert pick(lock, "package.json", "lodash", "^4.0.0") == "4.17.10"
    assert pick(lock, "package.json", "@scope/a", "^1") == "1.2.3"
    assert pick(lock, "package.json", "real-name", "^2") == "2.0.0"  # npm alias
    assert pick(lock, "package.json", "from-git", "") is None
    # A workspace member sees its own copy first, then the hoisted one.
    assert pick(lock, "packages/web/package.json", "lodash", "^3.0.0") == "3.10.1"
    assert pick(lock, "packages/web/package.json", "@scope/a", "^1") == "1.2.3"
    # A directory that is not a member (an example, a fixture) is not described by this lock file.
    assert pick(lock, "examples/demo/package.json", "lodash", "^4.0.0") is None
    assert lock.versions["ms"] == ["2.1.3", "2.0.0"]
    assert lock.any_version("ms", "2.0.0") == "2.0.0" and lock.any_version("ms", "^2.1.0") == "2.1.3"
    assert lock.any_version("ms", "^3") is None and lock.any_version("nope", "*") is None


def test_npm_v1():
    lock = parse_lock("package-lock.json", NPM_V1)
    assert pick(lock, "package.json", "lodash", "^4.0.0") == "4.17.10"
    assert pick(lock, "package.json", "@real/pkg", "^1.0.0") == "1.0.0"
    assert lock.versions["ms"] == ["2.0.0"] and "ms" not in lock.direct[""] and "gitdep" not in lock.versions


def test_yarn_classic():
    lock = parse_lock("yarn.lock", YARN_1)
    assert pick(lock, "package.json", "@babel/core", "^7.1.0") == "7.2.3"
    assert pick(lock, "package.json", "lodash", "^4.0.0") == "4.17.11"
    assert pick(lock, "packages/old/package.json", "lodash", "^3.0.0") == "3.10.1"
    assert pick(lock, "package.json", "lodash", "^5.0.0") is None
    assert pick(lock, "package.json", "real", "^1.0.0") == "1.5.0"
    assert lock.versions["lodash"] == ["4.17.11", "3.10.1"]


def test_yarn_berry():
    lock = parse_lock("yarn.lock", YARN_BERRY)
    assert pick(lock, "package.json", "lodash", "^4.0.0") == "4.17.11"
    assert pick(lock, "package.json", "react", "catalog:") == "18.0.1"
    assert "web" not in lock.versions  # a workspace member, not something from the registry


def test_pnpm_9_with_two_documents():
    lock = parse_lock("pnpm-lock.yaml", PNPM_9)
    assert pick(lock, "package.json", "@scope/a", "^1.0.0") == "1.2.3"
    assert pick(lock, "package.json", "lodash", "^4.0.0") == "4.17.10"
    assert pick(lock, "package.json", "real-name", "^2.0.0") == "2.0.0"
    assert pick(lock, "package.json", "web", "") is None
    assert pick(lock, "packages/web/package.json", "lodash", "^3.0.0") == "3.10.1"
    assert pick(lock, "examples/package.json", "lodash", "^4.0.0") is None
    assert lock.versions["lodash"] == ["3.10.1", "4.17.10"]  # not 9.9.9 from ``snapshots``
    assert "react" not in lock.direct[""]


@pytest.mark.parametrize("text", [PNPM_6, PNPM_5])
def test_pnpm_single_project(text):
    lock = parse_lock("pnpm-lock.yaml", text)
    assert lock.direct == {"": {"@scope/a": ["1.2.3"], "lodash": ["4.17.10"]}}
    assert lock.versions == {"@scope/a": ["1.2.3"], "lodash": ["4.17.10"]}


def test_poetry_and_uv():
    lock = parse_lock("poetry.lock", POETRY)
    assert pick(lock, "pyproject.toml", "requests", ">=2.0") == "2.19.0"
    assert lock.versions["numpy"] == ["2.1.0", "1.26.0"] and "fork" not in lock.versions
    assert pick(lock, "requirements.txt", "requests", ">=2.0") is None  # poetry does not manage that file
    assert parse_lock("uv.lock", UV).versions == {"requests": ["2.19.0"]}


def test_python_lock_covers_only_its_own_project_and_members():
    lock = parse_lock("uv.lock", UV + '''
[[package]]
name = "demo-web"
version = "0.1.0"
source = { editable = "packages/web" }

[[package]]
name = "demo-docs"
version = "0.1.0"
source = { virtual = "docs" }
''')
    assert pick(lock, "pyproject.toml", "requests", ">=2.0") == "2.19.0"
    assert pick(lock, "packages/web/pyproject.toml", "requests", ">=2.0") == "2.19.0"
    assert pick(lock, "docs/pyproject.toml", "requests", ">=2.0") == "2.19.0"
    assert pick(lock, "examples/tutorial/pyproject.toml", "requests", ">=2.0") is None  # as in the flask repository
    nested = parse_lock("services/api/poetry.lock", POETRY)
    assert pick(nested, "services/api/pyproject.toml", "requests", ">=2.0") == "2.19.0"
    assert pick(nested, "services/api/tools/pyproject.toml", "requests", ">=2.0") is None
    assert pick(nested, "pyproject.toml", "requests", ">=2.0") is None


@pytest.mark.parametrize("name,text", [("package-lock.json", "{"), ("package-lock.json", "[]"), ("package-lock.json", "{}"),
                                       ("yarn.lock", ""), ("yarn.lock", "<html>"), ("pnpm-lock.yaml", "a: [b"),
                                       ("pnpm-lock.yaml", "{"), ("pnpm-lock.yaml", '{"projects": {"."'), ("pnpm-lock.yaml", "{}"),
                                       ("bun.lock", "{}"), ("bun.lock", "[]"), ("bun.lock", '{"workspaces": {}, "packages": {}}'),
                                       ("poetry.lock", "= ="), ("uv.lock", "version = 1"), ("other.lock", "x"),
                                       ("package-lock.json", '{"packages": {"node_modules/a": 3, "node_modules/b": {"version": 4}}}')])
def test_unusable_files_raise(name, text):
    with pytest.raises(ManifestError):
        parse_lock(name, text)


def test_out_of_date_lock_is_reported_not_used():
    lock = parse_lock("package-lock.json", NPM_V3)
    assert locked_version([lock], "package.json", "npm", "lodash", "^5.0.0") == (None, lock, True)


def test_nearest_lock_file_wins():
    outer = LockFile("package-lock.json", "npm", {"": {"a": ["1.0.0"]}, "app": {"a": ["1.0.0"]}}, {}, {"a": ["1.0.0"]})
    inner = LockFile("app/package-lock.json", "npm", {"": {"a": ["2.0.0"]}}, {}, {"a": ["2.0.0"]})
    assert locked_version([outer, inner], "app/package.json", "npm", "a", "*")[0] == "2.0.0"
    assert locked_version([inner, outer], "package.json", "npm", "a", "*")[0] == "1.0.0"


@pytest.mark.parametrize("flip", [False, True])
def test_two_lock_files_in_one_directory_have_a_fixed_order(flip):
    npm, yarn = parse_lock("package-lock.json", NPM_V3), parse_lock("yarn.lock", YARN_1)
    locks = [yarn, npm] if flip else [npm, yarn]
    assert locked_version(locks, "package.json", "npm", "lodash", "^4.0.0")[0] == "4.17.10"  # not 4.17.11 from yarn.lock


def test_any_failure_inside_a_reader_becomes_a_manifest_error(monkeypatch):
    from app.services.parsers import locks as module

    def broken(path, text):
        raise KeyError("surprise")
    monkeypatch.setitem(module._READERS, "yarn.lock", broken)
    with pytest.raises(ManifestError, match="unexpected structure"):
        parse_lock("yarn.lock", YARN_1)


def test_lock_survives_storage():
    lock = parse_lock("package-lock.json", NPM_V3)
    assert LockFile.from_dict(json.loads(json.dumps(lock.to_dict()))) == lock
    older = LockFile.from_dict({"path": "package-lock.json", "ecosystem": "npm", "direct": {"": {"a": "1.0.0"}}})
    assert older.direct == {"": {"a": ["1.0.0"]}}


# Kibana installs redux 5 and, for older code, redux 4 under another name.
TWO_REDUX = [
    ("package-lock.json", json.dumps({"lockfileVersion": 3, "packages": {
        "": {}, "node_modules/a-redux": {"name": "redux", "version": "4.2.1"}, "node_modules/redux": {"version": "5.0.1"},
        "node_modules/redux-v3": {"name": "redux", "version": "3.7.2"}}})),
    ("package-lock.json", json.dumps({"lockfileVersion": 1, "dependencies": {
        "a-redux": {"version": "npm:redux@4.2.1"}, "redux": {"version": "5.0.1"}, "redux-v3": {"version": "npm:redux@3.7.2"}}})),
    ("pnpm-lock.yaml", """importers:
  .:
    dependencies:
      a-redux:
        specifier: npm:redux@4.2.1
        version: redux@4.2.1
      redux:
        specifier: ^5.0.1
        version: 5.0.1
      redux-v3:
        specifier: npm:redux@3.7.2
        version: redux@3.7.2(react@18.0.0)
"""),
    ("yarn.lock", """"a-redux@npm:redux@4.2.1":
  version "4.2.1"

redux@^5.0.1:
  version "5.0.1"

"redux-v3@npm:redux@3.7.2":
  version "3.7.2"
"""),
]


@pytest.mark.parametrize("name, text", TWO_REDUX, ids=["npm 3", "npm 1", "pnpm", "yarn"])
def test_one_package_installed_under_several_names(name, text):
    lock = parse_lock(name, text)
    for constraint, version in [("^5.0.1", "5.0.1"), ("4.2.1", "4.2.1"), ("3.7.2", "3.7.2")]:
        assert locked_version([lock], "package.json", "npm", "redux", constraint) == (version, lock, False)
    if lock.direct:
        assert lock.direct[""]["redux"][0] == "5.0.1"  # the plain name comes first
        assert locked_version([lock], "package.json", "npm", "redux", "^6") == (None, lock, True)


def test_overridden_versions_are_installed_although_the_manifest_says_otherwise():
    """Next.js declares react 19.0.0 and overrides it with a canary. That lock file is not out of date."""
    pnpm = parse_lock("pnpm-lock.yaml", """overrides:
  react: 19.3.0-canary-1
  '@types/node@<20': 20.17.7
  '@hapi/mimos>mime-db': 1.53.0

importers:
  .:
    dependencies:
      react:
        specifier: 19.3.0-canary-1
        version: 19.3.0-canary-1
      '@types/node':
        specifier: 20.17.7
        version: 20.17.7
      vite:
        specifier: ^7
        version: 7.0.0
""")
    assert pnpm.forced == ["react", "@types/node", "mime-db"]
    assert locked_version([pnpm], "package.json", "npm", "react", "19.0.0") == ("19.3.0-canary-1", pnpm, False)
    assert locked_version([pnpm], "package.json", "npm", "@types/node", "^18") == ("20.17.7", pnpm, False)
    assert locked_version([pnpm], "package.json", "npm", "vite", "^8") == (None, pnpm, True)
    yarn = parse_lock("yarn.lock", 'lodash@4.17.21, lodash@^3.0.0:\n  version "4.17.21"\n')  # "resolutions" in package.json
    assert locked_version([yarn], "package.json", "npm", "lodash", "^3.0.0") == ("4.17.21", yarn, False)


def test_one_package_locked_for_different_python_versions():
    """Streamlit: "numpy<2.5; python_version < '3.15'" next to "numpy>=2.5; python_version >= '3.15'"."""
    package = '[[package]]\nname = "numpy"\nversion = "{}"\nsource = {{ registry = "https://pypi.org/simple" }}\n'
    lock = parse_lock("uv.lock", package.format("2.4.6") + package.format("2.5.5"))
    assert pick(lock, "pyproject.toml", "numpy", "<2.5") == "2.4.6" and pick(lock, "pyproject.toml", "numpy", ">=1.25,<3") == "2.5.5"
    assert locked_version([lock], "pyproject.toml", "pypi", "numpy", ">=3") == (None, lock, True)


def test_lock_paths_for():
    available = ["package-lock.json", "yarn.lock", "poetry.lock", "examples/yarn.lock", "packages/web/yarn.lock", "README.md"]
    assert lock_paths_for(["package.json", "packages/web/package.json"], available) == \
        ["package-lock.json", "yarn.lock", "packages/web/yarn.lock"]
    assert lock_paths_for(["pyproject.toml"], available) == ["poetry.lock"]


@pytest.mark.parametrize("eco,constraint,version,expected", [
    ("npm", "^4.0.0", "4.17.10", True), ("npm", "^4.0.0", "5.0.0", False), ("npm", "", "5.0.0", True),
    ("npm", "next", "5.0.0", None), ("npm", "catalog:", "5.0.0", None), ("pypi", ">=2", "2.1", True),
    ("pypi", "^2.0", "3.0", False), ("pypi", "???", "3.0", None), ("pypi", "==2.0b1", "2.0b1", True),
])
def test_allows(eco, constraint, version, expected):
    assert allows(eco, constraint, version) is expected


@pytest.mark.parametrize("name, text", [
    ("uv.lock", '[[package]]\nname = "app"\nsource = { virtual = "." }\n[[package]]\nname = "Shared_Logging"\nversion = "0.0"\nsource = { editable = "libs/logging" }\n'
                '[[package]]\nname = "flask"\nversion = "3.0.0"\nsource = { registry = "https://pypi.org/simple" }\n[[package]]\nname = "zulint"\nversion = "1"\nsource = { git = "https://x" }\n'),
    ("poetry.lock", '[[package]]\nname = "shared-logging"\nversion = "0.0"\n[package.source]\ntype = "directory"\nurl = "libs/logging"\n[[package]]\nname = "flask"\nversion = "3.0.0"\n'),
])
def test_python_locks_name_the_folders_of_the_project(name, text):
    lock = parse_lock(name, text)
    assert "shared-logging" in lock.local and not {"flask", "zulint"} & set(lock.local) and lock.versions == {"flask": ["3.0.0"]}
    assert LockFile.from_dict(lock.to_dict()) == lock and LockFile.from_dict({"path": name, "ecosystem": "pypi"}).local == []


def test_a_lock_that_only_lists_the_project_itself_is_fine():
    for name, text in [("uv.lock", 'version = 1\n[[package]]\nname = "demo"\nversion = "1"\nsource = { editable = "." }\n'),
                       ("yarn.lock", '__metadata:\n  version: 8\n\n"demo@workspace:.":\n  version: 0.0.0-use.local\n')]:
        lock = parse_lock(name, text)
        assert lock.local == ["demo"] and not lock.versions


def test_pnpm_catalogs_and_folders():
    lock = parse_lock("web/pnpm-lock.yaml", """catalogs:
  default:
    '@typescript/native':
      specifier: npm:typescript@7.0.2
      version: 7.0.2
    typescript:
      specifier: npm:@typescript/typescript6@^6.0.0
      version: 6.0.2
    vite:
      specifier: ^8
      version: 8.0.1
  react17:
    react:
      specifier: ^17.0.2
      version: 17.0.2

importers:
  .:
    dependencies:
      typescript:
        specifier: 'catalog:'
        version: '@typescript/typescript6@6.0.2'
      ui:
        specifier: 1.0.0
        version: link:../ui/3d
      injected:
        specifier: 1.0.0
        version: file:../injected(react@18.0.0)
      vite:
        specifier: ^8
        version: 8.0.1(react@18.0.0)
""")
    assert lock.local == ["ui", "injected"] and lock.direct == {"": {"@typescript/typescript6": ["6.0.2"], "vite": ["8.0.1"]}}
    for name, constraint, entry in [
        ("typescript", "catalog:", ("@typescript/typescript6", "6.0.2")), ("@typescript/native", "catalog:default", ("typescript", "7.0.2")),
        ("vite", "catalog:", ("vite", "8.0.1")), ("react", "catalog:react17", ("react", "17.0.2")), ("react", "catalog:", ("react", None)),
    ]:
        assert catalog_entry([lock], "web/package.json", name, constraint) == entry
        assert catalog_entry([lock], "web/template/package.json", name, constraint) == entry  # any folder below the lock file
    assert catalog_entry([lock], "package.json", "vite", "catalog:") == ("vite", None) == catalog_entry([], "package.json", "vite", "catalog:")
    assert LockFile.from_dict(json.loads(json.dumps(lock.to_dict()))) == lock


@pytest.mark.parametrize("key, name", [
    ("react", "react"), ("@types/node", "@types/node"), ("react@18", "react"), ("@types/node@<20", "@types/node"), ("a>b", "b"), ("a@1>@x/b@^2", "@x/b"),
    ("@volar/typescript>typescript@>=7", "typescript"), ("a@>=1 <2>b@>2 || >=3", "b"), ("a>b>c", "c"),
])
def test_names_in_overrides(key, name):
    assert _override_name(key) == name


def test_the_new_pnpm_format():
    """vite: a first document that pins pnpm itself, then the project as JSON with trailing commas."""
    lock = parse_lock("pnpm-lock.yaml", """---
lockfileVersion: '9.0'

importers:

  .:
    packageManagerDependencies:
      pnpm:
        specifier: 12.30.1
        version: 12.30.1

---
{
\t"lockfileVersion": "13.0",

\t"settings": {
\t\t"overrides": {
\t\t\t"vite": "workspace:*",
\t\t\t"@volar/typescript>typescript@>=7": "-",
\t\t},
\t},

\t"projects": {
\t\t".": {
\t\t\t"devDependencies": {
\t\t\t\t"rollup": {
\t\t\t\t\t"specifier": "^4.59.0",
\t\t\t\t\t"version": "4.64.9",
\t\t\t\t},
\t\t\t\t"vite": "workspace:*",
\t\t\t},
\t\t},
\t\t"playground/ssr": {
\t\t\t"name": "ssr",
\t\t\t"dependencies": {
\t\t\t\t"react-fake-client": {
\t\t\t\t\t"specifier": "npm:react@^19.3.1",
\t\t\t\t\t"version": "react@19.3.1",
\t\t\t\t},
\t\t\t\t"vue": {
\t\t\t\t\t"specifier": "^3.5.48",
\t\t\t\t\t"version": "3.5.48",
\t\t\t\t\t"with": {
\t\t\t\t\t\t"typescript": "7.1.2",
\t\t\t\t\t},
\t\t\t\t},
\t\t\t},
\t\t},
\t},

\t"packages": {
\t\t"rollup@4.64.9": {
\t\t\t"deprecated": "odd text, ] \\" }, {",
\t\t},
\t\t"@types/node@22.0.0": {},
\t},
}
""")
    assert lock.direct == {"": {"rollup": ["4.64.9"]}, "playground/ssr": {"react": ["19.3.1"], "vue": ["3.5.48"]}}
    assert lock.local == ["vite"] and lock.forced == ["vite", "typescript"]
    assert lock.versions == {"rollup": ["4.64.9"], "@types/node": ["22.0.0"]}


BUN = """{
  "lockfileVersion": 1,
  "workspaces": {
    "": {
      "name": "root",
      "dependencies": { "react": "^18", "typescript": "catalog:", },
    },
    "packages/web": {
      "name": "@app/web",
      "dependencies": { "@app/ui": "1.0.0", "react": "^19", "old-react": "npm:react@^17", },
    },
    "packages/ui": { "name": "@app/ui", },
  },
  "overrides": { "ms": "2.0.0", },
  "catalog": { "typescript": "npm:@typescript/typescript6@^6", "missing": "1", },
  "catalogs": { "test": { "react": "18.2.0", }, },
  "packages": {
    "@app/ui": ["@app/ui@workspace:packages/ui"],

    "@app/web": ["@app/web@workspace:packages/web"],

    "forked": ["forked@github:me/forked#abc1234", {}, "me-forked-abc1234"],

    "ms": ["ms@2.0.0", "", {}, "sha512-x=="],

    "old-react": ["react@17.0.2", "", {}, "sha512-x=="],

    "react": ["react@18.3.1", "", { "dependencies": { "loose-envify": "^1.1.0" } }, "sha512-x=="],

    "typescript": ["@typescript/typescript6@6.0.2", "", { "bin": { "tsc": "bin/tsc" } }, "sha512-x=="],

    "@app/web/react": ["react@19.2.0", "", {}, "sha512-x=="],

    "@app/web/react/scheduler": ["scheduler@0.27.0", "", {}, "sha512-x=="],
  }
}
"""


def test_bun():
    lock = parse_lock("bun.lock", BUN)
    assert is_lock_file("web/bun.lock") and not is_lock_file("bun.lockb")  # the older binary form
    assert pick(lock, "package.json", "react", "^18") == "18.3.1" and pick(lock, "package.json", "react", "^17") == "17.0.2"
    assert pick(lock, "packages/web/package.json", "react", "^19") == "19.2.0"
    assert pick(lock, "packages/ui/package.json", "react", "*") == "18.3.1" and pick(lock, "examples/a/package.json", "react", "*") is None
    assert catalog_entry([lock], "package.json", "typescript", "catalog:") == ("@typescript/typescript6", "6.0.2")
    assert catalog_entry([lock], "package.json", "react", "catalog:test") == ("react", "18.3.1")
    assert lock.local == ["@app/web", "@app/ui"] and lock.versions["react"] == ["17.0.2", "18.3.1", "19.2.0"] and "forked" not in lock.versions
    assert locked_version([lock], "package.json", "npm", "ms", "^2.1.0") == ("2.0.0", lock, False)  # overridden
    assert LockFile.from_dict(json.loads(json.dumps(lock.to_dict()))) == lock
