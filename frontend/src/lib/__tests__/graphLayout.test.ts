import { describe, it, expect } from 'vitest';
import { layoutGraph } from '../graphLayout';
import type { GraphNode, GraphEdge } from '../../api/types';

const n = (id: string, depth: number, blast = 1, extra: Partial<GraphNode> = {}): GraphNode => ({
  id, label: id, ecosystem: 'npm', classification: 'stable', dvi: 70, direct: depth === 1, depth, blast_radius: blast, ...extra,
});
const e = (source: string, target: string): GraphEdge => ({ source, target });

describe('layoutGraph', () => {
  it('layers nodes by depth with root at layer 0 and x increasing', () => {
    const out = layoutGraph({ nodes: [n('a', 1), n('b', 2), n('c', 3)], edges: [e('root', 'a'), e('a', 'b'), e('b', 'c')] });
    const by = Object.fromEntries(out.nodes.map((x) => [x.id, x]));
    expect(by.root.layer).toBe(0);
    expect(by.a.layer).toBe(1);
    expect(by.b.layer).toBe(2);
    expect(by.c.layer).toBe(3);
    expect(by.root.x).toBeLessThan(by.a.x);
    expect(by.a.x).toBeLessThan(by.b.x);
    expect(by.b.x).toBeLessThan(by.c.x);
    expect(out.edges).toHaveLength(3);
    expect(out.width).toBeGreaterThan(by.c.x);
  });

  it('survives cycles', () => {
    const out = layoutGraph({ nodes: [n('a', 1), n('b', 2)], edges: [e('root', 'a'), e('a', 'b'), e('b', 'a'), e('a', 'a')] });
    expect(out.nodes).toHaveLength(3);
    for (const p of out.nodes) {
      expect(Number.isFinite(p.x)).toBe(true);
      expect(Number.isFinite(p.y)).toBe(true);
    }
  });

  it('places orphan nodes in a trailing layer and flags them', () => {
    const out = layoutGraph({ nodes: [n('a', 1), n('z', 0)], edges: [e('root', 'a')] });
    const z = out.nodes.find((x) => x.id === 'z')!;
    expect(z.orphan).toBe(true);
    expect(z.layer).toBe(2);
    expect(out.nodes.find((x) => x.id === 'a')!.orphan).toBe(false);
  });

  it('derives a layer from edges when depth is missing but the node is reachable', () => {
    const out = layoutGraph({ nodes: [n('a', 1), n('b', 0)], edges: [e('root', 'a'), e('a', 'b')] });
    const b = out.nodes.find((x) => x.id === 'b')!;
    expect(b.layer).toBe(2);
    expect(b.orphan).toBe(false);
  });

  it('is deterministic regardless of input order', () => {
    const nodes = [n('a', 1, 5), n('b', 1, 2), n('c', 2, 1), n('d', 2, 1), n('e', 3, 1)];
    const edges = [e('root', 'a'), e('root', 'b'), e('a', 'c'), e('b', 'd'), e('c', 'e')];
    const one = layoutGraph({ nodes, edges });
    const two = layoutGraph({ nodes: [...nodes].reverse(), edges: [...edges].reverse() });
    expect(JSON.stringify(one)).toBe(JSON.stringify(two));
  });

  it('handles an empty graph', () => {
    const out = layoutGraph({ nodes: [], edges: [] });
    expect(out.nodes).toHaveLength(0);
    expect(out.edges).toHaveLength(0);
    expect(out.width).toBeGreaterThan(0);
    expect(out.height).toBeGreaterThan(0);
  });

  it('sizes nodes by blast radius within a cap and drops dangling edges', () => {
    const out = layoutGraph({ nodes: [n('small', 1, 1), n('big', 1, 40), n('huge', 1, 100000)], edges: [e('root', 'small'), e('root', 'big'), e('ghost', 'big')] });
    const r = Object.fromEntries(out.nodes.map((x) => [x.id, x.r]));
    expect(r.big).toBeGreaterThan(r.small);
    expect(r.huge).toBeLessThanOrEqual(20);
    expect(out.edges).toHaveLength(2);
  });

  it('does not overlap nodes inside a layer', () => {
    const nodes = Array.from({ length: 12 }, (_, i) => n('p' + i, 1, i * 3));
    const out = layoutGraph({ nodes, edges: nodes.map((x) => e('root', x.id)) });
    const layer = out.nodes.filter((x) => x.layer === 1).sort((a, b) => a.y - b.y);
    for (let i = 1; i < layer.length; i++) expect(layer[i].y - layer[i - 1].y).toBeGreaterThanOrEqual(layer[i].r + layer[i - 1].r);
  });
});
