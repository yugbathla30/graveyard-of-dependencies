from __future__ import annotations

import pytest

from app.services.normalize import normalize_name


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Flask", "flask"),
        ("flask", "flask"),
        ("Django_Rest.Framework", "django-rest-framework"),
        ("zope.interface", "zope-interface"),
        ("foo__bar", "foo-bar"),
        ("foo-_.-bar", "foo-bar"),
        ("  Requests  ", "requests"),
        ("PyYAML", "pyyaml"),
        ("A", "a"),
        ("ruamel.yaml.clib", "ruamel-yaml-clib"),
        ("Pillow", "pillow"),
        ("ÄÖ", "äö"),
    ],
)
def test_pypi_pep503(name, expected):
    assert normalize_name("pypi", name) == expected


@pytest.mark.parametrize(
    "name,expected",
    [
        ("JSONStream", "JSONStream"),
        ("  lodash  ", "lodash"),
        ("@types/node", "@types/node"),
        ("@Scope/Pkg", "@Scope/Pkg"),
        ("left-pad", "left-pad"),
        ("foo_bar.baz", "foo_bar.baz"),
        ("\tx\n", "x"),
    ],
)
def test_npm_strip_only(name, expected):
    assert normalize_name("npm", name) == expected


@pytest.mark.parametrize("eco", ["npm", "pypi"])
@pytest.mark.parametrize("name", ["", " ", "\t\n", "   "])
def test_empty_name_rejected(eco, name):
    with pytest.raises(ValueError):
        normalize_name(eco, name)


@pytest.mark.parametrize("eco", ["", "NPM", "cargo", "PyPI", "maven", None])
def test_unknown_ecosystem_rejected(eco):
    with pytest.raises(ValueError):
        normalize_name(eco, "x")


def test_pypi_idempotent():
    n = normalize_name("pypi", "Foo.Bar_Baz")
    assert normalize_name("pypi", n) == n


def test_non_string_name_rejected():
    with pytest.raises(ValueError):
        normalize_name("npm", None)  # type: ignore[arg-type]
