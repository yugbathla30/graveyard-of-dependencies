from __future__ import annotations

import pytest

from app.domain import ManifestError
from app.services.parsers import parse_pyproject


def by_norm(res):
    return {d.normalized: d for d in res.dependencies}


def test_pep621_dependencies_and_optional():
    res = parse_pyproject(
        """
[project]
name = "x"
dependencies = ["requests>=2.0", "Flask[async]==2.3.1; python_version >= '3.8'", "click"]

[project.optional-dependencies]
test = ["pytest>=7"]
docs = ["sphinx", "furo"]
"""
    )
    d = by_norm(res)
    assert d["requests"].dep_type == "prod" and d["requests"].constraint == ">=2.0"
    assert d["flask"].marker == 'python_version >= "3.8"' and d["flask"].name == "Flask"
    assert d["click"].constraint == ""
    assert d["pytest"].dep_type == d["sphinx"].dep_type == d["furo"].dep_type == "optional"
    assert all(x.source_file == "pyproject.toml" and x.ecosystem == "pypi" for x in res.dependencies)
    assert res.warnings == []
    assert [x.name for x in res.dependencies][:3] == ["requests", "Flask", "click"]


def test_pep735_dependency_groups():
    res = parse_pyproject(
        """
[dependency-groups]
dev = ["pytest", {include-group = "lint"}]
lint = ["ruff>=0.1"]
"""
    )
    d = by_norm(res)
    assert set(d) == {"pytest", "ruff"}
    assert all(x.dep_type == "dev" for x in res.dependencies)
    assert res.warnings == []


def test_poetry_forms():
    res = parse_pyproject(
        """
[tool.poetry.dependencies]
python = "^3.10"
requests = "^2.28"
star = "*"
opt = {version = "^1.2", optional = true}
fromgit = {git = "https://github.com/u/r.git", branch = "main"}
frompath = {path = "../local"}
fromurl = {url = "https://example.com/a.whl"}
multi = [{version = "^1.0", python = "<3.9"}, {version = "^2.0", python = ">=3.9"}]
withmarker = {version = "^3", markers = "sys_platform == 'win32'"}

[tool.poetry.dev-dependencies]
pytest = "^7.0"

[tool.poetry.group.docs.dependencies]
Sphinx = "^5"

[tool.poetry.group.test.dependencies]
coverage = {version = "^7", extras = ["toml"]}
"""
    )
    d = by_norm(res)
    assert "python" not in d
    assert (d["requests"].dep_type, d["requests"].constraint) == ("prod", "^2.28")
    assert d["star"].constraint == "*"
    assert (d["opt"].dep_type, d["opt"].constraint) == ("optional", "^1.2")
    assert d["fromgit"].skipped_reason == "git" and d["fromgit"].constraint == ""
    assert d["frompath"].skipped_reason == "path"
    assert d["fromurl"].skipped_reason == "url"
    assert d["multi"].constraint == "^1.0" and d["multi"].dep_type == "prod"
    assert d["withmarker"].marker == "sys_platform == 'win32'"
    assert (d["pytest"].dep_type, d["pytest"].constraint) == ("dev", "^7.0")
    assert (d["sphinx"].dep_type, d["sphinx"].name) == ("dev", "Sphinx")
    assert d["coverage"].dep_type == "dev" and d["coverage"].constraint == "^7"


def test_poetry_python_key_case_sensitive_only_exact():
    res = parse_pyproject('[tool.poetry.dependencies]\npython = "^3.9"\nPython-dateutil = "^2"\n')
    assert [d.name for d in res.dependencies] == ["Python-dateutil"]


@pytest.mark.parametrize("val", [1, True, []])
def test_poetry_invalid_values(val):
    import json

    content = "[tool.poetry.dependencies]\nx = %s\n" % json.dumps(val)
    res = parse_pyproject(content)
    d = res.dependencies[0]
    assert d.name == "x" and d.skipped_reason == "invalid"


def test_poetry_list_with_git_first_table():
    res = parse_pyproject('[tool.poetry.dependencies]\nx = [{git = "https://g/x.git"}, {version = "1"}]\n')
    assert res.dependencies[0].skipped_reason == "git"


def test_dedupe_priority_prod_optional_dev():
    res = parse_pyproject(
        """
[project]
dependencies = ["a==1"]
[project.optional-dependencies]
extra = ["a==2", "b==2", "c==2"]
[dependency-groups]
dev = ["A==3", "b==3", "c==3", "d==3"]
[tool.poetry.dependencies]
c = "^9"
"""
    )
    d = by_norm(res)
    assert len(res.dependencies) == 4
    assert (d["a"].dep_type, d["a"].constraint) == ("prod", "==1")
    assert (d["b"].dep_type, d["b"].constraint) == ("optional", "==2")
    assert d["c"].dep_type == "prod" and d["c"].constraint == "^9"
    assert d["d"].dep_type == "dev"


def test_dedupe_pep503_normalization():
    res = parse_pyproject('[project]\ndependencies = ["Foo_Bar==1", "foo.bar==2"]\n')
    assert len(res.dependencies) == 1 and res.dependencies[0].constraint == "==1"


@pytest.mark.parametrize("content", ["[project\nname=", "= =", "a = ", "[[x]", "name = 'unterminated"])
def test_invalid_toml(content):
    with pytest.raises(ManifestError):
        parse_pyproject(content)


def test_bom_and_crlf():
    res = parse_pyproject('﻿[project]\r\nname = "x"\r\ndependencies = ["a>=1"]\r\n')
    assert res.dependencies[0].name == "a"


@pytest.mark.parametrize("content", ["", "# nothing\n", "[tool.black]\nline-length = 88\n", "[project]\nname='x'\n"])
def test_no_dependencies_is_empty_not_error(content):
    res = parse_pyproject(content)
    assert res.dependencies == []


def test_bad_pep508_entry_warns():
    res = parse_pyproject('[project]\ndependencies = ["good", "!!bad!!", 3]\n')
    assert [d.name for d in res.dependencies] == ["good"]
    assert len(res.warnings) >= 2


def test_url_dependency_in_pep508():
    res = parse_pyproject('[project]\ndependencies = ["pkg @ https://example.com/pkg.tar.gz"]\n')
    assert res.dependencies[0].skipped_reason == "url"


@pytest.mark.parametrize("bad", ['"str"', "3", "{a = 1}"])
def test_non_list_dependencies_warns(bad):
    res = parse_pyproject(f"[project]\ndependencies = {bad}\n")
    assert res.dependencies == [] and res.warnings


def test_custom_source_file():
    res = parse_pyproject('[project]\ndependencies=["a"]\n', source_file="svc/pyproject.toml")
    assert res.dependencies[0].source_file == "svc/pyproject.toml"


def test_unicode_in_toml():
    res = parse_pyproject('[project]\nname = "ünï"\ndescription = "é"\ndependencies = ["a"]\n')
    assert len(res.dependencies) == 1


def test_uv_sources_are_not_the_package_of_that_name_on_pypi():
    res = parse_pyproject("""
[project]
dependencies = ["apache-airflow-shared-logging", "zulint", "torch>=2", "Local_Lib==1.0", "flask>=3"]
[dependency-groups]
dev = ["mkdocs-theme"]
[tool.uv.sources]
apache-airflow-shared-logging = { workspace = true }
zulint = { git = "https://github.com/zulip/zulint", rev = "abc" }
torch = [{ index = "pytorch-cpu", marker = "sys_platform == 'linux'" }]
local-lib = { path = "../lib", editable = true }
mkdocs_theme = { url = "https://example.org/t.whl" }
unused = { workspace = true }
broken = 3
""")
    d = by_norm(res)
    assert {n: x.skipped_reason for n, x in d.items()} == {
        "apache-airflow-shared-logging": "workspace", "zulint": "git", "torch": None, "local-lib": "path", "flask": None, "mkdocs-theme": "url"}
    assert d["torch"].constraint == ">=2" and d["local-lib"].constraint == "" and not res.warnings


def test_development_dependencies_from_before_pep_735():
    res = parse_pyproject("""
[project]
dependencies = ["httpx"]
[tool.uv]
dev-dependencies = ["pytest>=8", "httpx"]
[tool.pdm.dev-dependencies]
lint = ["ruff", "-e file:///${PROJECT_ROOT}/tools"]
""")
    assert {n: (x.dep_type, x.constraint) for n, x in by_norm(res).items()} == {"httpx": ("prod", ""), "pytest": ("dev", ">=8"), "ruff": ("dev", "")}
    assert not res.warnings


@pytest.mark.parametrize("tool", ["[tool]\nuv = 1\npdm = []", "[tool.uv]\nsources = 4\ndev-dependencies = 'x'", "[tool.pdm]\ndev-dependencies = 1", "[tool.uv.sources]\n' ' = 1"])
def test_odd_tool_tables_are_ignored(tool):
    res = parse_pyproject("[project]\ndependencies = ['flask']\n" + tool)
    assert list(by_norm(res)) == ["flask"] and not res.warnings
