from __future__ import annotations

import pytest

from app.domain import ManifestError
from app.services.parsers import is_supported_manifest, parse_manifest

MB2 = 2 * 1024 * 1024


@pytest.mark.parametrize(
    "path,supported",
    [
        ("package.json", True),
        ("packages/web/package.json", True),
        ("pyproject.toml", True),
        ("svc/pyproject.toml", True),
        ("requirements.txt", True),
        ("requirements-dev.txt", True),
        ("requirements_test.txt", True),
        ("sub/requirements-prod.txt", True),
        ("requirements/base.txt", True),
        ("app/requirements/dev.txt", True),
        ("requirements\\win.txt", True),
        ("package-lock.json", False),
        ("yarn.lock", False),
        ("pnpm-lock.yaml", False),
        ("poetry.lock", False),
        ("Pipfile", False),
        ("setup.py", False),
        ("notes.txt", False),
        ("docs/readme.txt", False),
        ("requirements", False),
        ("requirements.txt.bak", False),
        ("tsconfig.json", False),
        ("", False),
    ],
)
def test_is_supported_manifest(path, supported):
    assert is_supported_manifest(path) is supported


def test_dispatch_package_json():
    res = parse_manifest("a/package.json", '{"dependencies": {"x": "1"}}')
    assert res.dependencies[0].source_file == "a/package.json"
    assert res.dependencies[0].ecosystem == "npm"


def test_dispatch_pyproject():
    res = parse_manifest("pyproject.toml", '[project]\ndependencies=["x"]\n')
    assert res.dependencies[0].ecosystem == "pypi"


def test_dispatch_requirements_variants():
    for p in ("requirements.txt", "requirements-dev.txt", "requirements/prod.txt"):
        res = parse_manifest(p, "x==1\n")
        assert res.dependencies[0].source_file == p


@pytest.mark.parametrize("path", ["package-lock.json", "yarn.lock", "Pipfile.lock", "foo.txt", "x"])
def test_unsupported_manifest(path):
    with pytest.raises(ManifestError, match="unsupported manifest"):
        parse_manifest(path, "{}")


def test_size_limit_bytes_not_chars():
    ok = "{" + " " * (MB2 - 2) + "}"
    assert len(ok.encode()) == MB2
    parse_manifest("package.json", ok)
    with pytest.raises(ManifestError):
        parse_manifest("package.json", ok + " ")
    # multibyte: character count under limit but byte length over
    big = "é" * (MB2 // 2 + 1)
    with pytest.raises(ManifestError):
        parse_manifest("requirements.txt", "# " + big)


def test_invalid_content_propagates_manifest_error():
    with pytest.raises(ManifestError):
        parse_manifest("package.json", "not json")
