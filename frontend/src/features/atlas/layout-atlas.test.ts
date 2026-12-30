import { describe, expect, it } from "vitest";
import type { GraphEdge, NeighborhoodResponse, SearchHit } from "../../api/client";
import { coastPath, landRadius, layoutLands, layoutPlaces, MIN_LAND_R, smallestProportionalCount, type LandInput } from "./layout-atlas";

const COUNTS = [1176, 753, 534, 490, 454, 420, 321, 278, 257, 257, 232, 162, 112, 62, 58, 53, 49, 43, 39, 28, 10, 5, 1];
const INPUT: LandInput[] = COUNTS.map((projectCount, i) => ({ id: `m${i}`, idPath: `org/${i}`, name: `府省${i}`, projectCount }));
const lands = layoutLands(INPUT);
const at = (id: string) => lands.find((l) => l.id === id)!;

const hit = (id: string): SearchHit => ({ id, id_path: id, type: "Law", label: id }) as SearchHit;
const nbhd = (id: string, others: readonly string[]): NeighborhoodResponse =>
  ({ edges: others.map((o): GraphEdge => ({ source: id, target: o, predicate: "jurisdiction", graph: "g" })) }) as unknown as NeighborhoodResponse;

describe("府省の島", () => {
  it("面積は件数に比例し、少なすぎる府省だけ同じ大きさにする", () => {
    expect(landRadius(400, 1600) / landRadius(1600, 1600)).toBeCloseTo(0.5);
    expect(landRadius(0, 1600)).toBe(MIN_LAND_R);
    // 凡例に書く「この件数に満たない」は、実際に切り替わる境目と一致する。
    const limit = smallestProportionalCount(INPUT);
    expect(landRadius(limit - 1, 1176)).toBe(MIN_LAND_R);
    expect(landRadius(limit, 1176)).toBeGreaterThan(MIN_LAND_R);
  });

  it("島の形を変えても、面積は同じ半径の円と変わらない", () => {
    for (const { id } of INPUT) {
      const p = coastPath(id, 100).slice(1, -1).split("L").map((s) => s.split(" ").map(Number) as [number, number]);
      const area = Math.abs(p.reduce((s, [x, y], i) => { const [nx, ny] = p[(i + 1) % p.length]!; return s + x * ny - nx * y; }, 0)) / 2;
      expect(area / (Math.PI * 100 * 100)).toBeCloseTo(1, 1);
      expect(Math.abs(area / (Math.PI * 100 * 100) - 1)).toBeLessThan(0.005);
    }
  });

  it("島は重ならず、渡す順番が違っても同じ場所に置く", () => {
    for (const a of lands) for (const b of lands) {
      if (a.id < b.id) expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(a.r + b.r);
    }
    expect(layoutLands([...INPUT].reverse())).toEqual(lands);
  });
});

describe("場所の置き方", () => {
  it("1つの府省とだけつながる物は島の中、2つ以上なら海、つながらない物は置かない", () => {
    const { places, edges, unplaced } = layoutPlaces(lands, [hit("a"), hit("b"), hit("c")], [nbhd("a", ["m0"]), nbhd("b", ["m0", "m1"]), nbhd("c", ["x"])]);
    const [a, b] = places;
    expect(a!.landId).toBe("m0");
    expect(Math.hypot(a!.x - at("m0").x, a!.y - at("m0").y)).toBeLessThan(at("m0").r);
    expect(b!.landId).toBeNull();
    for (const l of lands) expect(Math.hypot(b!.x - l.x, b!.y - l.y)).toBeGreaterThan(l.r);
    expect(unplaced.map((h) => h.id)).toEqual(["c"]);
    // 線は API の辺だけ。地図に無い相手(x)への線は引かない。
    expect(edges.map((e) => [e.placeId, e.otherId])).toEqual([["a", "m0"], ["b", "m0"], ["b", "m1"]]);
  });

  it("続きが届いても、置いた場所を動かさない", () => {
    const hits = Array.from({ length: 60 }, (_, i) => hit(`h${i}`));
    const all = hits.map((h, i) => nbhd(h.id, i % 3 ? ["m1"] : ["m1", "m2"]));
    const part = layoutPlaces(lands, hits, all.map((n, i) => (i < 20 ? n : undefined)));
    const full = layoutPlaces(lands, hits, all);
    expect(part.places).toHaveLength(20);
    expect(full.places.slice(0, 20)).toEqual(part.places);
    // 点どうしも重ならない。
    for (const p of full.places) for (const q of full.places) {
      if (p !== q) expect(Math.hypot(p.x - q.x, p.y - q.y)).toBeGreaterThan(12);
    }
  });

  it("府省と直接つながらない物は、つながる相手が置かれてから、その近くに置く", () => {
    const { places } = layoutPlaces(lands, [hit("late"), hit("a")], [nbhd("late", ["a"]), nbhd("a", ["m0"])]);
    expect(places.map((p) => p.hit.id)).toEqual(["a", "late"]);
  });

  it("取得に失敗した物を「つながりが無い」に数えない", () => {
    expect(layoutPlaces(lands, [hit("a")], [null]).unplaced).toHaveLength(0);
  });
});
