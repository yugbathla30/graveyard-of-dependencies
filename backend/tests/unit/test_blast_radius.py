from __future__ import annotations

import pytest

from app.services.graph.blast_radius import ROOT, compute_blast_radius, compute_depths, truncate_graph

DIAMOND = [(ROOT, "a"), (ROOT, "b"), ("a", "c"), ("b", "c"), ("c", "d")]


def test_root_constant():
    assert ROOT == "__root__"


# --------------------------------------------------------------------- depths
def test_depths_basic():
    assert compute_depths(DIAMOND) == {"a": 1, "b": 1, "c": 2, "d": 3}


def test_depths_shortest_path_wins():
    assert compute_depths([(ROOT, "a"), ("a", "b"), ("b", "c"), (ROOT, "c")]) == {"a": 1, "b": 2, "c": 1}


def test_depths_unreachable_absent():
    d = compute_depths([(ROOT, "a"), ("x", "y")])
    assert d == {"a": 1}


def test_depths_cycle_and_selfloop_and_duplicates():
    edges = [(ROOT, "a"), ("a", "b"), ("b", "a"), ("a", "a"), ("a", "b"), ("b", "c")]
    assert compute_depths(edges) == {"a": 1, "b": 2, "c": 3}


def test_depths_empty_and_root_only():
    assert compute_depths([]) == {}
    assert compute_depths([(ROOT, ROOT)]) == {}


def test_depths_edge_back_to_root_ignored():
    assert compute_depths([(ROOT, "a"), ("a", ROOT)]) == {"a": 1}


def test_depths_root_excluded():
    assert ROOT not in compute_depths(DIAMOND)


def test_depths_deep_chain_no_recursion_error():
    n = 5000
    edges = [(ROOT, "n0")] + [(f"n{i}", f"n{i+1}") for i in range(n)]
    d = compute_depths(edges)
    assert d[f"n{n}"] == n + 1


# --------------------------------------------------------------- blast radius
def test_blast_radius_diamond():
    r = compute_blast_radius(["a", "b", "c", "d"], DIAMOND)
    assert r == {"a": 1, "b": 1, "c": 3, "d": 4}


def test_blast_radius_direct_dep_is_one():
    assert compute_blast_radius(["a"], [(ROOT, "a")]) == {"a": 1}


def test_blast_radius_excludes_root_key_and_self():
    r = compute_blast_radius([ROOT, "a"], [(ROOT, "a")])
    assert r == {"a": 1}


def test_blast_radius_cycle():
    r = compute_blast_radius(["a", "b"], [(ROOT, "a"), ("a", "b"), ("b", "a")])
    assert r == {"a": 2, "b": 2}


def test_blast_radius_self_loop_and_duplicates_ignored():
    r = compute_blast_radius(["a", "b"], [(ROOT, "a"), ("a", "a"), ("a", "b"), ("a", "b"), (ROOT, "a")])
    assert r == {"a": 1, "b": 2}


def test_blast_radius_isolated_and_unreachable():
    r = compute_blast_radius(["a", "x", "y", "z"], [(ROOT, "a"), ("y", "x")])
    assert r == {"a": 1, "x": 1, "y": 0, "z": 0}


def test_blast_radius_edges_outside_nodes_still_count_as_ancestors():
    r = compute_blast_radius(["c"], [(ROOT, "a"), ("a", "c")])
    assert r == {"c": 2}


def test_blast_radius_diamond_not_double_counted():
    edges = [(ROOT, "a"), ("a", "b"), ("a", "c"), ("b", "d"), ("c", "d"), ("d", "e")]
    r = compute_blast_radius(list("abcde"), edges)
    assert r["d"] == 4 and r["e"] == 5


def test_blast_radius_accepts_iterables():
    r = compute_blast_radius(iter(["a"]), iter([(ROOT, "a")]))
    assert r == {"a": 1}


def test_blast_radius_large_chain_performance():
    n = 800
    edges = [(ROOT, "n0")] + [(f"n{i}", f"n{i+1}") for i in range(n)]
    r = compute_blast_radius([f"n{i}" for i in range(n + 1)], edges)
    assert r[f"n{n}"] == n + 1 and r["n0"] == 1


def test_blast_radius_wide_fanin():
    edges = [(ROOT, f"p{i}") for i in range(300)] + [(f"p{i}", "shared") for i in range(300)]
    r = compute_blast_radius(["shared"], edges)
    assert r["shared"] == 301


def test_blast_radius_empty():
    assert compute_blast_radius([], []) == {}


# ------------------------------------------------------------------- truncate
def test_truncate_no_truncation():
    nodes, edges, trunc = truncate_graph(["a", "b", "c", "d"], DIAMOND, 4)
    assert trunc is False
    assert nodes == ["a", "b", "c", "d"]
    assert set(edges) == set(DIAMOND)


def test_truncate_levelwise_sorted_by_id():
    edges = [(ROOT, "a"), (ROOT, "b"), ("a", "z"), ("b", "c")]
    nodes, kept, trunc = truncate_graph(["a", "b", "c", "z"], edges, 3)
    assert nodes == ["a", "b", "c"] and trunc is True
    assert set(kept) == {(ROOT, "a"), (ROOT, "b"), ("b", "c")}


def test_truncate_ties_broken_by_id():
    nodes, kept, trunc = truncate_graph(["b", "a"], [(ROOT, "b"), (ROOT, "a")], 1)
    assert nodes == ["a"] and trunc is True and kept == [(ROOT, "a")]


def test_truncate_root_not_counted_and_edges_only_between_kept():
    edges = [(ROOT, "a"), ("a", "b"), ("b", "c")]
    nodes, kept, trunc = truncate_graph(["a", "b", "c"], edges, 2)
    assert nodes == ["a", "b"] and trunc
    assert set(kept) == {(ROOT, "a"), ("a", "b")}


def test_truncate_exact_fit_not_truncated():
    nodes, _, trunc = truncate_graph(["a", "b"], [(ROOT, "a"), ("a", "b")], 2)
    assert nodes == ["a", "b"] and trunc is False


@pytest.mark.parametrize("m", [0, -1, -100])
def test_truncate_invalid_max(m):
    with pytest.raises(ValueError):
        truncate_graph(["a"], [(ROOT, "a")], m)


def test_truncate_cycles_and_duplicates():
    edges = [(ROOT, "a"), ("a", "b"), ("b", "a"), ("a", "a"), ("a", "b")]
    nodes, kept, trunc = truncate_graph(["a", "b"], edges, 10)
    assert nodes == ["a", "b"] and not trunc
    assert sorted(kept) == sorted({(ROOT, "a"), ("a", "b"), ("b", "a")})


def test_truncate_unreachable_nodes_come_last_sorted():
    nodes, kept, trunc = truncate_graph(["q", "a", "p"], [(ROOT, "a")], 10)
    assert nodes == ["a", "p", "q"] and not trunc
    nodes, _, trunc = truncate_graph(["q", "a", "p"], [(ROOT, "a")], 2)
    assert nodes == ["a", "p"] and trunc


def test_truncate_root_in_nodes_ignored():
    nodes, _, trunc = truncate_graph([ROOT, "a"], [(ROOT, "a")], 1)
    assert nodes == ["a"] and not trunc


def test_truncate_deterministic_under_input_order():
    edges = [(ROOT, f"n{i}") for i in range(20)] + [(f"n{i}", f"m{i}") for i in range(20)]
    a = truncate_graph([f"n{i}" for i in range(20)] + [f"m{i}" for i in range(20)], edges, 15)
    b = truncate_graph([f"m{i}" for i in range(20)][::-1] + [f"n{i}" for i in range(20)], edges[::-1], 15)
    assert a == b


def test_truncate_empty():
    assert truncate_graph([], [], 5) == ([], [], False)
