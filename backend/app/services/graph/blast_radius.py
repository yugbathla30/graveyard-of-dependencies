"""Dependency-graph metrics: depth, blast radius and bounded truncation. Iterative (no recursion)."""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Dict, Iterable, List, Set, Tuple

ROOT = "__root__"
Edge = Tuple[str, str]


def _adjacency(edges: Iterable[Edge]):
    """Child sets per parent and parent sets per child; self-loops, duplicates and edges into ROOT dropped."""
    children: Dict[str, Set[str]] = defaultdict(set)
    parents: Dict[str, Set[str]] = defaultdict(set)
    for a, b in edges:
        if a == b or b == ROOT:
            continue
        children[a].add(b)
        parents[b].add(a)
    return children, parents


def compute_depths(edges: Iterable[Edge]) -> Dict[str, int]:
    """Shortest distance from ROOT (direct dependencies = 1). Unreachable nodes are absent."""
    children, _ = _adjacency(edges)
    depth: Dict[str, int] = {ROOT: 0}
    queue = deque([ROOT])
    while queue:
        cur = queue.popleft()
        for ch in children.get(cur, ()):
            if ch not in depth:
                depth[ch] = depth[cur] + 1
                queue.append(ch)
    depth.pop(ROOT)
    return depth


def compute_blast_radius(nodes: Iterable[str], edges: Iterable[Edge]) -> Dict[str, int]:
    """Number of distinct ancestors of each node (ROOT counts as one)."""
    _, parents = _adjacency(list(edges))
    result: Dict[str, int] = {}
    for node in nodes:
        if node == ROOT or node in result:
            continue
        seen: Set[str] = set()
        stack = list(parents.get(node, ()))
        while stack:
            cur = stack.pop()
            if cur in seen or cur == node:
                continue
            seen.add(cur)
            stack.extend(parents.get(cur, ()))
        result[node] = len(seen)
    return result


def truncate_graph(
    nodes: Iterable[str], edges: Iterable[Edge], max_nodes: int
) -> Tuple[List[str], List[Edge], bool]:
    """Keep at most ``max_nodes`` non-root nodes in BFS order from ROOT (each level sorted by id).

    ROOT is always kept and not counted (it is not in the returned node list); nodes unreachable from ROOT
    come last, sorted. Returns ``(kept_nodes, kept_edges, truncated)``; edges are sorted and de-duplicated.
    """
    if not isinstance(max_nodes, int) or max_nodes <= 0:
        raise ValueError("max_nodes must be a positive integer")
    edge_list = list(edges)
    children, _ = _adjacency(edge_list)
    universe: Set[str] = {n for n in nodes if n != ROOT}
    for a, b in edge_list:
        for n in (a, b):
            if n != ROOT:
                universe.add(n)

    order: List[str] = []
    seen: Set[str] = {ROOT}
    level = [ROOT]
    while level:
        nxt: Set[str] = set()
        for cur in level:
            for ch in children.get(cur, ()):
                if ch not in seen:
                    seen.add(ch)
                    nxt.add(ch)
        level = sorted(nxt)
        order.extend(level)
    order.extend(sorted(universe - seen))

    kept = order[:max_nodes]
    keep_set = set(kept) | {ROOT}
    kept_edges = sorted((a, b) for a, kids in children.items() for b in kids if a in keep_set and b in keep_set)
    return kept, kept_edges, len(order) > len(kept)
