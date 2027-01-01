// 図の上に浮かぶ部品(裁定B136)。トップの地図とつながりの図が同じ物を使う。
import { useEffect, useLayoutEffect, useRef, useState, type JSX, type ReactNode } from "react";
import { LegalLinks } from "../../components/LegalLinks";
import "./map.css";

export function ZoomControls({
  onZoomIn,
  onZoomOut,
  onFit,
}: {
  readonly onZoomIn: () => void;
  readonly onZoomOut: () => void;
  readonly onFit: () => void;
}): JSX.Element {
  return (
    <div className="jg-zoom" role="group" aria-label="ズーム">
      <button type="button" onClick={onZoomIn} aria-label="拡大" title="拡大">
        <Icon d="M12 5v14M5 12h14" />
      </button>
      <button type="button" onClick={onZoomOut} aria-label="縮小" title="縮小">
        <Icon d="M5 12h14" />
      </button>
      <button type="button" onClick={onFit} aria-label="全体をフィット" title="全体を表示">
        <Icon d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" />
      </button>
    </div>
  );
}

export function Icon({ d, size = 20 }: { readonly d: string; readonly size?: number }): JSX.Element {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={d} />
    </svg>
  );
}

/** カードに出している詳細。一覧だけなら null。 */
export interface MapCardDetail {
  readonly key: string;
  readonly label: string;
}

/**
 * 図の横に立つカード。狭い画面では下から出て、つまみで高さを変えられる。
 * 中身(一覧・選んだ点の詳細)は呼び出し側が渡す。
 *
 * 詳細に入れ替わったら先頭から見せ、閉じたら読んでいた場所と、押した物へ戻す。
 */
export function MapCard({ detail = null, children }: { readonly detail?: MapCardDetail | null; readonly children: ReactNode }): JSX.Element {
  const [tall, setTall] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const listTop = useRef(0);
  const shown = useRef<string | null>(null);
  const opener = useRef<Element | null>(null);
  const key = detail?.key ?? null;

  // 押した物は、描き直しで消える前に覚えておく。
  const lastFocus = useRef<Element | null>(null);
  const focusWasInside = useRef(false);
  useEffect(() => {
    const remember = (e: FocusEvent) => {
      lastFocus.current = e.target as Element;
      focusWasInside.current = scroller.current?.contains(lastFocus.current) ?? false;
    };
    document.addEventListener("focusin", remember);
    return () => document.removeEventListener("focusin", remember);
  }, []);

  useLayoutEffect(() => {
    const box = scroller.current;
    const before = shown.current;
    if (!box || before === key) return;
    shown.current = key;
    if (key === null) {
      box.scrollTop = listTop.current;
      // 閉じるボタンや Escape で消えた物の代わりに、開く前の場所へ戻す。
      if (isFocusLost(box)) {
        const back = opener.current;
        (back?.isConnected && isShown(back) ? (back as HTMLElement) : box).focus({ preventScroll: true });
      }
      opener.current = null;
      return;
    }
    if (before === null) opener.current = lastFocus.current;
    box.scrollTop = 0;
    // カードの中の行を押したら、その行は隠れる。詳細の見出しへ移す。
    // 図の点を押したときは、図の操作を続けられるように動かさない。
    if (isFocusLost(box)) focusHeading(box);
  }, [key]);

  // 同じ詳細のまま、押したボタンだけが消えることがある(中心に移した点の
  // 「ここを中心にする」)。行き場を失ったフォーカスを、見出しへ移す。
  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box || key === null || !focusWasInside.current || lastFocus.current?.isConnected !== false || !isFocusLost(box)) return;
    focusHeading(box);
  });

  return (
    <div className={`jg-mapcard${tall ? " jg-mapcard--tall" : ""}`}>
      <button
        type="button"
        className="jg-mapcard__grip"
        aria-expanded={tall}
        onClick={() => setTall((v) => !v)}
      >
        <span className="jg-sr">{tall ? "カードを小さくする" : "カードを広げる"}</span>
      </button>
      <p className="jg-sr" role="status">{detail ? `「${detail.label}」の詳細を表示しています` : ""}</p>
      <div
        ref={scroller}
        className="jg-mapcard__scroll"
        tabIndex={-1}
        onScroll={(e) => { if (shown.current === null) listTop.current = e.currentTarget.scrollTop; }}
      >
        {children}
        <p className="jg-mapcard__legal"><LegalLinks /></p>
      </div>
    </div>
  );
}

function focusHeading(box: HTMLElement): void {
  const heading = box.querySelector<HTMLElement>("h2");
  heading?.setAttribute("tabindex", "-1");
  heading?.focus({ preventScroll: true });
}

function isShown(el: Element): boolean {
  return el.closest("[hidden]") === null;
}

/** フォーカスしていた物が、消えたか隠れたか。 */
function isFocusLost(box: HTMLElement): boolean {
  const active = document.activeElement;
  return active === null || active === document.body || (box.contains(active) && !isShown(active));
}

export function CloseButton({ label, onClick }: { readonly label: string; readonly onClick: () => void }): JSX.Element {
  return (
    <button type="button" className="jg-close" aria-label={label} title={label} onClick={onClick}>
      <Icon d="M7 7l10 10M17 7L7 17" size={18} />
    </button>
  );
}
