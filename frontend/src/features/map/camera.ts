// 図の「視点」の計算(裁定B136)。DOMには触らない純関数だけを置く。
//
// 視点は「どこを中心に、何倍で見るか」で持つ。viewBox(左上と幅高さ)で持つと、
// 器の大きさが変わるたびに縦横比を直す必要があり、そこで絵が跳ねる。

export interface Size {
  readonly w: number;
  readonly h: number;
}

/** 図の座標で見た中心と、1座標あたりの画面のpx。 */
export interface Camera {
  readonly cx: number;
  readonly cy: number;
  readonly k: number;
}

export interface Bounds {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

/** 図の上に浮かぶ部品(検索欄・カード・操作)が隠す幅(画面のpx)。 */
export interface Insets {
  readonly top: number;
  readonly right: number;
  readonly bottom: number;
  readonly left: number;
}

export const NO_INSETS: Insets = { top: 0, right: 0, bottom: 0, left: 0 };

export function clamp(v: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, v));
}

/** 隠れていない場所の中心(画面のpx。器の左上が原点)。 */
export function openCenter(size: Size, insets: Insets): { x: number; y: number } {
  return {
    x: insets.left + Math.max(0, size.w - insets.left - insets.right) / 2,
    y: insets.top + Math.max(0, size.h - insets.top - insets.bottom) / 2,
  };
}

/** `point`(図の座標)が、隠れていない場所の中心に来る視点。 */
export function cameraAt(
  point: { readonly x: number; readonly y: number },
  k: number,
  size: Size,
  insets: Insets = NO_INSETS,
): Camera {
  const open = openCenter(size, insets);
  return {
    cx: point.x - (open.x - size.w / 2) / k,
    cy: point.y - (open.y - size.h / 2) / k,
    k,
  };
}

/** 全体が、隠れていない場所に収まる視点。 */
export function cameraToFit(
  bounds: Bounds,
  size: Size,
  insets: Insets = NO_INSETS,
  maxK = 1,
): Camera {
  const openW = Math.max(40, size.w - insets.left - insets.right);
  const openH = Math.max(40, size.h - insets.top - insets.bottom);
  const k = Math.min(openW / Math.max(bounds.w, 1), openH / Math.max(bounds.h, 1), maxK);
  return cameraAt({ x: bounds.x + bounds.w / 2, y: bounds.y + bounds.h / 2 }, k, size, insets);
}

/**
 * 幅だけを合わせる視点(縮小だけ。拡大はしない)。
 *
 * カードの配置で全体を収めると、縦に25枚並ぶ実データで0.5倍まで縮み、
 * 文字が読めなくなる(裁定B106で実測)。縦に長いときは上端から見せる。
 */
export function cameraToFitWidth(bounds: Bounds, size: Size, insets: Insets = NO_INSETS): Camera {
  const openW = Math.max(40, size.w - insets.left - insets.right);
  const openH = Math.max(40, size.h - insets.top - insets.bottom);
  const k = Math.min(openW / Math.max(bounds.w, 1), 1);
  const centered = cameraAt({ x: bounds.x + bounds.w / 2, y: bounds.y + bounds.h / 2 }, k, size, insets);
  if (bounds.h * k <= openH) return centered;
  return { ...centered, cy: bounds.y + (size.h / 2 - insets.top) / k };
}

export function viewBoxOf(camera: Camera, size: Size): Bounds {
  const w = size.w / camera.k;
  const h = size.h / camera.k;
  return { x: camera.cx - w / 2, y: camera.cy - h / 2, w, h };
}

/** 画面の1点(器の左上が原点)を動かさずに、倍率だけを変える。 */
export function zoomAround(
  camera: Camera,
  factor: number,
  at: { readonly x: number; readonly y: number },
  size: Size,
  minK: number,
  maxK: number,
): Camera {
  const k = clamp(camera.k * factor, minK, maxK);
  const wx = camera.cx + (at.x - size.w / 2) / camera.k;
  const wy = camera.cy + (at.y - size.h / 2) / camera.k;
  return { cx: wx - (at.x - size.w / 2) / k, cy: wy - (at.y - size.h / 2) / k, k };
}

/** 点が、隠れていない場所に見えているか。 */
export function isInOpenArea(
  point: { readonly x: number; readonly y: number },
  camera: Camera,
  size: Size,
  insets: Insets = NO_INSETS,
): boolean {
  const sx = (point.x - camera.cx) * camera.k + size.w / 2;
  const sy = (point.y - camera.cy) * camera.k + size.h / 2;
  return sx >= insets.left && sx <= size.w - insets.right && sy >= insets.top && sy <= size.h - insets.bottom;
}

/** 名前の置き直しは倍率のこの刻みでだけ行う(拡大のたびに文字を踊らせない)。 */
const ZOOM_STEP = 0.25;

export function zoomBucket(k: number): number {
  return 2 ** (Math.round(Math.log2(k) / ZOOM_STEP) * ZOOM_STEP);
}
