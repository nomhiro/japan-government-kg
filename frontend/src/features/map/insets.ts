// 図の上に浮かぶ部品が隠す幅(裁定B136)。map.css / graph.css の寸法と対。
// 選んだ点がカードの下に隠れないように、視点はこの分だけ中心をずらす。
import { useSyncExternalStore } from "react";
import type { Bounds, Insets, Size } from "./camera";

/** これ以上なら、カードは左に立つ。狭ければ下から出る(CSSの media と同じ値)。 */
export const WIDE_MIN = 900;
/** 下から出るカードの高さ(器の高さに対する割合)。 */
export const SHEET_RATIO = 0.42;
/** 背の低い画面でも、図の高さのこの割合は空ける。 */
const MIN_OPEN_RATIO = 0.35;

/**
 * 狭くて背も低い画面(横向きの携帯電話、400%に拡大した画面)。
 * 図の上に重ねる場所が無いので、図・操作・カードを縦に並べて、ページごと送る。
 * CSSの media と同じ値。
 */
const STACKED = "(max-width: 899px) and (max-height: 480px)";

export function useStacked(): boolean {
  return useSyncExternalStore(
    (notify) => {
      if (typeof window.matchMedia !== "function") return () => {};
      const query = window.matchMedia(STACKED);
      query.addEventListener?.("change", notify);
      return () => query.removeEventListener?.("change", notify);
    },
    () => typeof window.matchMedia === "function" && window.matchMedia(STACKED).matches,
  );
}

/** 狭い画面で、拡大縮小のボタンが隠す四角(画面のpx)。map.css の `.jg-zoom` と対。 */
export function zoomButtonsBox(size: Size, card: boolean): Bounds {
  const h = 3 * 44 + 8;
  // `mapInsets` は背の低い画面で余白を縮めるが、ボタンの位置は縮まない。
  const bottom = (card ? size.h * SHEET_RATIO : 0) + 72;
  return { x: size.w - 60, y: size.h - bottom - h, w: 60, h };
}

export function mapInsets(size: Size, frame: "full" | "inline", card: boolean, stacked = false): Insets {
  if (stacked && frame === "full") return { top: 72, right: 20, bottom: 24, left: 20 };
  const wide = size.w >= WIDE_MIN;
  const insets = frame === "full"
    ? wide
      // 幅が足りないと、下の操作の列が2段になって高くなる。
      ? { top: 128, right: 72, bottom: card && size.w < 1200 ? 236 : 156, left: card ? 432 : 28 }
      : { top: 132, right: 20, bottom: (card ? size.h * SHEET_RATIO : 0) + 72, left: 20 }
    : wide
      // 文書の中の図は、列が並ぶので幅を使い切る(操作の列は図の下の隅にある)。
      ? { top: 72, right: 12, bottom: 80, left: card ? 392 : 12 }
      // カードが無い間は、件数と断りが操作の列の下に出る。
      : { top: 68, right: 20, bottom: card ? size.h * SHEET_RATIO + 72 : 180, left: 20 };
  // 背が低いと、余白だけで器を使い切り、図が点のように縮む。
  const room = size.h * (1 - MIN_OPEN_RATIO);
  const shrink = Math.min(1, room / (insets.top + insets.bottom));
  return shrink === 1 ? insets : { ...insets, top: insets.top * shrink, bottom: insets.bottom * shrink };
}
