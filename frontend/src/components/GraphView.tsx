import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import type { GraphNode, ProjectGraph } from '../api/types';
import { classMeta } from '../lib/format';
import { layoutGraph, type LayoutNode } from '../lib/graphLayout';
import { navigate, packagePath } from '../lib/router';
import { Icon } from './ui';

interface VB { x: number; y: number; w: number; h: number }

export function packageHref(n: GraphNode): string {
  const direct = n.package_id ?? (/^\d+$/.test(String(n.id)) ? Number(n.id) : null);
  if (direct) return packagePath(direct, n.resolved_version);
  return `/graveyard?q=${encodeURIComponent(n.label)}&ecosystem=${n.ecosystem}`;
}

export function GraphView({ graph }: { graph: ProjectGraph }) {
  const layout = useMemo(() => layoutGraph(graph), [graph]);
  const box = useRef<HTMLDivElement>(null);
  const [vb, setVb] = useState<VB>({ x: 0, y: 0, w: layout.width, h: layout.height });
  const drag = useRef<{ x: number; y: number; vb: VB; moved: boolean } | null>(null);

  const fit = () => {
    const r = box.current?.getBoundingClientRect();
    const aspect = r && r.height ? r.width / r.height : 2;
    // Fit everything when it stays legible; otherwise fit the width and start at the top.
    const wholeScale = r && r.height ? Math.min(r.width / layout.width, r.height / layout.height) : 1;
    if (wholeScale >= 0.5 || !r) {
      let w = layout.width;
      let h = w / aspect;
      if (h < layout.height) {
        h = layout.height;
        w = h * aspect;
      }
      setVb({ x: (layout.width - w) / 2, y: (layout.height - h) / 2, w, h });
    } else {
      const w = layout.width;
      setVb({ x: 0, y: 0, w, h: w / aspect });
    }
  };
  useEffect(fit, [layout]);

  const zoom = (f: number, cx?: number, cy?: number) =>
    setVb((v) => {
      const nw = Math.max(80, Math.min(layout.width * 4, v.w * f));
      const k = nw / v.w;
      const px = cx ?? v.x + v.w / 2;
      const py = cy ?? v.y + v.h / 2;
      return { x: px - (px - v.x) * k, y: py - (py - v.y) * k, w: nw, h: v.h * k };
    });

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      setVb((v) => {
        const px = v.x + ((e.clientX - r.left) / r.width) * v.w;
        const py = v.y + ((e.clientY - r.top) / r.height) * v.h;
        const f = e.deltaY > 0 ? 1.15 : 1 / 1.15;
        const nw = Math.max(80, Math.min(layout.width * 4, v.w * f));
        const k = nw / v.w;
        return { x: px - (px - v.x) * k, y: py - (py - v.y) * k, w: nw, h: v.h * k };
      });
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [layout.width]);

  const onDown = (e: PointerEvent) => {
    if (e.button !== 0) return;
    drag.current = { x: e.clientX, y: e.clientY, vb, moved: false };
  };
  const onMove = (e: PointerEvent) => {
    const d = drag.current;
    const el = box.current;
    if (!d || !el) return;
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    if (!d.moved && Math.hypot(dx, dy) < 4) return;
    d.moved = true;
    const r = el.getBoundingClientRect();
    setVb({ ...d.vb, x: d.vb.x - (dx / r.width) * d.vb.w, y: d.vb.y - (dy / r.height) * d.vb.h });
  };
  const onUp = () => {
    setTimeout(() => (drag.current = null), 0);
  };
  const open = (n: LayoutNode) => {
    if (drag.current?.moved || !n.node) return;
    navigate(packageHref(n.node));
  };
  const onKey = (e: KeyboardEvent) => {
    const step = vb.w * 0.1;
    if (e.key === '+' || e.key === '=') zoom(1 / 1.2);
    else if (e.key === '-') zoom(1.2);
    else if (e.key === '0') fit();
    else if (e.key === 'ArrowLeft' && e.target === box.current) setVb((v) => ({ ...v, x: v.x - step }));
    else if (e.key === 'ArrowRight' && e.target === box.current) setVb((v) => ({ ...v, x: v.x + step }));
    else if (e.key === 'ArrowUp' && e.target === box.current) setVb((v) => ({ ...v, y: v.y - step }));
    else if (e.key === 'ArrowDown' && e.target === box.current) setVb((v) => ({ ...v, y: v.y + step }));
  };

  const visibleLabels = vb.w < layout.width * 2.2 || layout.nodes.length < 120;
  return (
    <div class="graph" ref={box} onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerLeave={onUp} onKeyDown={onKey} tabIndex={0} role="group" aria-label="Dependency graph. Drag to pan, scroll or use plus and minus to zoom, zero to fit.">
      <div class="graph__tools">
        <button class="btn btn--sm" type="button" aria-label="Zoom in" onClick={() => zoom(1 / 1.3)}>
          <Icon name="plus" size={14} />
        </button>
        <button class="btn btn--sm" type="button" aria-label="Zoom out" onClick={() => zoom(1.3)}>
          <Icon name="minus" size={14} />
        </button>
        <button class="btn btn--sm" type="button" onClick={fit}>
          <Icon name="fit" size={14} />
          Fit
        </button>
      </div>
      <svg viewBox={`${vb.x} ${vb.y} ${vb.w} ${vb.h}`} preserveAspectRatio="xMidYMid meet" role="presentation">
        <g>
          {layout.edges.map((e) => {
            const mx = (e.x1 + e.x2) / 2;
            return <path key={`${e.source}>${e.target}`} class="gedge" d={`M${e.x1} ${e.y1} C${mx} ${e.y1} ${mx} ${e.y2} ${e.x2} ${e.y2}`} />;
          })}
        </g>
        <g>
          {layout.nodes.map((n) => {
            const m = classMeta(n.node?.classification ?? null);
            const isRoot = !n.node;
            const desc = isRoot
              ? 'Project root'
              : `${n.label}, ${m.label}${n.node!.dvi !== null ? `, DVI ${n.node!.dvi}` : ''}, blast radius ${n.node!.blast_radius}, ${n.node!.direct ? 'direct' : `transitive depth ${n.node!.depth}`}`;
            return (
              <g
                key={n.id}
                class="gnode"
                transform={`translate(${n.x} ${n.y})`}
                style={{ '--c': isRoot ? 'var(--ink)' : m.color }}
                tabIndex={isRoot ? -1 : 0}
                role={isRoot ? 'img' : 'link'}
                aria-label={desc}
                onClick={() => open(n)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !isRoot) {
                    e.stopPropagation();
                    open(n);
                  }
                }}
              >
                <title>{desc}</title>
                <circle r={n.r} />
                {(visibleLabels || n.r > 9) && (
                  <text x={n.r + 6} y={4}>
                    {isRoot ? 'root' : n.label}
                  </text>
                )}
              </g>
            );
          })}
        </g>
      </svg>
    </div>
  );
}
