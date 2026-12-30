// トップの地図の置き方(裁定B136)。
//
// - **陸 = 府省。** 面積は、その府省の記録された事業の件数(`/overview`)に比例する。
//   位置に意味はない。件数だけから決まるので、テーマを変えても動かない
// - **場所 = 名前がテーマに一致した事業・法令。** `/neighborhood` の辺だけを使って
//   置く。1つの府省とだけ直接つながる物はその陸の中、2つ以上なら海の上。
//   陸に入りきらない物は岸のすぐ外に置き、線でつなぐ。地図に無い機関との
//   つながりは、置く場所の判断に数えない
//
// **すでに置いた物を動かさない。** つながりは1件ずつ届くので、届くたびに全体を
// 計算し直すと地図が揺れる。置く場所は、届いた順(検索結果の順)に決めて固定する。
import { forceCollide, forceSimulation, forceX, forceY, type SimulationNodeDatum } from "d3-force";
import type { GraphEdge, NeighborhoodResponse, SearchHit } from "../../api/client";

export interface LandInput {
  readonly id: string;
  readonly idPath: string;
  readonly name: string;
  readonly projectCount: number;
}

export interface Land extends LandInput {
  readonly x: number;
  readonly y: number;
  readonly r: number;
}

export interface Place {
  readonly hit: SearchHit;
  readonly x: number;
  readonly y: number;
  /** 中に置いた陸。海の上に置いた物は null。 */
  readonly landId: string | null;
  /** 直接つながる陸。 */
  readonly landIds: readonly string[];
}

export interface PlaceEdge {
  readonly key: string;
  readonly edge: GraphEdge;
  /** 線を引く相手(陸か、置いた場所)。 */
  readonly otherId: string;
  readonly placeId: string;
}

export interface AtlasBounds {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

const MAX_LAND_R = 150;
/** これより小さいと、押せず名前も付けられない。件数が少ない府省はこの大きさで揃える。 */
export const MIN_LAND_R = 15;
const LAND_GAP = 40;
/** 場所と場所の間隔。 */
const PLACE_STEP = 22;
const GOLDEN = 2.399963;
/** これより大きい陸は、中央に府省名を書く。場所はその周りから置く。 */
export const NAME_INSIDE_R = 46;

function byId(a: { id: string }, b: { id: string }): number {
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
}

function round(n: number): number {
  return Math.round(n * 10) / 10;
}

export function landRadius(projectCount: number, maxCount: number): number {
  if (maxCount <= 0) return MIN_LAND_R;
  return Math.max(MIN_LAND_R, MAX_LAND_R * Math.sqrt(Math.max(0, projectCount) / maxCount));
}

/** この件数に満たない府省は、面積が件数に比例しない(凡例に書く)。 */
export function smallestProportionalCount(lands: readonly LandInput[]): number {
  const maxCount = Math.max(0, ...lands.map((l) => l.projectCount));
  return Math.ceil(maxCount * (MIN_LAND_R / MAX_LAND_R) ** 2);
}

/** 海岸線のうねり(半径に対する割合)。[周期の数, 大きさ] */
const COAST: readonly (readonly [number, number])[] = [[2, 0.05], [3, 0.05], [5, 0.028], [8, 0.014]];
const COAST_POINTS = 96;

/**
 * 島の形。**面積は半径 `r` の円とちょうど同じにする**(件数を表しているので、
 * 形で大きさを変えない)。うねりは id から決まり、同じ府省はいつも同じ形になる。
 */
export function coastPath(id: string, r: number): string {
  let h = 2166136261;
  for (const ch of id) h = Math.imul(h ^ ch.codePointAt(0)!, 16777619) >>> 0;
  const phases = COAST.map((_, i) => (((h >>> (i * 7)) & 127) / 128) * 2 * Math.PI);
  // R = r(1 + Σ a cos) の面積は πr²(1 + Σ a²/2) になるので、その分を割っておく。
  const norm = Math.sqrt(1 + COAST.reduce((s, [, a]) => s + (a * a) / 2, 0));
  const points = Array.from({ length: COAST_POINTS }, (_, i) => {
    const t = (i / COAST_POINTS) * 2 * Math.PI;
    const radius = (r / norm) * (1 + COAST.reduce((s, [m, a], j) => s + a * Math.cos(m * t + phases[j]!), 0));
    return `${(radius * Math.cos(t)).toFixed(2)} ${(radius * Math.sin(t)).toFixed(2)}`;
  });
  return `M${points.join("L")}Z`;
}

/** 府省を置く。同じ入力からは必ず同じ配置になる(乱数を使わない)。 */
export function layoutLands(input: readonly LandInput[]): readonly Land[] {
  if (input.length === 0) return [];
  const maxCount = Math.max(...input.map((m) => m.projectCount));
  // 大きい順に、中央から外へ渦を巻いて置き始める。
  const ordered = [...input].sort((a, b) => b.projectCount - a.projectCount || byId(a, b));
  const sim = ordered.map((m, i): SimulationNodeDatum & { r: number } => ({
    r: landRadius(m.projectCount, maxCount),
    x: 150 * Math.sqrt(i) * Math.cos(i * GOLDEN),
    y: 95 * Math.sqrt(i) * Math.sin(i * GOLDEN),
  }));
  forceSimulation(sim)
    // 横長の画面に合わせて、縦を強く寄せる。
    .force("x", forceX(0).strength(0.05))
    .force("y", forceY(0).strength(0.13))
    .force("collide", forceCollide<(typeof sim)[number]>().radius((d) => d.r * 1.05 + LAND_GAP / 2).strength(1).iterations(4))
    .stop()
    .tick(420);
  return ordered.map((m, i) => ({ ...m, x: round(sim[i]!.x ?? 0), y: round(sim[i]!.y ?? 0), r: round(sim[i]!.r) }));
}

export function atlasBounds(lands: readonly Land[]): AtlasBounds {
  if (lands.length === 0) return { x: -400, y: -300, w: 800, h: 600 };
  const pad = 40;
  const x0 = Math.min(...lands.map((l) => l.x - l.r)) - pad;
  const x1 = Math.max(...lands.map((l) => l.x + l.r)) + pad;
  const y0 = Math.min(...lands.map((l) => l.y - l.r)) - pad;
  const y1 = Math.max(...lands.map((l) => l.y + l.r)) + pad;
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

/** 陸の中の n 番目の場所(ひまわりの種の並び)。中央の府省名は避ける。 */
function slotInLand(land: Land, from: number): { x: number; y: number; next: number } {
  const named = land.r >= NAME_INSIDE_R;
  // 名前の大きさは画面で決まるので、全体を見る倍率でも重ならない広さを空ける。
  const halfW = [...land.name].length * 13 + 12;
  for (let n = from; ; n += 1) {
    const radius = PLACE_STEP * 0.98 * Math.sqrt(n + 0.15);
    const angle = n * GOLDEN + 0.6;
    const dx = radius * Math.cos(angle);
    const dy = radius * Math.sin(angle);
    if (named && Math.abs(dx) < halfW && Math.abs(dy) < 24 && radius < land.r) continue;
    return { x: land.x + dx, y: land.y + dy, next: n + 1 };
  }
}

/** 小さい島は、すぐ下に名前が付く。そこには場所を置かない。 */
function isUnderName(land: Land, x: number, y: number): boolean {
  if (land.r >= NAME_INSIDE_R) return false;
  const dy = y - (land.y + land.r);
  return dy > -4 && dy < 36 && Math.abs(x - land.x) < [...land.name].length * 8 + 14;
}

export interface AtlasLayout {
  readonly places: readonly Place[];
  readonly edges: readonly PlaceEdge[];
  /** つながりを取得したが、地図の陸にも場所にもつながらなかった物。 */
  readonly unplaced: readonly SearchHit[];
}

/**
 * 届いたつながりから場所を置く。`neighborhoods` は `hits` と同じ順で、
 * まだ届いていない物は `undefined`、取得できなかった物は `null`。
 */
export function layoutPlaces(
  lands: readonly Land[],
  hits: readonly SearchHit[],
  neighborhoods: readonly (NeighborhoodResponse | null | undefined)[],
): AtlasLayout {
  const landById = new Map(lands.map((l) => [l.id, l]));
  const hitIds = new Set(hits.map((h) => h.id));
  const placed = new Map<string, Place>();
  const usedInLand = new Map<string, number>();
  const edges = new Map<string, PlaceEdge>();
  let waiting: { hit: SearchHit; edges: readonly GraphEdge[] }[] = [];

  const isFree = (x: number, y: number): boolean =>
    lands.every((l) => Math.hypot(l.x - x, l.y - y) > l.r * 1.06 + 11 && !isUnderName(l, x, y)) &&
    [...placed.values()].every((p) => Math.hypot(p.x - x, p.y - y) > PLACE_STEP);
  const freeNear = (x: number, y: number): { x: number; y: number } => {
    for (let i = 0; i < 900; i += 1) {
      const r = 7 * Math.sqrt(i);
      const cx = x + r * Math.cos(i * GOLDEN);
      const cy = y + r * Math.sin(i * GOLDEN);
      if (isFree(cx, cy)) return { x: cx, y: cy };
    }
    return { x, y };
  };

  const tryPlace = (hit: SearchHit, own: readonly GraphEdge[]): boolean => {
    const others = own.map((e) => (e.source === hit.id ? e.target : e.source));
    const landIds = [...new Set(others.filter((id) => landById.has(id)))].sort();
    const near = others.map((id) => placed.get(id)).filter((p): p is Place => p !== undefined);
    if (landIds.length === 0 && near.length === 0) return false;
    let spot: { x: number; y: number };
    let landId: string | null = null;
    if (landIds.length === 1) {
      const land = landById.get(landIds[0]!)!;
      const slot = slotInLand(land, usedInLand.get(land.id) ?? 0);
      const distance = Math.hypot(slot.x - land.x, slot.y - land.y);
      // 陸に入りきらなくなったら、岸のすぐ外に置く。
      if (distance > Math.max(land.r * 0.86 - 4, 8)) spot = freeNear(slot.x, slot.y);
      else {
        spot = slot;
        landId = land.id;
        usedInLand.set(land.id, slot.next);
      }
    } else {
      const around = landIds.length > 0 ? landIds.map((id) => landById.get(id)!) : near;
      spot = freeNear(
        around.reduce((s, p) => s + p.x, 0) / around.length,
        around.reduce((s, p) => s + p.y, 0) / around.length,
      );
    }
    placed.set(hit.id, { hit, x: round(spot.x), y: round(spot.y), landId, landIds });
    return true;
  };

  hits.forEach((hit, i) => {
    if (landById.has(hit.id)) return; // 府省そのものは陸として描いてある
    const n = neighborhoods[i];
    if (!n) return;
    const own = n.edges.filter((e) => e.source === hit.id || e.target === hit.id);
    if (!tryPlace(hit, own)) waiting.push({ hit, edges: own });
    // つながる相手が後から置かれたら、待っていた物も置ける。
    for (let changed = true; changed; ) {
      changed = false;
      const rest: typeof waiting = [];
      for (const w of waiting) {
        if (tryPlace(w.hit, w.edges)) changed = true;
        else rest.push(w);
      }
      waiting = rest;
    }
  });

  hits.forEach((hit, i) => {
    if (!placed.has(hit.id)) return;
    for (const e of neighborhoods[i]?.edges ?? []) {
      if (e.source !== hit.id && e.target !== hit.id) continue;
      const otherId = e.source === hit.id ? e.target : e.source;
      if (!landById.has(otherId) && !(hitIds.has(otherId) && placed.has(otherId))) continue;
      const key = `${e.source} ${e.predicate} ${e.target} ${e.graph}`;
      if (!edges.has(key)) edges.set(key, { key, edge: e, otherId, placeId: hit.id });
    }
  });

  return { places: [...placed.values()], edges: [...edges.values()], unplaced: waiting.map((w) => w.hit) };
}
