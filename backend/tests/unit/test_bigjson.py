"""Big registry records are read piece by piece. The result must be the same as loading them whole."""
from __future__ import annotations

import json

import pytest

from app.services.extract import dependencies_of, npm_extract, pypi_extract
from app.services.providers.bigjson import slim_npm, slim_pypi

from ._helpers import NOW

NPM = {
    "_id": "vite", "name": "vite", "description": "Fast ⚡ builds — für alle 🚀", "keywords": ["build", "ünï"], "license": "MIT",
    "dist-tags": {"latest": "2.0.0", "beta": "3.0.0-beta.1"}, "readme": "# vite\n" + 'quotes " and \\ and } and , \u2028 🚀' * 50, "rev": 12345,
    "versions": {
        "1.0.0": {"version": "1.0.0", "dependencies": {"a": "^1"}, "dist": {"size": 1, "nested": [{"x": [1, 2.5e3, None, True]}]}, "scripts": {}},
        "2.0.0": {"version": "2.0.0", "dependencies": {"a": "^1", "ß": "2"}, "repository": {"url": "git+https://github.com/vitejs/vite.git"}, "big": "x" * 3000},
        "3.0.0-beta.1": {"version": "3.0.0-beta.1", "deprecated": "no 🚫"},
    },
    "time": {"created": "2020-01-01T00:00:00.000Z", "1.0.0": "2020-01-02T00:00:00.000Z", "2.0.0": "2021-01-02T00:00:00.000Z"},
    "users": {}, "maintainers": [], "last": 7,
}
PYPI = {
    "info": {"name": "ddtrace", "version": "2.0", "summary": "Träcing 🐶", "project_urls": {"Source": "https://github.com/DataDog/dd-trace-py"}, "classifiers": []},
    "last_serial": 987654321,
    "releases": {"1.0": [{"upload_time_iso_8601": "2023-01-01T00:00:00Z", "yanked": False, "digests": {"md5": "0" * 32}, "size": 5}], "1.1": [],
                 "2.0": [{"upload_time_iso_8601": "2024-01-01T00:00:00Z", "yanked": True, "yanked_reason": "🐛"}, {"upload_time": "2024-01-02T00:00:00", "yanked": False}]},
    "urls": [{"filename": "x"}], "vulnerabilities": [],
}


def cut(raw: bytes, size: int):
    """Small pieces split keys, numbers and characters."""
    return (raw[i:i + size] for i in range(0, len(raw), size))


@pytest.mark.parametrize("piece", [1, 2, 3, 7, 64, 1000, 1 << 20])
@pytest.mark.parametrize("dump", [
    lambda d: json.dumps(d, ensure_ascii=False, separators=(",", ":")),
    lambda d: json.dumps(d, indent=2),
])
def test_same_result_as_loading_the_whole_record(piece, dump):
    raw = dump(NPM).encode()
    slim = slim_npm(cut(raw, piece))
    assert npm_extract(slim, NOW) == npm_extract(json.loads(raw), NOW)
    assert all(dependencies_of(slim, v) == dependencies_of(NPM, v) for v in NPM["versions"])
    assert "readme" not in slim and "dist" not in slim["versions"]["1.0.0"] and "big" not in slim["versions"]["2.0.0"]
    raw = dump(PYPI).encode()
    slim = slim_pypi(cut(raw, piece))
    assert pypi_extract(slim, NOW) == pypi_extract(json.loads(raw), NOW)
    assert set(slim) == {"info", "releases"} and "digests" not in slim["releases"]["1.0"][0]


@pytest.mark.parametrize("doc", [{}, {"versions": {}}, {"versions": None}, {"versions": [1]}, {"versions": {"1.0.0": "odd"}}, {"time": {"unpublished": {}}}])
def test_odd_records_keep_their_shape(doc):
    assert slim_npm([json.dumps(doc).encode()]) == doc


@pytest.mark.parametrize("raw", [
    b"", b"   ", b"[]", b'"text"', b"{", b'{"versions": {"1.0.0": {"a": 1}', b'{"name": "x"', b'{"name" "x"}', b"{'a': 1}", b'{"a": 1,}', b'{"versions": {"1": {},}}', b"{1: 2}",
])
def test_broken_json_is_an_error(raw):
    with pytest.raises(ValueError):
        slim_npm([raw])
