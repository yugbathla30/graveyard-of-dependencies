from __future__ import annotations

import json
from pathlib import Path

import pytest

import app.services.alternatives as alt_pkg
from app.domain import CandidateInfo
from app.services.alternatives.ranker import curated_for, rank_candidates, similarity, tokenize

CURATED_PATH = Path(alt_pkg.__file__).parent / "curated.json"


def C(name, desc="", kw=(), dvi=None, eco="npm", deprecated=False, curated=False, note=None, confidence=None, curated_note=None):
    return CandidateInfo(name=name, ecosystem=eco, description=desc, keywords=list(kw), dvi=dvi, deprecated=deprecated,
                         curated=curated, curated_note=note or curated_note, confidence=confidence)


# ------------------------------------------------------------------- tokenize
@pytest.mark.parametrize(
    "text,expected",
    [
        ("", []),
        ("   ", []),
        ("A fast HTTP client for Node.js", ["http", "client"]),
        ("HTTP-Client_Library", ["http", "client"]),
        ("the and for with to of in on", []),
        ("x y z", []),
        ("es6 modules", ["es6", "modules"]),
        ("日本語 テキスト", []),
        ("café résumé", ["caf", "sum"]),
        ("Lightweight small simple python module package", []),
        ("http http http", ["http", "http", "http"]),
        ("JSON/YAML parser", ["json", "yaml", "parser"]),
        ("v2.0 release", ["v2", "release"]),
    ],
)
def test_tokenize(text, expected):
    assert tokenize(text) == expected


# ----------------------------------------------------------------- similarity
def test_similarity_identical_is_one():
    a = C("a", "http client", ["request"])
    assert similarity(a, C("b", "http client", ["request"])) == pytest.approx(1.0)


def test_similarity_disjoint_zero():
    assert similarity(C("a", "http client"), C("b", "image resize")) == 0.0


@pytest.mark.parametrize("a,b", [(C("a"), C("b", "http client")), (C("a", "http"), C("b")), (C("a"), C("b")), (C("a", "the of and"), C("b", "http"))])
def test_similarity_empty_zero(a, b):
    assert similarity(a, b) == 0.0


def test_similarity_partial_value():
    a = C("a", "http client request")
    b = C("b", "http server request")
    assert similarity(a, b) == pytest.approx(2 / 3)


def test_similarity_symmetric_and_names_ignored():
    a, b = C("alpha", "http client", ["fetch"]), C("beta", "http fetch wrapper")
    assert similarity(a, b) == pytest.approx(similarity(b, a))
    assert similarity(C("http-client", "image"), C("http-client", "audio")) == 0.0


def test_similarity_keywords_included_and_tf_weighted():
    a = C("a", "alpha alpha beta")
    b = C("b", "", ["alpha"])
    # a=(alpha:2,beta:1) b=(alpha:1) cos = 2/(sqrt5*1)
    assert similarity(a, b) == pytest.approx(2 / 5**0.5)


def test_similarity_bounded():
    s = similarity(C("a", "foo bar baz"), C("b", "bar baz qux foo"))
    assert 0.0 <= s <= 1.0


# ------------------------------------------------------------ curated.json
@pytest.fixture(scope="module")
def curated():
    return json.loads(CURATED_PATH.read_text(encoding="utf-8"))


NPM_EXPECTED = {
    "request": ["axios", "got", "undici"],
    "moment": ["dayjs", "date-fns", "luxon"],
    "node-sass": ["sass"],
    "tslint": ["eslint"],
    "left-pad": [],
    "querystring": [],
    "istanbul": ["nyc", "c8"],
    "mkdirp": [],
    "rimraf": [],
    "request-promise": ["axios", "got"],
    "gulp-util": [],
    "nomnom": ["commander", "yargs"],
    "colors": ["chalk", "picocolors"],
    "node-uuid": ["uuid"],
    "babel-eslint": ["@babel/eslint-parser"],
    "enzyme": ["@testing-library/react"],
}
PYPI_EXPECTED = {
    "nose": ["pytest"],
    "pycrypto": ["pycryptodome", "cryptography"],
    "mock": [],
    "sklearn": ["scikit-learn"],
    "distribute": ["setuptools"],
    "pep8": ["pycodestyle"],
    "fuzzywuzzy": ["rapidfuzz", "thefuzz"],
    "oauth2client": ["google-auth"],
    "futures": [],
    "six": [],
    "typing": [],
}


def test_curated_structure(curated):
    assert set(curated) == {"npm", "pypi"}
    for eco, table in curated.items():
        for pkg, entries in table.items():
            assert pkg == pkg.strip() and pkg
            assert isinstance(entries, list) and entries
            for e in entries:
                assert set(e) == {"name", "note"}
                assert e["name"] is None or (isinstance(e["name"], str) and e["name"])
                assert isinstance(e["note"], str) and len(e["note"]) > 10


def test_curated_pypi_keys_are_normalised(curated):
    for pkg in curated["pypi"]:
        assert pkg == pkg.lower() and "_" not in pkg and "." not in pkg


@pytest.mark.parametrize("pkg,names", list(NPM_EXPECTED.items()))
def test_curated_npm_contents(curated, pkg, names):
    entries = curated["npm"][pkg]
    assert [e["name"] for e in entries if e["name"]] == names
    if not names:
        assert len(entries) == 1 and entries[0]["name"] is None


@pytest.mark.parametrize("pkg,names", list(PYPI_EXPECTED.items()))
def test_curated_pypi_contents(curated, pkg, names):
    entries = curated["pypi"][pkg]
    assert [e["name"] for e in entries if e["name"]] == names
    if not names:
        assert len(entries) == 1 and entries[0]["name"] is None


def test_curated_exact_key_sets(curated):
    assert set(curated["npm"]) == set(NPM_EXPECTED)
    assert set(curated["pypi"]) == set(PYPI_EXPECTED)


def test_curated_notes_specific_builtin_text(curated):
    assert "padStart" in curated["npm"]["left-pad"][0]["note"]
    assert "URLSearchParams" in curated["npm"]["querystring"][0]["note"]
    assert "recursive" in curated["npm"]["mkdirp"][0]["note"]
    assert "recursive" in curated["npm"]["rimraf"][0]["note"]
    assert "unittest.mock" in curated["pypi"]["mock"][0]["note"]
    assert "concurrent.futures" in curated["pypi"]["futures"][0]["note"]


def test_curated_notes_never_claim_drop_in(curated):
    for table in curated.values():
        for entries in table.values():
            for e in entries:
                assert "drop-in" not in e["note"].lower() and "compatible" not in e["note"].lower()


def test_curated_for():
    r = curated_for("npm", "request")
    assert [e["name"] for e in r] == ["axios", "got", "undici"]
    assert all(set(e) == {"name", "note"} for e in r)
    assert curated_for("pypi", "nose")[0]["name"] == "pytest"
    assert curated_for("npm", "nonexistent-pkg") == []
    assert curated_for("cargo", "request") == []
    assert curated_for("pypi", "request") == []
    assert curated_for("npm", "Request") == []  # npm names are case sensitive; lookup is by normalised key


def test_curated_for_returns_copies():
    r = curated_for("npm", "request")
    r.clear()
    r2 = curated_for("npm", "request")
    assert r2
    r2[0]["name"] = "mutated"
    assert curated_for("npm", "request")[0]["name"] == "axios"


# --------------------------------------------------------------- rank_candidates
TARGET = C("request", "Simple HTTP request client", ["http", "client", "request"], dvi=23, deprecated=True)


def test_ranker_includes_and_orders_with_evidence():
    cands = [
        C("axios", "Promise based HTTP client for the browser and node", ["http", "client", "ajax"], dvi=86, curated=True, note="actively maintained"),
        C("got", "Human-friendly HTTP request library", ["http", "request", "client"], dvi=80, curated=False),
    ]
    out = rank_candidates(TARGET, cands)
    assert [r.name for r in out] == ["axios", "got"] or [r.name for r in out] == ["got", "axios"]
    ax = next(r for r in out if r.name == "axios")
    assert ax.curated and ax.migration_note == "actively maintained" and ax.dvi == 86 and ax.ecosystem == "npm"
    assert "Curated replacement: actively maintained" in ax.evidence
    assert any(e.startswith("Description similarity ") for e in ax.evidence)
    assert "DVI 86 vs 23" in ax.evidence
    assert "Shared keywords: http, client" in ax.evidence
    exp = 0.5 * ax.similarity + 0.3 * 0.86 + 0.2
    assert ax.rank_score == pytest.approx(exp)
    gt = next(r for r in out if r.name == "got")
    assert gt.migration_note is None and not gt.curated
    assert not any(e.startswith("Curated") for e in gt.evidence)
    assert gt.rank_score == pytest.approx(0.5 * gt.similarity + 0.3 * 0.8)


def test_similarity_evidence_two_decimals():
    a = C("a", "http client request")
    b = C("b", "http server request", dvi=90)
    out = rank_candidates(a, [b])
    assert "Description similarity 0.67" in out[0].evidence


def test_curated_without_note_evidence():
    out = rank_candidates(C("old", "foo bar"), [C("new", "baz", curated=True, dvi=90)])
    assert any(e.startswith("Curated replacement") for e in out[0].evidence)


def test_shared_keywords_order_follows_target_and_case_insensitive():
    t = C("t", "aaa", ["http", "Client", "zzz"])
    c = C("c", "aaa", ["client", "HTTP", "other"], dvi=90)
    out = rank_candidates(t, [c])
    assert "Shared keywords: http, client" in out[0].evidence


def test_no_shared_keywords_evidence_when_none():
    out = rank_candidates(C("t", "aaa bbb"), [C("c", "aaa bbb", dvi=90)])
    assert not any(e.startswith("Shared keywords") for e in out[0].evidence)


def test_dvi_evidence_without_target_dvi():
    out = rank_candidates(C("t", "aaa bbb"), [C("c", "aaa bbb", dvi=90)])
    assert "DVI 90" in out[0].evidence
    out = rank_candidates(C("t", "aaa bbb", dvi=30), [C("c", "aaa bbb")])
    assert not any(e.startswith("DVI") for e in out[0].evidence)


def test_missing_dvi_scores_half():
    out = rank_candidates(C("t", "aaa bbb"), [C("c", "aaa bbb")])
    assert out[0].dvi is None
    assert out[0].rank_score == pytest.approx(0.5 * 1.0 + 0.3 * 0.5)


@pytest.mark.parametrize(
    "cand,kept",
    [
        (C("request", "Simple HTTP request client", dvi=90), False),  # same name
        (C("Request", "simple http request client", dvi=90), True),  # npm names are case sensitive
        (C("good", "Simple HTTP request client", dvi=90, eco="pypi"), False),  # different ecosystem
        (C("dep", "Simple HTTP request client", dvi=90, deprecated=True), False),
        (C("low", "Simple HTTP request client", dvi=59), False),
        (C("edge", "Simple HTTP request client", dvi=60), True),
        (C("equal", "Simple HTTP request client", dvi=23), False),
        (C("below", "Simple HTTP request client", dvi=20), False),
        (C("nodvi", "Simple HTTP request client", dvi=None), True),
        (C("unrelated", "Image resizing toolkit", dvi=95), False),
        (C("unrelated-curated", "Image resizing toolkit", dvi=95, curated=True), True),
        (C("nodesc", "", dvi=95), False),
        (C("nodesc-curated", "", dvi=95, curated=True), True),
    ],
)
def test_exclusion_rules(cand, kept):
    out = rank_candidates(TARGET, [cand])
    assert (len(out) == 1) is kept


def test_exclusion_pypi_normalised_name():
    t = C("Foo_Bar", "xxx yyy", eco="pypi", dvi=10)
    out = rank_candidates(t, [C("foo-bar", "xxx yyy", eco="pypi", dvi=90), C("foo.bar", "xxx yyy", eco="pypi", dvi=90), C("other", "xxx yyy", eco="pypi", dvi=90)])
    assert [r.name for r in out] == ["other"]


def test_similarity_threshold_boundary_035():
    t = C("t", "aa bb cc dd")
    # cosine = 2/(2*2) = 0.5, two shared terms -> kept
    ok = C("c1", "aa bb ee ff", dvi=90)
    # cosine = 2/(2*sqrt(8)) ~= 0.354 -> just above 0.35, two shared terms -> kept
    edge = C("c2", "aa bb e1 e2 e3 e4 e5 e6", dvi=90)
    # cosine = 2/(2*3) = 0.333 < 0.35 -> dropped
    below = C("c3", "aa bb e1 e2 e3 e4 e5 e6 e7", dvi=90)
    out = rank_candidates(t, [ok, edge, below])
    assert [r.name for r in out] == ["c1", "c2"]


def test_single_shared_term_is_not_enough_even_with_high_cosine():
    # Regression from a real scan: "statuses" suggested for "request" on the word "http" alone.
    t = C("request", "simplified http request client", dvi=10)
    statuses = C("statuses", "http status utility", dvi=100, confidence=80)
    assert rank_candidates(t, [statuses]) == []


def test_non_curated_needs_known_health():
    t = C("t", "http client requests promise", dvi=10)
    thin = C("thin", "http client requests promise", dvi=100, confidence=20)
    solid = C("solid", "http client requests promise", dvi=90, confidence=80)
    unknown = C("unknown", "http client requests promise", dvi=90)  # confidence None: not judged
    assert [r.name for r in rank_candidates(t, [thin, solid, unknown])] == ["solid", "unknown"]


def test_curated_bypasses_similarity_and_confidence_bars():
    t = C("request", "simplified http request client", dvi=10)
    cur = C("undici", "an http/1.1 client", dvi=100, confidence=20, curated=True, curated_note="n")
    assert [r.name for r in rank_candidates(t, [cur])] == ["undici"]


def test_target_dvi_none_skips_comparison_rule():
    out = rank_candidates(C("t", "aaa bbb", dvi=None), [C("c", "aaa bbb", dvi=61)])
    assert len(out) == 1


def test_sort_by_rank_then_name():
    t = C("t", "aaa bbb")
    cands = [C("zeta", "aaa bbb", dvi=80), C("alpha", "aaa bbb", dvi=80), C("mid", "aaa bbb", dvi=90)]
    assert [r.name for r in rank_candidates(t, cands)] == ["mid", "alpha", "zeta"]


def test_curated_boost_dominates_close_scores():
    t = C("t", "aaa bbb")
    cands = [C("plain", "aaa bbb", dvi=100), C("cur", "aaa bbb", dvi=70, curated=True)]
    # plain: .5+.3 = .8 ; cur: .5+.21+.2 = .91
    assert [r.name for r in rank_candidates(t, cands)] == ["cur", "plain"]


def test_dedupe_by_name_keeps_best():
    t = C("t", "aaa bbb")
    out = rank_candidates(t, [C("dup", "aaa bbb", dvi=70), C("dup", "aaa bbb", dvi=95), C("other", "aaa bbb", dvi=60)])
    assert [r.name for r in out] == ["dup", "other"]
    assert out[0].dvi == 95


def test_limit():
    t = C("t", "aaa bbb")
    cands = [C(f"c{i:02d}", "aaa bbb", dvi=70 + i) for i in range(10)]
    assert len(rank_candidates(t, cands)) == 5
    assert len(rank_candidates(t, cands, limit=3)) == 3
    assert len(rank_candidates(t, cands, limit=50)) == 10
    assert rank_candidates(t, cands, limit=0) == []
    assert rank_candidates(t, cands, limit=1)[0].name == "c09"


def test_empty_inputs():
    assert rank_candidates(TARGET, []) == []
    assert rank_candidates(C("t"), [C("c", dvi=90)]) == []


def test_never_claims_api_compatibility():
    out = rank_candidates(TARGET, [C("axios", "Promise based HTTP client", ["http", "client"], dvi=86, curated=True, note="Different API; migration needed")])
    text = " ".join(out[0].evidence + [out[0].migration_note or ""]).lower()
    assert "compatible" not in text and "drop-in" not in text


def test_does_not_mutate_inputs_and_deterministic():
    cands = [C("a", "aaa bbb", dvi=80), C("b", "aaa bbb", dvi=90)]
    snapshot = [(c.name, c.dvi) for c in cands]
    r1 = rank_candidates(C("t", "aaa bbb"), cands)
    r2 = rank_candidates(C("t", "aaa bbb"), list(reversed(cands)))
    assert r1 == r2
    assert [(c.name, c.dvi) for c in cands] == snapshot
