// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cameraAt, cameraToFit, isInOpenArea, NO_INSETS, viewBoxOf, zoomAround } from "./camera";
import { MapCard } from "./MapParts";
import { mapInsets } from "./insets";
import { placeLabels, shortenDistinct, type LabelRequest } from "./labels";
import { useMapCamera } from "./useMapCamera";

afterEach(cleanup);
const SIZE = { w: 1440, h: 868 };

describe("視点", () => {
  it("中央に置いた点は、カードや操作の列に隠れない", () => {
    const insets = mapInsets(SIZE, "full", true);
    const camera = cameraAt({ x: 500, y: 200 }, 1, SIZE, insets);
    expect(isInOpenArea({ x: 500, y: 200 }, camera, SIZE, insets)).toBe(true);
    const box = viewBoxOf(camera, SIZE);
    expect(500 - box.x).toBeCloseTo((insets.left + (SIZE.w - insets.right)) / 2);
  });

  it("全体を入れても、読める大きさより拡大しない", () => {
    expect(cameraToFit({ x: 0, y: 0, w: 10, h: 10 }, SIZE, NO_INSETS, 1.5).k).toBe(1.5);
  });

  it("拡大の中心にした点は、画面の同じ場所に残る", () => {
    const camera = { cx: 0, cy: 0, k: 1 };
    const next = zoomAround(camera, 2, { x: 100, y: 50 }, SIZE, 0.1, 10);
    const world = (c: typeof camera) => ({ x: viewBoxOf(c, SIZE).x + 100 / c.k, y: viewBoxOf(c, SIZE).y + 50 / c.k });
    expect(world(next).x).toBeCloseTo(world(camera).x);
    expect(world(next).y).toBeCloseTo(world(camera).y);
  });
});

describe("名前の配置", () => {
  const label = (id: string, x: number, priority: number, extra: Partial<LabelRequest> = {}): LabelRequest =>
    ({ id, text: "あいうえおかきくけこ", x, y: 0, r: 6, fontSize: 12, priority, sides: ["right"], ...extra });

  it("重なるときは大事なほうを残し、拡大すると両方出る", () => {
    const both = [label("minor", 40, 1), label("major", 0, 9)];
    expect([...placeLabels(both, [], 1).keys()]).toEqual(["major"]);
    expect(placeLabels(both, [], 5).size).toBe(2);
  });

  it("名前で点を隠さない。土地の名前だけは点の上にも置く", () => {
    const dot = { id: "dot", x: 60, y: 0, r: 6 };
    expect(placeLabels([label("a", 0, 1)], [dot], 1).size).toBe(0);
    expect(placeLabels([label("a", 0, 1, { overDots: true })], [dot], 1).size).toBe(1);
    expect(placeLabels([label("a", 0, 1, { must: true })], [dot], 1).size).toBe(1);
  });

  it("海にある物の名前を、近くの島に載せない", () => {
    const land = [{ x: 60, y: 0, r: 30 }];
    expect(placeLabels([label("a", 0, 1, { avoid: land })], [], 1).size).toBe(0);
    expect(placeLabels([label("a", 0, 1, { avoid: land, sides: ["right", "left"] })], [], 1).get("a")?.side).toBe("left");
  });

  it("画面の端で切れる名前と、上に浮かぶ部品に隠れる名前は、別の向きにするか、出さない", () => {
    const edge = { left: -200, right: 60 };
    expect(placeLabels([label("a", 0, 1)], [], 1, edge).size).toBe(0);
    expect(placeLabels([label("a", 0, 1, { sides: ["right", "left"] })], [], 1, edge).get("a")?.side).toBe("left");
    expect(placeLabels([label("a", 0, 1, { must: true })], [], 1, edge).size).toBe(1);
    const covered = { left: -500, right: 500, covered: { x: 40, y: -20, w: 50, h: 40 } };
    expect(placeLabels([label("a", 0, 1)], [], 1, covered).size).toBe(0);
    expect(placeLabels([label("a", 0, 1, { sides: ["right", "left"] })], [], 1, covered).get("a")?.side).toBe("left");
  });

  it("島の中に収まらない名前は出さない", () => {
    expect(placeLabels([label("a", 0, 1, { within: { x: 0, y: 0, r: 60 } })], [], 1).size).toBe(0);
    expect(placeLabels([label("a", 0, 1, { within: { x: 0, y: 0, r: 200 } })], [], 1).size).toBe(1);
  });
});

describe("短い名前", () => {
  it("短くすると同じになる名前は、違う所を見せる", () => {
    const names = shortenDistinct(["地方公共団体の事務を定める法律", "地方公共団体の事務を定める政令", "環境基本法"], 10);
    expect(new Set(names).size).toBe(3);
    expect(names[0]).toMatch(/法律$/);
    expect(names[2]).toBe("環境基本法");
    for (const n of names) expect([...n].length).toBeLessThanOrEqual(10);
  });

  it("まったく同じ名前は、違うように見せない", () => {
    expect(shortenDistinct(["あいうえおかきく", "あいうえおかきく"], 6)).toEqual(["あいうえお…", "あいうえお…"]);
  });
});

describe("ホイールと指(裁定B136)", () => {
  function Harness({ wheel }: { wheel: "zoom" | "modifier" }) {
    const map = useMapCamera({ home: () => ({ cx: 0, cy: 0, k: 1 }), wheel, minK: 0.1, maxK: 10 });
    return <svg ref={map.ref} data-testid="map" data-k={map.camera.k} {...map.handlers} />;
  }
  const k = () => Number(screen.getByTestId("map").getAttribute("data-k"));
  /** 既定の動き(ページを送る)を止めたら false が返る。 */
  const turn = (init: WheelEventInit) => fireEvent.wheel(screen.getByTestId("map"), { deltaY: -100, ...init });

  it("画面いっぱいの図では、ホイールで拡大する", () => {
    render(<Harness wheel="zoom" />);
    expect(turn({})).toBe(false);
    expect(k()).toBeGreaterThan(1);
  });

  it("下に文書が続く図では、素のホイールをページに残し、Ctrlと一緒のときだけ拡大する", () => {
    render(<Harness wheel="modifier" />);
    expect(turn({})).toBe(true);
    expect(k()).toBe(1);
    expect(turn({ ctrlKey: true })).toBe(false);
    expect(k()).toBeGreaterThan(1);
  });

  it("戻る(Alt+←)とページの拡大(Ctrl・⌘)を、図が奪わない", () => {
    render(<Harness wheel="zoom" />);
    const svg = screen.getByTestId("map");
    expect(fireEvent.keyDown(svg, { key: "ArrowLeft", altKey: true })).toBe(true);
    expect(fireEvent.keyDown(svg, { key: "-", ctrlKey: true })).toBe(true);
    expect(fireEvent.keyDown(svg, { key: "ArrowLeft" })).toBe(false);
  });
});

describe("寄っている途中で押したとき(裁定B142)", () => {
  function Flying() {
    const map = useMapCamera({ home: () => ({ cx: 0, cy: 0, k: 1 }), wheel: "zoom", minK: 0.1, maxK: 10 });
    return <><svg ref={map.ref} data-testid="map" data-x={map.camera.cx} {...map.handlers} /><button onClick={() => map.flyTo({ cx: 500, cy: 0, k: 1 })}>寄る</button></>;
  }
  const x = () => Number(screen.getByTestId("map").getAttribute("data-x"));
  const pause = () => act(() => new Promise<void>((done) => { setTimeout(done, 60); }));
  const press = { pointerId: 1, pointerType: "mouse", button: 0, clientX: 10, clientY: 10 };

  it("押している間は止まり、引かずに離したら行き先まで動く", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    // jsdom が渡す時刻は、performance.now() と起点が違う。
    vi.stubGlobal("requestAnimationFrame", (step: FrameRequestCallback) => setTimeout(() => act(() => step(performance.now())), 16));
    vi.stubGlobal("cancelAnimationFrame", clearTimeout);
    try {
      render(<Flying />);
      fireEvent.click(screen.getByRole("button", { name: "寄る" }));
      await pause();
      fireEvent.pointerDown(screen.getByTestId("map"), press);
      const held = x();
      expect(held).toBeGreaterThan(0);
      expect(held).toBeLessThan(500);
      await pause();
      expect(x()).toBe(held);
      fireEvent.pointerUp(screen.getByTestId("map"), press);
      await vi.waitFor(() => expect(x()).toBe(500), { timeout: 2000 });
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("背の低い画面(裁定B136)", () => {
  it("余白で器を使い切らず、図を見せる高さを残す", () => {
    for (const h of [335, 350, 390]) {
      const insets = mapInsets({ w: 844, h }, "full", true);
      expect(h - insets.top - insets.bottom).toBeGreaterThanOrEqual(h * 0.34);
    }
  });
});

describe("横のカード(裁定B136)", () => {
  function Card() {
    const [open, setOpen] = useState(false);
    return (
      <MapCard detail={open ? { key: "a", label: "商品" } : null}>
        {open ? <><h2>商品</h2><button onClick={() => setOpen(false)}>閉じる</button></> : null}
        <div hidden={open}><button onClick={() => setOpen(true)}>行</button></div>
      </MapCard>
    );
  }

  it("一覧の行を押すと詳細の見出しへ、閉じると元の行へフォーカスを移す", () => {
    render(<Card />);
    const row = screen.getByRole("button", { name: "行" });
    act(() => row.focus());
    fireEvent.click(row);
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "商品" }));
    expect(screen.getByRole("status").textContent).toContain("「商品」の詳細");
    const close = screen.getByRole("button", { name: "閉じる" });
    act(() => close.focus());
    fireEvent.click(close);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "行" }));
  });

  it("同じ詳細のまま押したボタンが消えたら、見出しへフォーカスを移す(裁定B142)", () => {
    const card = (button: boolean) => (
      <MapCard detail={{ key: "a", label: "商品" }}><h2>商品</h2>{button ? <button>ここを中心にする</button> : null}</MapCard>
    );
    const { rerender } = render(card(true));
    act(() => screen.getByRole("button", { name: "ここを中心にする" }).focus());
    rerender(card(false));
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "商品" }));
  });

  it("詳細は先頭から見せ、閉じたら一覧の読んでいた場所へ戻す", () => {
    render(<Card />);
    const box = document.querySelector<HTMLElement>(".jg-mapcard__scroll")!;
    box.scrollTop = 240;
    fireEvent.scroll(box);
    fireEvent.click(screen.getByRole("button", { name: "行" }));
    expect(box.scrollTop).toBe(0);
    fireEvent.click(screen.getByRole("button", { name: "閉じる" }));
    expect(box.scrollTop).toBe(240);
  });

  it("狭い画面でも、個人情報の扱いへ1回で行ける(裁定B130)", () => {
    render(<Card />);
    expect(screen.getByRole("link", { name: "個人情報の扱い" }).getAttribute("href")).toBe("#/privacy");
  });
});
