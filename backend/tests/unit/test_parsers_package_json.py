from __future__ import annotations

import json

import pytest

from app.domain import ManifestError
from app.services.parsers import parse_package_json


def pj(**sections):
    return json.dumps(sections)


def by_name(res):
    return {d.name: d for d in res.dependencies}


def test_basic_sections_and_dep_types():
    res = parse_package_json(
        pj(
            dependencies={"a": "^1.0.0"},
            devDependencies={"d": "~2.0.0"},
            peerDependencies={"p": ">=3"},
            optionalDependencies={"o": "4.x"},
        )
    )
    deps = by_name(res)
    assert {k: v.dep_type for k, v in deps.items()} == {"a": "prod", "o": "optional", "p": "peer", "d": "dev"}
    assert deps["a"].constraint == "^1.0.0"
    assert all(d.ecosystem == "npm" for d in res.dependencies)
    assert all(d.source_file == "package.json" for d in res.dependencies)
    assert all(d.skipped_reason is None for d in res.dependencies)
    assert res.warnings == []


def test_output_order_sections_then_file_order():
    content = (
        '{"devDependencies": {"d2": "1", "d1": "1"}, "dependencies": {"z": "1", "a": "1"},'
        ' "peerDependencies": {"p": "1"}, "optionalDependencies": {"o": "1"}}'
    )
    names = [d.name for d in parse_package_json(content).dependencies]
    assert names == ["z", "a", "o", "p", "d2", "d1"]


def test_custom_source_file():
    res = parse_package_json(pj(dependencies={"a": "1"}), source_file="packages/web/package.json")
    assert res.dependencies[0].source_file == "packages/web/package.json"


@pytest.mark.parametrize(
    "sections,winner",
    [
        ({"dependencies": {"x": "1"}, "devDependencies": {"x": "2"}}, ("prod", "1")),
        ({"devDependencies": {"x": "2"}, "dependencies": {"x": "1"}}, ("prod", "1")),
        ({"optionalDependencies": {"x": "3"}, "peerDependencies": {"x": "4"}}, ("optional", "3")),
        ({"peerDependencies": {"x": "4"}, "devDependencies": {"x": "5"}}, ("peer", "4")),
        ({"devDependencies": {"x": "5"}, "optionalDependencies": {"x": "3"}}, ("optional", "3")),
    ],
)
def test_duplicate_priority(sections, winner):
    res = parse_package_json(pj(**sections))
    assert len(res.dependencies) == 1
    assert (res.dependencies[0].dep_type, res.dependencies[0].constraint) == winner


@pytest.mark.parametrize("content", ["", "   ", "{", "not json", "[]", '"str"', "null", "42", "[1,2]", "{'a':1}"])
def test_invalid_whole_file(content):
    with pytest.raises(ManifestError):
        parse_package_json(content)


def test_empty_object_is_fine():
    res = parse_package_json("{}")
    assert res.dependencies == [] and res.warnings == []


def test_bom_and_crlf():
    content = "﻿{\r\n  \"dependencies\": {\r\n    \"a\": \"^1.0.0\"\r\n  }\r\n}\r\n"
    res = parse_package_json(content)
    assert res.dependencies[0].name == "a"


@pytest.mark.parametrize("bad", [["a"], "x", 3, None, True])
def test_non_object_section_warns_and_skips(bad):
    res = parse_package_json(json.dumps({"dependencies": bad, "devDependencies": {"d": "1"}}))
    assert [d.name for d in res.dependencies] == ["d"]
    assert len(res.warnings) == 1 and "dependencies" in res.warnings[0]


@pytest.mark.parametrize("val", [1, True, None, ["^1"], {"v": "1"}, 1.5])
def test_non_string_value_invalid(val):
    res = parse_package_json(json.dumps({"dependencies": {"a": val}}))
    d = res.dependencies[0]
    assert d.skipped_reason == "invalid"
    assert d.name == "a"


@pytest.mark.parametrize(
    "spec,name,constraint",
    [
        ("npm:real-name@^1.0.0", "real-name", "^1.0.0"),
        ("npm:@scope/x@1", "@scope/x", "1"),
        ("npm:@scope/x@^2.1.0", "@scope/x", "^2.1.0"),
        ("npm:plain@latest", "plain", "latest"),
        ("npm:plain", "plain", ""),
        ("npm:@scope/x", "@scope/x", ""),
        # yarn also writes plain ranges with "npm:"
        ("npm:^1.0.0", "alias", "^1.0.0"),
        ("npm:>=1 <2", "alias", ">=1 <2"),
        ("npm:*", "alias", "*"),
        ("npm:latest", "alias", "latest"),
        ("npm:7zip-min", "7zip-min", ""),
        # yarn patches: the published package plus a local change
        ("patch:alias@npm%3A1.8.2#~/.yarn/patches/alias-npm-1.8.2-4b720da886.patch", "alias", "1.8.2"),
        ("patch:@agulbra/uts58@npm%3A^0.2.6#~/.yarn/patches/@agulbra-uts58.patch", "@agulbra/uts58", "^0.2.6"),
        ("patch:x@1.0.0#./fix.patch", "x", "1.0.0"),
        ("patch:x@npm%3Areal@1.0.0#./fix.patch", "real", "1.0.0"),
        ("patch:x@patch%3Ax@npm%253A1.0.0%23~/a.patch#~/b.patch", "x", "1.0.0"),
        ("patch:x#./fix.patch", "x", ""),
    ],
)
def test_npm_alias(spec, name, constraint):
    res = parse_package_json(pj(dependencies={"alias": spec}))
    d = res.dependencies[0]
    assert (d.name, d.constraint, d.skipped_reason) == (name, constraint, None)
    assert d.normalized == name


@pytest.mark.parametrize(
    "spec,reason",
    [
        ("git+https://github.com/u/r.git", "git"),
        ("git+ssh://git@github.com/u/r.git#v1", "git"),
        ("git://github.com/u/r.git", "git"),
        ("github:user/repo", "git"),
        ("github:user/repo#semver:^1", "git"),
        ("gitlab:user/repo", "git"),
        ("bitbucket:user/repo", "git"),
        ("user/repo", "git"),
        ("user/repo#branch", "git"),
        ("http://example.com/a.tgz", "url"),
        ("https://example.com/a.tgz", "url"),
        ("https://github.com/u/r/tarball/main", "url"),
        ("file:../local", "path"),
        ("link:../local", "path"),
        ("./local", "path"),
        ("../local", "path"),
        ("/abs/path", "path"),
        ("~/home/path", "path"),
        ("workspace:*", "workspace"),
        ("workspace:^1.0.0", "workspace"),
        ("portal:../local", "path"),
        ("exec:./make.js", "path"),
        ("jsr:^1.0.0", "url"),
        ("patch:x@https://example.com/a.tgz#./fix.patch", "url"),
        ("patch:x@github:user/repo#./fix.patch", "git"),
    ],
)
def test_skipped_specs(spec, reason):
    res = parse_package_json(pj(dependencies={"x": spec}))
    d = res.dependencies[0]
    assert d.skipped_reason == reason, spec
    assert d.name == "x"


@pytest.mark.parametrize("spec", ["", "*", "latest", "next", "beta", "canary", "^1.0.0", "1.2.3", ">=1 <2", "1.x || 2.x", "1.0.0 - 2.0.0", "~1.2"])
def test_constraints_kept_verbatim(spec):
    res = parse_package_json(pj(dependencies={"x": spec}))
    d = res.dependencies[0]
    assert d.constraint == spec and d.skipped_reason is None


def test_the_plain_name_counts_more_than_another_name_for_the_same_package():
    deps = parse_package_json(pj(dependencies={"a-redux": "npm:redux@4.2.1", "react": "^19", "redux": "^5", "redux-v3": "npm:redux@3"})).dependencies
    assert [(d.name, d.constraint) for d in deps] == [("redux", "^5"), ("react", "^19")]
    deps = parse_package_json(pj(dependencies={"old": "npm:redux@4"}, devDependencies={"redux": "^5"})).dependencies
    assert [(d.name, d.constraint, d.dep_type) for d in deps] == [("redux", "4", "prod")]  # sections still come first


def test_project_name_and_version():
    def about(**kw):
        res = parse_package_json(json.dumps(kw))
        return res.project, res.project_version
    assert about(name=" @scope/x ", version="1.0.0") == ("@scope/x", "1.0.0")
    assert about(name="", version=" ") == about(name=3, version=[1]) == about() == (None, None)


def test_endless_patches_end():
    spec = "patch:a@" * 200_000 + "1"
    assert parse_package_json(pj(dependencies={"x": spec})).dependencies[0].name == "a"


def test_range_with_slash_like_content_not_git():
    # contains a space, so not a bare user/repo
    res = parse_package_json(pj(dependencies={"x": "1.0.0 || 2.0.0"}))
    assert res.dependencies[0].skipped_reason is None


def test_scoped_names_and_case_preserved():
    res = parse_package_json(pj(dependencies={"@types/node": "^20", "JSONStream": "1"}))
    deps = by_name(res)
    assert deps["@types/node"].normalized == "@types/node"
    assert deps["JSONStream"].normalized == "JSONStream"


def test_unicode_names_and_values():
    res = parse_package_json(pj(dependencies={"päckage-ü": "^1.0.0"}))
    assert res.dependencies[0].name == "päckage-ü"


def test_empty_name_warns():
    res = parse_package_json(pj(dependencies={"": "1", "ok": "1"}))
    assert [d.name for d in res.dependencies] == ["ok"]
    assert res.warnings


def test_constraint_whitespace_stripped():
    res = parse_package_json(pj(dependencies={"x": "  ^1.0.0 "}))
    assert res.dependencies[0].constraint == "^1.0.0"


def test_many_entries():
    deps = {f"pkg-{i}": "^1.0.0" for i in range(5000)}
    res = parse_package_json(pj(dependencies=deps))
    assert len(res.dependencies) == 5000


def test_duplicate_json_keys_last_wins_single_entry():
    res = parse_package_json('{"dependencies": {"a": "1", "a": "2"}}')
    assert len(res.dependencies) == 1


def test_non_dependency_keys_ignored():
    res = parse_package_json(pj(name="x", version="1.0.0", scripts={"a": "b"}, bundledDependencies=["a"], dependencies={"z": "1"}))
    assert [d.name for d in res.dependencies] == ["z"]
