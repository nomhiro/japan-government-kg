// 図を地図のように動かす操作(裁定B136)。
// ドラッグ・2本指・ホイール・キーボードと、選んだ点へ寄る動きを1か所で持つ。
//
// 動きは、利用者が動きを減らす設定にしていないと分かったときだけ付ける。
// 分からないとき(テストの環境など)は、その場で切り替える。
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { cameraAt, clamp, zoomAround, type Camera, type Size } from "./camera";

const DEFAULT_SIZE: Size = { w: 1000, h: 600 };
const FLY_MS = 480;
/** これより動いたら「押した」ではなく「引いた」とみなす(px)。 */
const DRAG_THRESHOLD = 4;
const KEY_PAN_PX = 80;

export type WheelMode =
  /** 画面が固定で、下に続きが無い。ホイールは拡大に使う。 */
  | "zoom"
  /** 下に続く文書の中の図。普通のホイールは文書を送り、Ctrl/⌘ とピンチだけ拡大する。 */
  | "modifier";

export interface MapCameraOptions {
  /** 利用者が動かすまでの視点。器の大きさが変われば計算し直す。 */
  readonly home: (size: Size) => Camera;
  readonly wheel: WheelMode;
  readonly minK?: number;
  readonly maxK?: number;
}

export function motionAllowed(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return window.matchMedia("(prefers-reduced-motion: no-preference)").matches;
}

function easeOut(t: number): number {
  return 1 - (1 - t) ** 4;
}

export function useMapCamera(options: MapCameraOptions) {
  const { home, wheel, minK = 0.12, maxK = 6 } = options;
  const [el, setEl] = useState<SVGSVGElement | null>(null);
  const [size, setSize] = useState<Size>(DEFAULT_SIZE);
  const [moved, setMoved] = useState<Camera | null>(null);
  const [measured, setMeasured] = useState(false);
  const [dragging, setDragging] = useState(false);

  const camera = moved ?? home(size);
  const cameraRef = useRef(camera);
  cameraRef.current = camera;
  const sizeRef = useRef(size);
  sizeRef.current = size;
  const homeRef = useRef(home);
  homeRef.current = home;

  // 器の大きさ。最初の1回は自分で測る(ResizeObserver を待つ1フレームを
  // 既定値で描くと、縦横比が食い違って絵が跳ねる)。
  useEffect(() => {
    if (!el) return;
    const measure = (w: number, h: number) => {
      if (w > 0 && h > 0) setSize((prev) => (prev.w === w && prev.h === h ? prev : { w, h }));
    };
    const rect = el.getBoundingClientRect();
    measure(rect.width, rect.height);
    setMeasured(true);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      const r = entries[0]?.contentRect;
      if (r) measure(r.width, r.height);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);

  const frame = useRef<number | null>(null);
  /** 寄っている途中の行き先。 */
  const flight = useRef<{ readonly to: Camera | null } | null>(null);
  /** 押して止めた動き。引かずに離したら、続きを動かす。 */
  const paused = useRef<{ readonly to: Camera | null } | null>(null);
  const stop = useCallback(() => {
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
    flight.current = null;
  }, []);
  useEffect(() => stop, [stop]);

  const flyTo = useCallback(
    (target: Camera | null) => {
      stop();
      const to = target ?? homeRef.current(sizeRef.current);
      if (!motionAllowed()) {
        setMoved(target);
        return;
      }
      flight.current = { to: target };
      const from = cameraRef.current;
      const start = performance.now();
      const step = (now: number) => {
        const t = clamp((now - start) / FLY_MS, 0, 1);
        if (t >= 1) {
          frame.current = null;
          flight.current = null;
          setMoved(target);
          return;
        }
        const e = easeOut(t);
        setMoved({
          cx: from.cx + (to.cx - from.cx) * e,
          cy: from.cy + (to.cy - from.cy) * e,
          // 倍率は比で動かす(足し算だと、寄る終わりだけ急に速く見える)。
          k: from.k * (to.k / from.k) ** e,
        });
        frame.current = requestAnimationFrame(step);
      };
      frame.current = requestAnimationFrame(step);
    },
    [stop],
  );

  const zoomBy = useCallback(
    (factor: number, at?: { x: number; y: number }) => {
      const s = sizeRef.current;
      flyTo(zoomAround(cameraRef.current, factor, at ?? { x: s.w / 2, y: s.h / 2 }, s, minK, maxK));
    },
    [flyTo, minK, maxK],
  );

  const setNow = useCallback(
    (next: Camera) => {
      stop();
      cameraRef.current = next;
      setMoved(next);
    },
    [stop],
  );

  // React の onWheel は受け身(passive)で登録され、ページの送りを止められない。
  useEffect(() => {
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      const pinch = e.ctrlKey || e.metaKey;
      if (wheel === "modifier" && !pinch) return;
      e.preventDefault();
      const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1;
      const delta = clamp(e.deltaY * unit, -240, 240);
      const factor = Math.exp(-delta * (pinch ? 0.01 : 0.0016));
      const r = el.getBoundingClientRect();
      const s = sizeRef.current;
      setNow(zoomAround(cameraRef.current, factor, { x: e.clientX - r.left, y: e.clientY - r.top }, s, minK, maxK));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [el, wheel, setNow, minK, maxK]);

  // --- 指とマウス ------------------------------------------------------------
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{ x: number; y: number; t: number; vx: number; vy: number; far: number } | null>(null);
  const suppressClick = useRef(false);

  const onPointerDown = useCallback(
    (e: ReactPointerEvent<SVGSVGElement>) => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      // 押す間は止める(動いたままだと、離す前に別の点がポインタの下へ来る)。
      const going = flight.current;
      stop();
      paused.current = pointers.current.size === 0 ? going : null;
      pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.current.size === 1) {
        suppressClick.current = false;
        gesture.current = { x: e.clientX, y: e.clientY, t: performance.now(), vx: 0, vy: 0, far: 0 };
      } else {
        suppressClick.current = true;
      }
    },
    [stop],
  );

  const onPointerMove = useCallback(
    (e: ReactPointerEvent<SVGSVGElement>) => {
      const before = pointers.current.get(e.pointerId);
      if (!before) return;
      // 浮かぶ部品の上で離すと、離したことが届かない。押していないなら終わらせる。
      if (e.pointerType === "mouse" && e.buttons === 0) {
        pointers.current.delete(e.pointerId);
        gesture.current = null;
        setDragging(false);
        return;
      }
      const now = { x: e.clientX, y: e.clientY };
      const others = [...pointers.current.entries()].filter(([id]) => id !== e.pointerId);
      const other = others[0]?.[1];
      pointers.current.set(e.pointerId, now);
      const cam = cameraRef.current;

      if (other) {
        const d0 = Math.hypot(before.x - other.x, before.y - other.y) || 1;
        const d1 = Math.hypot(now.x - other.x, now.y - other.y) || 1;
        const r = e.currentTarget.getBoundingClientRect();
        const mid = { x: (now.x + other.x) / 2 - r.left, y: (now.y + other.y) / 2 - r.top };
        const panned = { ...cam, cx: cam.cx - (now.x - before.x) / 2 / cam.k, cy: cam.cy - (now.y - before.y) / 2 / cam.k };
        setNow(zoomAround(panned, d1 / d0, mid, sizeRef.current, minK, maxK));
        return;
      }

      const g = gesture.current;
      if (!g) return;
      const dx = now.x - before.x;
      const dy = now.y - before.y;
      g.far = Math.max(g.far, Math.hypot(now.x - g.x, now.y - g.y));
      if (g.far <= DRAG_THRESHOLD) return;
      if (!suppressClick.current) {
        // 引き始めてから捕まえる。押した瞬間に捕まえると、点の上の
        // クリックが図そのものへのクリックに化ける。
        suppressClick.current = true;
        paused.current = null;
        setDragging(true);
        e.currentTarget.setPointerCapture?.(e.pointerId);
      }
      const t = performance.now();
      const dt = Math.max(1, t - g.t);
      g.vx = g.vx * 0.6 + (dx / dt) * 0.4;
      g.vy = g.vy * 0.6 + (dy / dt) * 0.4;
      g.t = t;
      setNow({ ...cam, cx: cam.cx - dx / cam.k, cy: cam.cy - dy / cam.k });
    },
    [setNow, minK, maxK],
  );

  const onPointerEnd = useCallback((e: ReactPointerEvent<SVGSVGElement>) => {
    if (!pointers.current.delete(e.pointerId) || pointers.current.size > 0) return;
    setDragging(false);
    const g = gesture.current;
    gesture.current = null;
    const resume = paused.current;
    paused.current = null;
    if (resume) {
      flyTo(resume.to);
      return;
    }
    if (!g || e.type !== "pointerup" || !suppressClick.current || !motionAllowed()) return;
    if (performance.now() - g.t > 60 || Math.hypot(g.vx, g.vy) < 0.15) return;
    // 指を離したあとの滑り。
    let { vx, vy } = g;
    let last = performance.now();
    const glide = (now: number) => {
      const dt = Math.min(32, now - last);
      last = now;
      const decay = Math.exp(-dt / 160);
      vx *= decay;
      vy *= decay;
      const cam = cameraRef.current;
      setMoved({ ...cam, cx: cam.cx - (vx * dt) / cam.k, cy: cam.cy - (vy * dt) / cam.k });
      frame.current = Math.hypot(vx, vy) > 0.02 ? requestAnimationFrame(glide) : null;
    };
    frame.current = requestAnimationFrame(glide);
  }, [flyTo]);

  /** 引いたあとに来るクリックは「押した」ではない。1回だけ打ち消す。 */
  const wasDrag = useCallback(() => {
    if (!suppressClick.current) return false;
    suppressClick.current = false;
    return true;
  }, []);

  const onKeyDown = useCallback(
    (e: ReactKeyboardEvent<SVGSVGElement>) => {
      // 戻る(Alt+←)やページの拡大(Ctrl・⌘)を奪わない。Shift は「+」の入力に要る。
      if (e.target !== e.currentTarget || e.altKey || e.ctrlKey || e.metaKey) return;
      const cam = cameraRef.current;
      const step = KEY_PAN_PX / cam.k;
      const next: Record<string, Camera> = {
        ArrowLeft: { ...cam, cx: cam.cx - step },
        ArrowRight: { ...cam, cx: cam.cx + step },
        ArrowUp: { ...cam, cy: cam.cy - step },
        ArrowDown: { ...cam, cy: cam.cy + step },
      };
      const move = next[e.key];
      if (move) {
        e.preventDefault();
        setNow(move);
      } else if (e.key === "+" || e.key === "=") {
        e.preventDefault();
        zoomBy(1.25);
      } else if (e.key === "-") {
        e.preventDefault();
        zoomBy(0.8);
      }
    },
    [setNow, zoomBy],
  );

  const reset = useCallback(() => {
    stop();
    paused.current = null;
    setMoved(null);
  }, [stop]);

  return {
    ref: setEl,
    size,
    /** 器の大きさを測り終えたか。測る前に寄る先を決めると、ずれた所へ寄る。 */
    measured,
    camera,
    dragging,
    flyTo,
    /** 動きを付けずに、その場で視点を置く。 */
    jumpTo: setNow,
    zoomBy,
    reset,
    wasDrag,
    cameraAt,
    handlers: {
      onPointerDown,
      onPointerMove,
      onPointerUp: onPointerEnd,
      onPointerCancel: onPointerEnd,
      onLostPointerCapture: onPointerEnd,
      onKeyDown,
    },
  } as const;
}
