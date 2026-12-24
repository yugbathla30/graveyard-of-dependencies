import { options, type VNode } from 'preact';

// Preact 11 stopped turning `gap: 12` into `gap: 12px` (that moved to preact/compat). A bare number is not a valid
// length, so the browser drops it without a warning. This restores the usual behaviour for the whole app.

const UNITLESS = new Set([
  'animationIterationCount', 'aspectRatio', 'columnCount', 'columns', 'fillOpacity', 'flex', 'flexGrow', 'flexShrink', 'floodOpacity',
  'fontWeight', 'gridArea', 'gridColumn', 'gridColumnEnd', 'gridColumnStart', 'gridRow', 'gridRowEnd', 'gridRowStart', 'lineClamp',
  'lineHeight', 'opacity', 'order', 'orphans', 'scale', 'stopOpacity', 'strokeDasharray', 'strokeDashoffset', 'strokeMiterlimit',
  'strokeOpacity', 'strokeWidth', 'tabSize', 'widows', 'zIndex', 'zoom',
]);

type Style = Record<string, unknown>;

export function withUnits(style: Style): Style {
  let out = style;
  for (const key in style) {
    const value = style[key];
    if (typeof value !== 'number' || value === 0 || key.startsWith('--') || UNITLESS.has(key)) continue;
    if (out === style) out = { ...style }; // the object may be shared between renders
    out[key] = `${value}px`;
  }
  return out;
}

const previous = options.vnode;
options.vnode = (vnode: VNode) => {
  if (typeof vnode.type === 'string') {
    const props = vnode.props as { style?: unknown };
    if (props.style && typeof props.style === 'object') props.style = withUnits(props.style as Style);
  }
  previous?.(vnode);
};
