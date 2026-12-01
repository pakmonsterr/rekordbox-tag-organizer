// An SVG canvas you can pan (drag empty space, two-finger scroll) and zoom (pinch, ⌘-scroll,
// the zoom bar). Anything marked `data-node` handles its own pointer events.
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

export type XY = { x: number; y: number };
export type Box = { x0: number; y0: number; x1: number; y1: number };
export type PanZoomCtl = { fit: () => void; centerOn: (p: XY) => void };
type View = { x: number; y: number; k: number };

export function PanZoom(props: {
  bounds: Box; fitKey: string; testid: string;
  children: (toWorld: (cx: number, cy: number) => XY) => ReactNode;
  onBackground?: () => void;
  ctl?: (c: PanZoomCtl) => void;
  overlay?: ReactNode;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 });
  const viewRef = useRef(view);
  viewRef.current = view;
  const boundsRef = useRef(props.bounds);
  boundsRef.current = props.bounds;

  const fit = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const b = boundsRef.current, w = el.clientWidth, h = el.clientHeight, pad = 40;
    const k = Math.min(1.4, (w - pad * 2) / Math.max(1, b.x1 - b.x0), (h - pad * 2) / Math.max(1, b.y1 - b.y0));
    setView({ k, x: w / 2 - k * (b.x0 + b.x1) / 2, y: h / 2 - k * (b.y0 + b.y1) / 2 });
  }, []);
  const centerOn = useCallback((p: XY) => {
    const el = ref.current;
    if (!el) return;
    const k = Math.max(viewRef.current.k, 0.8);
    setView({ k, x: el.clientWidth / 2 - k * p.x, y: el.clientHeight / 2 - k * p.y });
  }, []);
  useEffect(() => props.ctl?.({ fit, centerOn }), [props, fit, centerOn]);
  useEffect(fit, [fit, props.fitKey]);

  useEffect(() => {
    const el = ref.current!;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const v = viewRef.current;
      if (e.ctrlKey || e.metaKey) { // pinch or ⌘-scroll: zoom around the pointer
        const r = el.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
        const k = Math.min(3, Math.max(0.15, v.k * Math.exp(-e.deltaY * 0.01)));
        setView({ k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k });
      } else setView({ ...v, x: v.x - e.deltaX, y: v.y - e.deltaY });
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);

  const pan = useRef<{ sx: number; sy: number; v: View; moved: boolean } | null>(null);
  const [panning, setPanning] = useState(false);
  const toWorld = useCallback((cx: number, cy: number): XY => {
    const r = ref.current!.getBoundingClientRect(), v = viewRef.current;
    return { x: (cx - r.left - v.x) / v.k, y: (cy - r.top - v.y) / v.k };
  }, []);
  const zoomBy = (f: number) => {
    const el = ref.current!, v = viewRef.current, px = el.clientWidth / 2, py = el.clientHeight / 2;
    const k = Math.min(3, Math.max(0.15, v.k * f));
    setView({ k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k });
  };

  return (
    <div className="pz-canvas">
      <svg ref={ref} data-testid={props.testid} className={panning ? "panning" : ""}
        onPointerDown={(e) => {
          if ((e.target as Element).closest("[data-node]")) return;
          pan.current = { sx: e.clientX, sy: e.clientY, v: viewRef.current, moved: false };
          ref.current!.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          const p = pan.current;
          if (!p) return;
          if (!p.moved && Math.abs(e.clientX - p.sx) + Math.abs(e.clientY - p.sy) > 3) { p.moved = true; setPanning(true); }
          if (p.moved) setView({ ...p.v, x: p.v.x + e.clientX - p.sx, y: p.v.y + e.clientY - p.sy });
        }}
        onPointerUp={() => {
          if (pan.current && !pan.current.moved) props.onBackground?.();
          pan.current = null;
          setPanning(false);
        }}>
        <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>{props.children(toWorld)}</g>
      </svg>
      {props.overlay}
      <div className="zoombar pz-zoom">
        <button onClick={() => zoomBy(1 / 1.25)} title="Zoom out">−</button>
        <span className="zoom-pct" data-testid="pz-zoom">{Math.round(view.k * 100)}%</span>
        <button onClick={() => zoomBy(1.25)} title="Zoom in">+</button>
        <button onClick={fit}>Fit</button>
      </div>
    </div>
  );
}

/** Words of a name over up to three lines that fit `width` at font size `fs`, or null if they don't. */
export function wrapName(name: string, width: number, fs: number): string[] | null {
  const per = Math.max(1, Math.floor(width / (fs * 0.56)));
  const out: string[] = [];
  let cur = "";
  for (const w of name.split(/\s+/)) {
    if (w.length > per) return null;
    if (!cur) cur = w;
    else if ((cur + " " + w).length <= per) cur += " " + w;
    else { out.push(cur); cur = w; }
  }
  if (cur) out.push(cur);
  return out.length <= 3 ? out : null;
}
