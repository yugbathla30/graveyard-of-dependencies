"""Which files and names of a project count: nested requirement files, npm aliases, templates, and the project's own packages."""
from __future__ import annotations

import json

import pytest

from app import cli
from app.db.models import DependencyEdge, Package, ProjectDependency, Scan
from app.db.session import session_scope
from app.workers.pipeline import beside, included_paths, run_scan

from .fakes import FakeGithub, npm_doc, pypi_doc, standard_providers


@pytest.fixture
def scan_repo(ctx, session_factory, make_scan):
    async def scan(files, **docs):
        providers = ctx.providers = standard_providers()
        providers.pypi.docs = {n: pypi_doc(n, "1.0.0") for n in ("flask", "click", "celery", "sphinx", "urllib3")}
        providers.npm.docs = docs
        providers.github = FakeGithub(trees={("o", "r"): ("main", list(files))}, files={("o", "r", p): c for p, c in files.items()})
        scan_id = make_scan(repo="o/r")
        await run_scan(scan_id, ctx)
        with session_scope(session_factory) as s:
            sc = s.get(Scan, scan_id)
            deps = {(p.display_name if p else d.name): (d.dep_type, d.source_files) for d, p in
                    s.query(ProjectDependency, Package).outerjoin(Package, Package.id == ProjectDependency.package_id)
                    .filter(ProjectDependency.scan_id == scan_id, ProjectDependency.direct.is_(True))}
            return sc.status, deps, list(sc.warnings or []), [m["path"] for m in sc.manifests]
    return scan


async def test_files_with_other_names_are_read_through_the_file_that_names_them(scan_repo):
    status, deps, warnings, manifests = await scan_repo({
        "requirements.txt": "-r reqs/base.in\n-c reqs/limits.txt\n",
        "reqs/base.in": "flask\n-r ../shared/extras\n",
        "shared/extras": "click\n-r ../reqs/base.in\n",  # a circle
        "reqs/limits.txt": "click==1.0.0\nurllib3==1.0.0\n",
    })
    assert status == "completed" and set(deps) == {"flask", "click"} and not warnings
    assert manifests == ["requirements.txt"] and deps["click"][1] == ["requirements.txt"]


async def test_a_file_that_is_scanned_anyway_is_not_reported(scan_repo):
    status, deps, warnings, manifests = await scan_repo({
        "requirements.txt": "flask\n", "requirements-dev.txt": "-r requirements.txt\nsphinx\n"})
    assert status == "completed" and not warnings
    assert deps["flask"] == ("prod", ["requirements.txt"]) and deps["sphinx"][0] == "dev"
    assert sorted(manifests) == ["requirements-dev.txt", "requirements.txt"]


async def test_missing_files_are_still_reported(scan_repo):
    _, deps, warnings, _ = await scan_repo({"requirements.txt": "flask\n-r gone.txt\n-r ../../etc/passwd\n"})
    assert set(deps) == {"flask"}
    assert warnings == ["requirements.txt: nested requirement file not followed: gone.txt",
                        "requirements.txt: nested requirement file not followed: ../../etc/passwd"]


async def test_constraints_in_a_requirements_folder_are_not_dependencies(scan_repo):
    _, deps, warnings, manifests = await scan_repo({
        "requirements/base.txt": "flask\n-c constraints.txt\n", "requirements/constraints.txt": "flask==1.0.0\nclick==1.0.0\n"})
    assert set(deps) == {"flask"} and manifests == ["requirements/base.txt"] and not warnings


async def test_project_templates_are_not_manifests(scan_repo):
    _, deps, warnings, manifests = await scan_repo({
        "requirements.txt": "flask\n", "{{cookiecutter.slug}}/requirements.txt": "{% if x %}click{% endif %}\n"})
    assert set(deps) == {"flask"} and manifests == ["requirements.txt"] and not warnings


async def test_an_alias_inside_a_dependency_leads_to_the_real_package(scan_repo, session_factory):
    """``@isaacs/cliui`` depends on "string-width-cjs": "npm:string-width@^1". That other name belongs to a stranger."""
    status, _, _, _ = await scan_repo(
        {"package.json": json.dumps({"dependencies": {"cliui": "^1"}})},
        **{"cliui": npm_doc("cliui", {"1.0.0": {"string-width-cjs": "npm:string-width@^1.0.0", "fork": "github:me/fork"}}),
           "string-width": npm_doc("string-width"), "string-width-cjs": npm_doc("string-width-cjs"), "fork": npm_doc("fork")})
    with session_scope(session_factory) as s:
        assert {p.display_name for p in s.query(Package)} == {"cliui", "string-width"} and s.query(DependencyEdge).count() == 2
    assert status == "completed"


def test_paths_never_leave_the_project():
    assert beside("requirements/dev.txt", "base.in") == "requirements/base.in"
    assert beside("requirements/dev.txt", "../base.in") == "base.in" and beside("a.txt", "x\\y.txt") == "x/y.txt"
    assert beside("a.txt", "../b.txt") is None and beside("a.txt", "/etc/passwd") is None and beside("a.txt", "") is None
    assert included_paths([("a.txt", "-r b.in\n-r b.in\n-r c.in"), ("package.json", "-r d.in")], {"c.in"}) == ["b.in"]


def test_the_command_line_follows_nested_files_inside_the_project(monkeypatch, tmp_path, capsys):
    providers = standard_providers()
    providers.pypi.docs = {n: pypi_doc(n) for n in ("flask", "click", "secret")}
    monkeypatch.setattr(cli, "provider_factory", lambda settings: providers)
    (tmp_path / "outside.in").write_text("secret\n")
    root = tmp_path / "proj"
    (root / "deps").mkdir(parents=True)
    (root / "requirements.txt").write_text("-r deps/base.in\n-r ../outside.in\n")
    (root / "deps" / "base.in").write_text("flask\n-r more.in\n")
    (root / "deps" / "more.in").write_text("click\n-r base.in\n")
    for target in (root, root / "requirements.txt"):
        assert cli.main(["scan", str(target), "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert {d["name"] for d in out["dependencies"]} == {"flask", "click"}
        assert out["warnings"] == ["requirements.txt: nested requirement file not followed: ../outside.in"]


# ---------------------------------------------------------------- the project's own packages
YARN = """__metadata:
  version: 8

"left-pad@npm:^1.0.0":
  version: 1.0.0
  resolution: "left-pad@npm:1.0.0"

"tsconfig@npm:5.0.0, tsconfig@workspace:packages/tsconfig":
  version: 0.0.0-use.local
  resolution: "tsconfig@workspace:packages/tsconfig"
"""
NPM = json.dumps({"lockfileVersion": 3, "packages": {
    "": {"dependencies": {"left-pad": "^1.0.0"}}, "tools/tsconfig": {"version": "5.0.0"}, "node_modules/left-pad": {"version": "1.0.0"},
    "node_modules/tsconfig": {"resolved": "tools/tsconfig", "link": True}}})
PNPM = """lockfileVersion: '9.0'
importers:
  .:
    dependencies:
      left-pad:
        specifier: ^1.0.0
        version: 1.0.0
      tsconfig:
        specifier: 5.0.0
        version: link:packages/tsconfig
packages:
  left-pad@1.0.0:
    resolution: {integrity: x}
"""


@pytest.mark.parametrize("lock", [("yarn.lock", YARN), ("package-lock.json", NPM), ("pnpm-lock.yaml", PNPM)], ids=lambda v: v[0])
async def test_a_folder_of_the_project_is_not_the_registry_package_of_that_name(scan_repo, session_factory, lock):
    """strapi has private folders called "tsconfig" and "eslint-config-custom". npm has packages of the same name."""
    manifest = json.dumps({"name": "root", "dependencies": {"left-pad": "^1.0.0", "tsconfig": "5.0.0"}})
    status, deps, warnings, _ = await scan_repo({"package.json": manifest, lock[0]: lock[1]},
                                                **{"left-pad": npm_doc("left-pad"), "tsconfig": npm_doc("tsconfig")})
    with session_scope(session_factory) as s:
        assert [p.display_name for p in s.query(Package)] == ["left-pad"]
        assert {d.name: d.skipped_reason for d in s.query(ProjectDependency)} == {"left-pad": None, "tsconfig": "workspace"}
    assert status == "completed" and not warnings


async def test_packages_that_depend_on_each_other_inside_the_project(scan_repo, session_factory):
    """electron: "@electron-ci/echo": "*" is a folder next door. Plain ranges do not say so, but its package.json does."""
    status, _, warnings, _ = await scan_repo({
        "package.json": json.dumps({"dependencies": {"left-pad": "^1", "@electron-ci/echo": "*"}}),
        "spec/echo/package.json": json.dumps({"name": "@electron-ci/echo"}),
        "pyproject.toml": "[project]\nname = 'Wag_Tail'\ndependencies = ['flask']\n",
        "template/requirements.txt": "wag.tail==8.2a0\nclick\n",
    }, **{"left-pad": npm_doc("left-pad")})
    with session_scope(session_factory) as s:
        skipped = {d.name: d.skipped_reason for d in s.query(ProjectDependency) if d.skipped_reason}
    assert skipped == {"@electron-ci/echo": "workspace", "wag.tail": "workspace"} and status == "completed" and not warnings


@pytest.mark.parametrize("range_, version, skipped", [
    ("^1.0.0", "1.4.0", True), ("*", "0.0.0", True), ("^1.0.0", None, True),  # the folder is what gets installed
    ("^1.0.0", "2.0.0", False), ("1.0.0", "0.0.0-dev", False),                # an older release from the registry
])
async def test_a_folder_counts_only_when_its_version_fits(scan_repo, session_factory, range_, version, skipped):
    about = {"name": "left-pad", **({"version": version} if version else {})}
    await scan_repo({"package.json": json.dumps({"dependencies": {"left-pad": range_, "other": "1"}}),
                     "packages/left-pad/package.json": json.dumps(about)},
                    **{"left-pad": npm_doc("left-pad"), "other": npm_doc("other")})
    with session_scope(session_factory) as s:
        assert {d.name: d.skipped_reason for d in s.query(ProjectDependency)}["left-pad"] == ("workspace" if skipped else None)


async def test_the_lock_file_knows_better_than_a_folder_name(scan_repo, session_factory):
    """An example folder called "left-pad" does not make the real left-pad a part of the project."""
    await scan_repo({"package.json": json.dumps({"dependencies": {"left-pad": "^1.0.0"}}), "yarn.lock": YARN,
                     "examples/left-pad/package.json": json.dumps({"name": "left-pad", "version": "1.0.0"})},
                    **{"left-pad": npm_doc("left-pad")})
    with session_scope(session_factory) as s:
        dep = s.query(ProjectDependency).one()
        assert (dep.name, dep.skipped_reason, dep.resolved_version, dep.locked) == ("left-pad", None, "1.0.0", True)


async def test_a_catalog_can_give_a_package_another_name(scan_repo, session_factory):
    """Ghost: "typescript": "catalog:" is @typescript/typescript6, and "@typescript/native" is typescript 7."""
    lock = """lockfileVersion: '9.0'
catalogs:
  default:
    '@typescript/native':
      specifier: npm:typescript@7.0.2
      version: 7.0.2
    typescript:
      specifier: npm:@typescript/typescript6@6.0.2
      version: 6.0.2
    vite:
      specifier: 1.0.0
      version: 1.0.0
importers:
  packages/web:
    devDependencies:
      '@typescript/native':
        specifier: 'catalog:'
        version: typescript@7.0.2
      typescript:
        specifier: 'catalog:'
        version: '@typescript/typescript6@6.0.2'
      vite:
        specifier: 'catalog:'
        version: 1.0.0(typescript@7.0.2)
"""
    manifest = json.dumps({"devDependencies": {"typescript": "catalog:", "@typescript/native": "catalog:", "vite": "catalog:"}})
    status, _, warnings, _ = await scan_repo({"packages/web/package.json": manifest, "pnpm-lock.yaml": lock}, **{
        "typescript": npm_doc("typescript", {"7.0.2": {}}), "@typescript/typescript6": npm_doc("@typescript/typescript6", {"6.0.2": {}}),
        "vite": npm_doc("vite")})
    with session_scope(session_factory) as s:
        assert {d.name: d.resolved_version for d in s.query(ProjectDependency)} == {
            "typescript": "7.0.2", "@typescript/typescript6": "6.0.2", "vite": "1.0.0"}
    assert status == "completed" and not warnings
