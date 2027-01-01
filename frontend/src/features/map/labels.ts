// 図の上の名前の置き方(裁定B136)。地図と同じく、大事なものから順に置き、
// 重なる名前は出さない。拡大すると場所が空くので、出る名前が増える。
//
// 出していない名前があることは画面で言う(裁定B82・B114)。全部の名前は
// 一覧と「すべての関係を表で」にある。

import type { Bounds } from "./camera";

export type LabelSide = "right" | "left" | "below" | "above";

export interface LabelRequest {
  readonly id: string;
  readonly text: string;
  /** 図の座標での点の中心。 */
  readonly x: number;
  readonly y: number;
  /** 画面のpxでの、点の半径。 */
  readonly r: number;
  readonly fontSize: number;
  /** 大きいほど先に置く。 */
  readonly priority: number;
  /** 試す向きの順。先頭が望ましい向き。 */
  readonly sides?: readonly LabelSide[];
  /** 点に重なっても置く。土地の名前のように、必ず読めてほしいもの。 */
  readonly overDots?: boolean;
  /** 点を避けると置けないときは、点に重ねてでも置く(図の中心の名前)。 */
  readonly must?: boolean;
  /** この円(中心は図の座標、半径は画面のpx)からはみ出すなら置かない。 */
  readonly within?: LabelCircle;
  /** この円(単位は within と同じ)に少しでもかかるなら置かない。 */
  readonly avoid?: readonly LabelCircle[];
}

export interface LabelCircle {
  readonly x: number;
  readonly y: number;
  readonly r: number;
}

export interface PlacedLabel {
  readonly id: string;
  readonly side: LabelSide;
}

interface Box {
  readonly x0: number;
  readonly y0: number;
  readonly x1: number;
  readonly y1: number;
}

const GAP = 5;
const DEFAULT_SIDES: readonly LabelSide[] = ["right", "left", "below", "above"];

/** 文字列の幅の見積もり(px)。和文は1文字1em、半角は0.56em。 */
export function estimateTextWidth(text: string, fontSize: number): number {
  let em = 0;
  for (const ch of text) em += (ch.codePointAt(0) ?? 0) < 0x2000 ? 0.56 : 1;
  return em * fontSize;
}

function boxFor(sx: number, sy: number, req: LabelRequest, side: LabelSide): Box {
  const w = estimateTextWidth(req.text, req.fontSize);
  const h = req.fontSize * 1.3;
  switch (side) {
    case "right":
      return { x0: sx + req.r + GAP, y0: sy - h / 2, x1: sx + req.r + GAP + w, y1: sy + h / 2 };
    case "left":
      return { x0: sx - req.r - GAP - w, y0: sy - h / 2, x1: sx - req.r - GAP, y1: sy + h / 2 };
    case "below":
      return { x0: sx - w / 2, y0: sy + req.r + GAP - 2, x1: sx + w / 2, y1: sy + req.r + GAP - 2 + h };
    case "above":
      return { x0: sx - w / 2, y0: sy - req.r - GAP + 2 - h, x1: sx + w / 2, y1: sy - req.r - GAP + 2 };
  }
}

function isWithin(box: Box, k: number, circle: LabelCircle): boolean {
  const cx = circle.x * k;
  const cy = circle.y * k;
  return [box.x0, box.x1].every((x) => [box.y0, box.y1].every((y) => Math.hypot(x - cx, y - cy) <= circle.r));
}

function touches(box: Box, k: number, circle: LabelCircle): boolean {
  const cx = circle.x * k;
  const cy = circle.y * k;
  const dx = Math.max(box.x0 - cx, 0, cx - box.x1);
  const dy = Math.max(box.y0 - cy, 0, cy - box.y1);
  return Math.hypot(dx, dy) < circle.r;
}

function overlaps(a: Box, b: Box): boolean {
  return a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
}

/** 名前を置いてよい左右の端と、上に浮かぶ部品が隠す四角(どちらも図の座標)。 */
export interface VisibleArea {
  readonly left: number;
  readonly right: number;
  readonly covered?: Bounds;
}

function isVisible(box: Box, k: number, area: VisibleArea): boolean {
  if (box.x0 < area.left * k || box.x1 > area.right * k) return false;
  const c = area.covered;
  return !c || !overlaps(box, { x0: c.x * k, y0: c.y * k, x1: (c.x + c.w) * k, y1: (c.y + c.h) * k });
}

/** 点そのもの(名前で隠さない)。 */
export interface LabelObstacle {
  readonly id: string;
  readonly x: number;
  readonly y: number;
  readonly r: number;
}

export function placeLabels(
  requests: readonly LabelRequest[],
  obstacles: readonly LabelObstacle[],
  k: number,
  /** 見えている範囲。外へ出る名前は、ほかの向きを試し、無ければ置かない。 */
  visible?: VisibleArea,
): ReadonlyMap<string, PlacedLabel> {
  const taken: { id: string; box: Box; dot?: boolean }[] = obstacles.map((o) => ({
    id: o.id,
    dot: true,
    box: { x0: o.x * k - o.r, y0: o.y * k - o.r, x1: o.x * k + o.r, y1: o.y * k + o.r },
  }));
  const placed = new Map<string, PlacedLabel>();
  const ordered = [...requests].sort((a, b) => b.priority - a.priority || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  for (const req of ordered) {
    const sides = req.sides ?? DEFAULT_SIDES;
    // 2巡目は、点に重ねても、端を越えても置く物だけ。
    for (const [i, side] of [...sides, ...(req.must ? sides : [])].entries()) {
      const overDots = req.overDots || i >= sides.length;
      const box = boxFor(req.x * k, req.y * k, req, side);
      if (i < sides.length && visible && !isVisible(box, k, visible)) continue;
      if (req.within && !isWithin(box, k, req.within)) continue;
      if (req.avoid?.some((c) => touches(box, k, c))) continue;
      if (taken.some((t) => t.id !== req.id && !(overDots && t.dot) && overlaps(t.box, box))) continue;
      placed.set(req.id, { id: req.id, side });
      taken.push({ id: `${req.id}#label`, box });
      break;
    }
  }
  return placed;
}

/** SVGの `<text>` に渡す位置(点の中心が原点、画面のpx)。 */
export function labelAnchor(side: LabelSide, r: number, fontSize: number): {
  readonly x: number;
  readonly y: number;
  readonly textAnchor: "start" | "middle" | "end";
} {
  switch (side) {
    case "right":
      return { x: r + GAP, y: fontSize * 0.36, textAnchor: "start" };
    case "left":
      return { x: -r - GAP, y: fontSize * 0.36, textAnchor: "end" };
    case "below":
      return { x: 0, y: r + GAP - 2 + fontSize, textAnchor: "middle" };
    case "above":
      return { x: 0, y: -r - GAP, textAnchor: "middle" };
  }
}

export function shorten(text: string, maxChars: number): string {
  const chars = [...text];
  return chars.length <= maxChars ? text : `${chars.slice(0, maxChars - 1).join("")}…`;
}

/** 省いた名前に残す、共通の書き出しの長さ。 */
const HEAD_CHARS = 4;

/**
 * 名前をまとめて短くする。短くすると同じになる名前は、違いが始まる所から
 * 見せる(「地方公共団体情報システ…」が並ぶと、どれがどれか分からない)。
 * 名前そのものが同じなら、違いは無いのでそのまま短くする。
 */
export function shortenDistinct(texts: readonly string[], maxChars: number): readonly string[] {
  const groups = new Map<string, Set<string>>();
  for (const t of texts) {
    const s = shorten(t, maxChars);
    groups.set(s, (groups.get(s) ?? new Set()).add(t));
  }
  return texts.map((t) => {
    const short = shorten(t, maxChars);
    const same = [...groups.get(short)!].map((s) => [...s]);
    if (same.length === 1) return short;
    const chars = [...t];
    let common = 0;
    while (common < chars.length && same.every((s) => s[common] === chars[common])) common++;
    const room = maxChars - HEAD_CHARS - 1;
    // 違いの始まりが終わり際なら、終わりの側をそろえて見せる。
    let from = Math.max(HEAD_CHARS, Math.min(common, chars.length - room));
    // 送り仮名や助詞の途中から始めない(「…う経過措置」とは読めない)。
    while (from < Math.min(common, chars.length - 1) && /[ぁ-ん]/.test(chars[from]!)) from++;
    return `${chars.slice(0, HEAD_CHARS).join("")}…${shorten(chars.slice(from).join(""), room)}`;
  });
}
