import type { GraphEdge, GraphNode } from '../api/types';

export interface LayoutNode {
  id: string;
  label: string;
  x: number;
  y: number;
  r: number;
  layer: number;
  orphan: boolean;
  node: GraphNode | null; // null for the synthetic root
}
export interface LayoutEdge {
  source: string;
  target: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}
export interface Layout {
  nodes: LayoutNode[];
  edges: LayoutEdge[];
  width: number;
  height: number;
}

export const ROOT_ID = 'root';
const COL_W = 250;
const PAD = 36;
const LABEL_ROOM = 190;
const MIN_ROW = 18;

export function nodeRadius(blast: number): number {
  const b = Number.isFinite(blast) && blast > 0 ? blast : 0;
  return Math.min(20, Math.max(5, 5 + 2.2 * Math.sqrt(b)));
}

/**
 * Layered left-to-right layout. Layer = API depth (direct deps = 1). Nodes without a usable depth
 * take their BFS distance from the root; unreachable ones go to a trailing "orphan" layer.
 * Deterministic: output does not depend on input order. Cycles are harmless because layers are
 * never derived recursively.
 */
export function layoutGraph(input: { nodes: GraphNode[]; edges: GraphEdge[] }): Layout {
  const byId = new Map<string, GraphNode>();
  for (const n of [...input.nodes].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))) {
    if (n.id !== ROOT_ID && !byId.has(n.id)) byId.set(n.id, n);
  }
  if (byId.size === 0) return { nodes: [], edges: [], width: 480, height: 240 };

  const edgeKey = new Set<string>();
  const edges: GraphEdge[] = [];
  for (const e of input.edges) {
    const okS = e.source === ROOT_ID || byId.has(e.source);
    const okT = byId.has(e.target);
    if (!okS || !okT || e.source === e.target) continue;
    const k = `${e.source}\u0000${e.target}`;
    if (edgeKey.has(k)) continue;
    edgeKey.add(k);
    edges.push(e);
  }
  edges.sort((a, b) => (a.source < b.source ? -1 : a.source > b.source ? 1 : a.target < b.target ? -1 : a.target > b.target ? 1 : 0));

  const children = new Map<string, string[]>();
  const parents = new Map<string, string[]>();
  for (const e of edges) {
    (children.get(e.source) ?? children.set(e.source, []).get(e.source)!).push(e.target);
    (parents.get(e.target) ?? parents.set(e.target, []).get(e.target)!).push(e.source);
  }

  // BFS distance from root
  const dist = new Map<string, number>([[ROOT_ID, 0]]);
  const queue = [ROOT_ID];
  for (let i = 0; i < queue.length; i++) {
    const cur = queue[i];
    for (const c of children.get(cur) ?? []) {
      if (!dist.has(c)) {
        dist.set(c, dist.get(cur)! + 1);
        queue.push(c);
      }
    }
  }

  const layerOf = new Map<string, number>();
  const orphans: string[] = [];
  let maxLayer = 0;
  for (const [id, n] of byId) {
    const d = Number.isInteger(n.depth) && n.depth >= 1 ? n.depth : dist.get(id);
    if (d === undefined || d < 1) orphans.push(id);
    else {
      layerOf.set(id, d);
      maxLayer = Math.max(maxLayer, d);
    }
  }
  const orphanLayer = maxLayer + 1;
  for (const id of orphans) layerOf.set(id, orphanLayer);

  const layers = new Map<number, string[]>();
  for (const [id, l] of layerOf) (layers.get(l) ?? layers.set(l, []).get(l)!).push(id);
  const lastLayer = orphans.length ? orphanLayer : maxLayer;

  const radius = (id: string) => (id === ROOT_ID ? 9 : nodeRadius(byId.get(id)!.blast_radius));
  const yStack = new Map<string, number>([[ROOT_ID, 0]]);
  const layerHeight = new Map<number, number>([[0, 0]]);

  for (let l = 1; l <= lastLayer; l++) {
    const ids = layers.get(l) ?? [];
    const bary = (id: string): number => {
      const ys = (parents.get(id) ?? []).map((p) => yStack.get(p)).filter((v): v is number => v !== undefined);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : Number.POSITIVE_INFINITY;
    };
    const keyed = ids.map((id) => ({ id, b: bary(id), blast: byId.get(id)!.blast_radius || 0 }));
    keyed.sort((a, b) => (a.b === b.b ? (b.blast - a.blast) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0) : a.b < b.b ? -1 : 1));
    let y = 0;
    let prevR = 0;
    keyed.forEach((k, i) => {
      const r = radius(k.id);
      y += i === 0 ? r : Math.max(prevR + r + 6, MIN_ROW);
      yStack.set(k.id, y);
      prevR = r;
    });
    layerHeight.set(l, keyed.length ? y + prevR : 0);
    layers.set(l, keyed.map((k) => k.id));
  }

  const innerH = Math.max(...layerHeight.values(), 40);
  const out: LayoutNode[] = [];
  const pos = new Map<string, LayoutNode>();
  const add = (id: string, layer: number, orphan: boolean) => {
    const h = layerHeight.get(layer) ?? 0;
    const off = (innerH - h) / 2;
    const n: LayoutNode = {
      id,
      label: id === ROOT_ID ? 'root' : byId.get(id)!.label,
      x: PAD + layer * COL_W,
      y: PAD + off + (id === ROOT_ID ? innerH / 2 : yStack.get(id)!),
      r: radius(id),
      layer,
      orphan,
      node: id === ROOT_ID ? null : byId.get(id)!,
    };
    out.push(n);
    pos.set(id, n);
  };
  add(ROOT_ID, 0, false);
  for (let l = 1; l <= lastLayer; l++) for (const id of layers.get(l) ?? []) add(id, l, orphans.includes(id));

  const ledges: LayoutEdge[] = edges.map((e) => {
    const s = pos.get(e.source)!;
    const t = pos.get(e.target)!;
    return { source: e.source, target: e.target, x1: s.x + s.r, y1: s.y, x2: t.x - t.r, y2: t.y };
  });

  return { nodes: out, edges: ledges, width: PAD * 2 + lastLayer * COL_W + LABEL_ROOM, height: innerH + PAD * 2 };
}
