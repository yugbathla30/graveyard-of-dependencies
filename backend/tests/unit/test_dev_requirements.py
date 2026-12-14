import pytest

from app.services.parsers import is_dev_requirements_path, parse_manifest


@pytest.mark.parametrize("path", [
    "requirements-dev.txt", "requirements_test.txt", "requirements.dev.txt", "docs/requirements.txt",
    "requirements/test.txt", "requirements/dev.txt", "requirements/docs.txt", "ci/requirements.txt",
    "requirements-lint.txt", "tests/requirements.txt", "requirements-typing.txt", "Docs\\requirements.txt",
    "REQUIREMENTS-DEV.txt",
])
def test_dev_paths(path):
    assert is_dev_requirements_path(path)


@pytest.mark.parametrize("path", [
    "requirements.txt", "requirements-prod.txt", "requirements/base.txt", "requirements-devices.txt",
    "latest/requirements.txt", "app/requirements.txt", "requirements-contest.txt", "", "/",
])
def test_non_dev_paths(path):
    assert not is_dev_requirements_path(path)


def test_parse_manifest_marks_dev_requirements():
    r = parse_manifest("requirements-dev.txt", "pytest>=7\nflask\n")
    assert [d.dep_type for d in r.dependencies] == ["dev", "dev"]
    r = parse_manifest("requirements.txt", "flask\n")
    assert r.dependencies[0].dep_type == "prod"


def test_skipped_entries_keep_reason_when_marked_dev():
    r = parse_manifest("requirements/test.txt", "pkg @ https://example.com/x.whl\n")
    assert r.dependencies[0].skipped_reason == "url"
    assert r.dependencies[0].dep_type == "dev"
