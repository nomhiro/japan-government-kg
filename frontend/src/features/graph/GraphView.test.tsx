// @vitest-environment jsdom
// 「描画された」は「動く」ではない(裁定B93)。ここでは押せるものを実際に
// 押した結果をTesting Libraryで見る——実データのサンプル(厚労省近傍26/25)を
// fetchのモック経由で流し、DOMの状態変化(クラス・件数・要素の出現)を確かめる。
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EntityRef } from "../../api/client";
import { DEFAULT_GRAPH_PARAMS, type GraphParams } from "../../router";
import { GraphView } from "./GraphView";
import { entityMinistry, nbhdMinistry, nbhdProject } from "./test-fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const NBHD = nbhdMinistry();
const DETAIL = entityMinistry();
const CENTER: EntityRef = NBHD.center;

function stubFetch(): void {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string | URL) => {
      const url = String(input);
      if (url.includes("/neighborhood/")) {
        return new Response(JSON.stringify(NBHD), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      if (url.includes("/entity/")) {
        return new Response(JSON.stringify(DETAIL), { status: 200, headers: { "Content-Type": "application/json" } });
      }
      return new Response("not found", { status: 404 });
    }),
  );
}

beforeEach(() => {
  stubFetch();
});

function Harness({
  onParamsChange,
  onRecenter,
}: {
  onParamsChange?: (p: GraphParams) => void;
  onRecenter?: (idPath: string, from: string) => void;
}) {
  const [params, setParams] = useState<GraphParams>(DEFAULT_GRAPH_PARAMS);
  return (
    <GraphView
      center={CENTER}
      params={params}
      onParamsChange={(next) => {
        onParamsChange?.(next);
        setParams(next);
      }}
      onRecenter={(idPath, from) => onRecenter?.(idPath, from)}
    />
  );
}

async function renderReady() {
  render(<Harness />);
  // 近傍応答が来て「厚生労働省」の中心カードが出るまで待つ。
  await screen.findByRole("button", { name: "府省: 厚生労働省" });
}

function parseViewBox(svg: SVGSVGElement): { x: number; y: number; w: number; h: number } {
  const [x = 0, y = 0, w = 0, h = 0] = (svg.getAttribute("viewBox") ?? "")
    .split(/\s+/)
    .map(Number);
  return { x, y, w, h };
}

describe("GraphView(厚労省の実サンプル: 26ノード・25辺)", () => {
  it("型フィルタが図の点と辺を減らし、全関係の表には出典と詳細リンクが残る", async () => {
    await renderReady();
    const user = userEvent.setup();
    await user.click(screen.getByText("探す・絞り込む"));
    await user.click(screen.getByRole("checkbox", { name: "府省（1）" }));
    expect(document.querySelectorAll(".jg-graph-node")).toHaveLength(1);
    expect(document.querySelectorAll(".jg-graph-edge")).toHaveLength(0);
    expect(screen.getByText(/絞り込み後: 1点・0関係/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "すべての関係を表で" }));
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(NBHD.edges.length + 1);
    expect(within(table).getAllByRole("link").some((a) => a.getAttribute("href")?.startsWith("#/entity/"))).toBe(true);
    expect(within(table).getAllByRole("link").some((a) => a.getAttribute("href") === Object.values(NBHD.graphs)[0]!.source)).toBe(true);
  });
  it("線をキーボードで選ぶとその辺のグラフだけの出典を表示する", async () => {
    await renderReady();
    const edge = document.querySelector<SVGGElement>(".jg-graph-edge")!;
    fireEvent.keyDown(edge, { key: "Enter" });
    const source = screen.getByRole("complementary", { name: "関係の出典" });
    expect(within(source).getByRole("link").getAttribute("href")).toBe(Object.values(NBHD.graphs)[0]!.source);
    expect(source.textContent).toContain(NBHD.edges[0]!.graph);
  });
  it("図の名前検索で折り畳みの外にいる点も選択して表示できる", async () => {
    await renderReady();
    const user = userEvent.setup();
    await user.type(screen.getByRole("searchbox", { name: "図の中から探す" }), "院内感染");
    const results = document.querySelector(".jg-graph-find__results") as HTMLElement;
    await user.click(within(results).getByRole("button", { name: /院内感染/ }));
    const node = screen.getByRole("button", { name: /^予算事業: 院内感染/ });
    expect(node.getAttribute("aria-pressed")).toBe("true");
  });
  it("中心と事業のカードが実テキストとして描かれ、状態行が件数を報告する(打ち切りの告知も含む)", async () => {
    await renderReady();
    expect(screen.getByRole("button", { name: "府省: 厚生労働省" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^予算事業: 出産費用情報提供推進等経費/ })).toBeTruthy();
    const status = screen.getByText(/^記録\d+件・つながり/);
    expect(status.textContent).toContain("記録26件・つながり25件");
    expect(status.textContent).toContain("つながりが多いため一部だけを出しています");
  });

  it("「事業」レーンは既定18件までに折り畳まれ、「+7件」が出る。押すと全25件になる", async () => {
    const user = userEvent.setup();
    await renderReady();
    const more = screen.getByRole("button", { name: /残り7件を表示する/ });
    expect(more.textContent).toContain("+7件");
    await user.click(more);
    expect(screen.getByRole("button", { name: /^予算事業: 院内感染地域支援ネットワーク相談事業/ })).toBeTruthy();
  });

  it("点を押すだけで中心が移る。ボタンを押す手間を挟まない(裁定B142)", async () => {
    const onRecenter = vi.fn();
    const user = userEvent.setup();
    render(<Harness onRecenter={onRecenter} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    const project = screen.getByRole("button", { name: /^予算事業: 出産費用情報提供推進等経費/ });
    await user.click(project);
    expect(onRecenter).toHaveBeenCalledWith("budget/2025/18695", "厚生労働省");
    fireEvent.keyDown(project, { key: "Enter" });
    expect(onRecenter).toHaveBeenCalledTimes(2);
  });

  it("図の中から探して選んだ点は、その図の中で詳細が出る", async () => {
    const onRecenter = vi.fn();
    const user = userEvent.setup();
    render(<Harness onRecenter={onRecenter} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    await user.type(screen.getByRole("searchbox", { name: "図の中から探す" }), "出産費用");
    await user.click(within(document.querySelector(".jg-graph-find__results") as HTMLElement).getByRole("button", { name: /出産費用/ }));
    const inspector = screen.getByRole("complementary", { name: "選んだ記録の詳細" });
    expect(within(inspector).getByText("出産費用情報提供推進等経費（2025年度）")).toBeTruthy();
    expect(onRecenter).not.toHaveBeenCalled();
  });

  it("中心の点は、押すたびに詳細を開け閉めする。ダブルクリックでは閉じない", async () => {
    const onParamsChange = vi.fn();
    const last = () => (onParamsChange.mock.calls.at(-1)?.[0] as GraphParams).selected;
    render(<Harness onParamsChange={onParamsChange} />);
    const center = await screen.findByRole("button", { name: "府省: 厚生労働省" });
    fireEvent.click(center, { detail: 1 });
    fireEvent.click(center, { detail: 2 });
    expect(last()).toBe(CENTER.id_path);
    fireEvent.click(center, { detail: 1 });
    expect(last()).toBeUndefined();
  });

  it("中心ノードを選び、Inspectorで型を展開すると、グラフのノード・辺が増え、状態行が更新される", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });

    await user.click(screen.getByRole("button", { name: "府省: 厚生労働省" }));

    const inspector = screen.getByRole("complementary", { name: "選んだ記録の詳細" });
    const expandBtn = await within(inspector).findByRole("button", { name: /予算事業.*50件を図に足す/ });
    await user.click(expandBtn);

    const status = screen.getByText(/^記録\d+件・つながり/);
    expect(status.textContent).toContain("記録51件・つながり50件");
    // 展開後は「追加済み」に変わり、もう一度は押せない。
    const addedBtn = within(inspector).getByRole("button", { name: /追加済み/ });
    expect(addedBtn.getAttribute("aria-disabled")).toBe("true");
    // `disabled` にすると、キーボードで押した人の居場所がページの先頭へ飛ぶ。
    expect(document.activeElement).toBe(addedBtn);
    await user.click(addedBtn);
    expect(status.textContent).toContain("記録51件・つながり50件");
  });

  it("絞り込みの窓は、外側を押すと閉じ、中を押しても閉じない", async () => {
    const user = userEvent.setup();
    const onRecenter = vi.fn();
    const { container } = render(<Harness onRecenter={onRecenter} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    const pop = container.querySelector<HTMLDetailsElement>(".jg-pop")!;
    pop.open = true;
    await user.click(pop.querySelector("input")!);
    expect(pop.open).toBe(true);
    // 閉じるために押した所に点があっても、その点へは移らない。
    const node = screen.getByRole("button", { name: /^予算事業: 中毒情報センター情報基盤整備費/ });
    await user.click(node);
    expect(pop.open).toBe(false);
    expect(onRecenter).not.toHaveBeenCalled();
    await user.click(node);
    expect(onRecenter).toHaveBeenCalledTimes(1);
  });

  it("hoverすると、隔てたノード(隣接しないノード)がis-dimになる", async () => {
    await renderReady();
    const projectA = screen.getByRole("button", { name: /^予算事業: 中毒情報センター情報基盤整備費/ });
    const projectB = screen.getByRole("button", { name: /^予算事業: 出産費用情報提供推進等経費/ });
    fireEvent.mouseEnter(projectA);
    expect(projectB.getAttribute("class")).toContain("is-dim");
    expect(projectA.getAttribute("class")).not.toContain("is-dim");
  });

  it("軸チップを押すと、一致しないノードがis-dimになる(消えない。DOMに残る)", async () => {
    const user = userEvent.setup();
    await renderReady();
    await user.click(screen.getByRole("button", { name: "誰が(主体)" }));
    const project = screen.getByRole("button", { name: /^予算事業: 出産費用情報提供推進等経費/ });
    const ministry = screen.getByRole("button", { name: "府省: 厚生労働省" });
    expect(project.getAttribute("class")).toContain("is-dim");
    expect(ministry.getAttribute("class")).not.toContain("is-dim");
  });

  it("並べ方を「構造」に切り替えるとレーンの見出しが消える。「流れ(レーン)」に戻すと出る", async () => {
    const user = userEvent.setup();
    const { container } = render(<Harness />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    expect(container.querySelectorAll(".jg-graph-lane-title").length).toBeGreaterThan(0);

    await user.click(screen.getByRole("button", { name: "構造" }));
    expect(container.querySelectorAll(".jg-graph-lane-title").length).toBe(0);

    await user.click(screen.getByRole("button", { name: "流れ(レーン)" }));
    expect(container.querySelectorAll(".jg-graph-lane-title").length).toBeGreaterThan(0);
  });

  it("既定の表示は器の幅に合わせ、拡大率は1.0を超えない(カードが読める大きさで描かれる)", async () => {
    const { container } = render(<Harness />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    const svg = container.querySelector("svg.jg-graph-svg") as SVGSVGElement;
    const { w, h } = parseViewBox(svg);

    // **全体を収めない。** 1レーンに25枚のカードが縦に並ぶ実データで全体を収めると
    // 0.5倍程度まで縮み、カードの文字が読めなくなる(実ブラウザで確認した欠陥)。
    // 器(jsdomでは既定の1000x600)と同じ大きさのviewBox = 拡大率1.0 で描く。
    expect(w).toBe(1000);
    expect(h).toBe(600);
  });

  it("ズーム: 「＋」でviewBoxが縮小(拡大表示)。「全体をフィット」は全体を収める(=縦に広がる)", async () => {
    const user = userEvent.setup();
    const { container } = render(<Harness />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    const svg = container.querySelector("svg.jg-graph-svg") as SVGSVGElement;
    const initial = parseViewBox(svg);

    await user.click(screen.getByRole("button", { name: "拡大" }));
    expect(parseViewBox(svg).w).toBeLessThan(initial.w);

    // 「フィット」は既定に戻すのではなく**全体を収める**。この実サンプルは
    // 器より縦に長い(事業25件が1レーンに並ぶ)ので、viewBoxは縦に広がる。
    await user.click(screen.getByRole("button", { name: "全体をフィット" }));
    const fitted = parseViewBox(svg);
    expect(fitted.h).toBeGreaterThan(initial.h);

    // 冪等: もう一度押しても同じ。
    await user.click(screen.getByRole("button", { name: "全体をフィット" }));
    expect(parseViewBox(svg)).toEqual(fitted);
  });

  it("「すべての関係を表で」を押すと、辺と同じ本数の行を持つ表が現れる", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    expect(screen.queryByRole("table")).toBeNull();

    await user.click(screen.getByRole("button", { name: "すべての関係を表で" }));
    const table = screen.getByRole("table");
    // ヘッダ行 + 25辺。
    expect(within(table).getAllByRole("row")).toHaveLength(26);
  });

  it("深さボタンを押すとonParamsChangeにdepthが載る", async () => {
    const onParamsChange = vi.fn();
    const user = userEvent.setup();
    render(<Harness onParamsChange={onParamsChange} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    await user.click(screen.getByRole("button", { name: "深さ2" }));
    expect(onParamsChange).toHaveBeenCalledWith(expect.objectContaining({ depth: 2 }));
  });

  it("「ここを中心にする」を押すとonRecenterが選択中のidPathで呼ばれる", async () => {
    const onRecenter = vi.fn();
    const user = userEvent.setup();
    render(<Harness onRecenter={onRecenter} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    await user.type(screen.getByRole("searchbox", { name: "図の中から探す" }), "出産費用");
    await user.click(within(document.querySelector(".jg-graph-find__results") as HTMLElement).getByRole("button", { name: /出産費用/ }));
    const inspector = screen.getByRole("complementary", { name: "選んだ記録の詳細" });
    await user.click(within(inspector).getByRole("button", { name: "ここを中心にする" }));
    expect(onRecenter).toHaveBeenCalledWith("budget/2025/18695", "厚生労働省");
  });
});

describe("表示名を持たないノード(裁定B108)", () => {
  /**
   * 実サンプル(`neighborhood-ministry.json`)は `described_by` を持たない
   * ——APIに足す前に本番から取った応答なので、この場面だけ合成データを足す
   * (本番の応答を手で書き換えると「実サンプル」でなくなる)。
   *
   * 足すのは**同じ型の名前なしノード2件**。「見分けられること」が要求なので、
   * 1件では検査にならない。
   */
  function nbhdWithNamelessNodes() {
    const base = nbhdMinistry();
    const centerId = base.center.id;
    // 出典グラフは実サンプルの値を使う(架空のグラフ名を作らない)。
    const graph = base.edges[0]?.graph ?? "";
    return {
      ...base,
      nodes: [
        ...base.nodes,
        {
          id: "https://jgkg.norr-tech.com/id/b/annual/2024",
          id_path: "b/annual/2024",
          type: "AnnualBudget",
          label: null,
          described_by: { predicate: "budgetFiscalYear", value: "2024" },
        },
        {
          id: "https://jgkg.norr-tech.com/id/b/annual/2025",
          id_path: "b/annual/2025",
          type: "AnnualBudget",
          label: null,
          described_by: { predicate: "budgetFiscalYear", value: "2025" },
        },
      ],
      edges: [
        ...base.edges,
        {
          source: centerId,
          target: "https://jgkg.norr-tech.com/id/b/annual/2024",
          predicate: "project",
          graph,
        },
        {
          source: centerId,
          target: "https://jgkg.norr-tech.com/id/b/annual/2025",
          predicate: "project",
          graph,
        },
      ],
    };
  }

  function stubFetchWith(nbhd: unknown): void {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL) => {
        const url = String(input);
        if (url.includes("/neighborhood/")) {
          return new Response(JSON.stringify(nbhd), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.includes("/entity/")) {
          return new Response(JSON.stringify(DETAIL), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response("not found", { status: 404 });
      }),
    );
  }

  it("カードに「述語のラベル 値」が出て、同じ「表示名なし」が並ばない", async () => {
    stubFetchWith(nbhdWithNamelessNodes());
    render(<Harness />);
    // SVGのカードは可視テキストと `<title>`(全文)の2箇所に同じ文字列を持つ。
    await screen.findAllByText("予算年度 2024");
    expect(screen.getAllByText("予算年度 2025").length).toBeGreaterThan(0);
    expect(screen.queryByText("(表示名なし)")).toBeNull();
  });

  it("読み上げ用のラベルも同じ1行を使う(型: 値)", async () => {
    stubFetchWith(nbhdWithNamelessNodes());
    render(<Harness />);
    await screen.findAllByText("予算年度 2024");
    expect(
      screen.getByRole("button", { name: "年度ごとの予算と執行: 予算年度 2024" }),
    ).toBeTruthy();
  });

  it("見分けのための属性が無ければ、今までどおり「(表示名なし)」と言う", async () => {
    const nbhd = nbhdWithNamelessNodes();
    const stripped = {
      ...nbhd,
      nodes: nbhd.nodes.map((n) =>
        n.type === "AnnualBudget" ? { ...n, described_by: null } : n,
      ),
    };
    stubFetchWith(stripped);
    render(<Harness />);
    const cards = await screen.findAllByRole("button", { name: /^年度ごとの予算と執行:/ });
    expect(cards.length).toBe(2);
    // 可視テキストと `<title>` の2箇所 × 2ノード。
    expect(screen.getAllByText("(表示名なし)").length).toBe(4);
  });
});

describe("外から与えたグラフ(裁定B109)", () => {
  const A = { id: "https://x/id/a", id_path: "a", type: "BudgetProject", label: "事業A" };
  const B = { id: "https://x/id/b", id_path: "b", type: "Ministry", label: "府省B" };
  const SUPPLIED = {
    raw: {
      nodes: [A, B],
      edges: [{ source: A.id, target: B.id, predicate: "ministry", graph: "g/1" }],
    },
    centerId: A.id,
    fanoutTruncatedIds: new Set<string>(),
    emphasizedIds: new Set([A.id, B.id]),
    nodesTruncated: true,
    edgesTruncated: false,
  };

  function SuppliedHarness() {
    const [params, setParams] = useState<GraphParams>(DEFAULT_GRAPH_PARAMS);
    return (
      <GraphView
        center={A}
        supplied={SUPPLIED}
        showDepth={false}
        params={params}
        onParamsChange={setParams}
        onRecenter={() => {}}
      />
    );
  }

  it("**近傍を取りに行かず**、与えられたノードをそのまま描く", async () => {
    const fetchSpy = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchSpy);
    render(<SuppliedHarness />);
    await screen.findAllByText("事業A");
    expect(screen.getAllByText("府省B").length).toBeGreaterThan(0);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("並べ始めの点も含めて、どの点を押してもその点の図へ移る", async () => {
    stubFetch();
    const onRecenter = vi.fn();
    render(<GraphView center={A} supplied={SUPPLIED} params={DEFAULT_GRAPH_PARAMS} onParamsChange={() => {}} onRecenter={onRecenter} />);
    fireEvent.click(await screen.findByRole("button", { name: "予算事業: 事業A" }));
    expect(onRecenter.mock.calls[0]?.[0]).toBe("a");
  });

  it("強調するノードは中心と同じ扱いで描く", async () => {
    stubFetch();
    render(<SuppliedHarness />);
    await screen.findAllByText("事業A");
    expect(document.querySelectorAll(".jg-graph-node.is-center")).toHaveLength(2);
  });

  it("深さの切り替えを隠し、打ち切りは呼び出し側の申告をそのまま出す", async () => {
    stubFetch();
    render(<SuppliedHarness />);
    await screen.findAllByText("事業A");
    expect(screen.queryByRole("group", { name: "深さ" })).toBeNull();
    // `nodesTruncated: true` を渡したので、状態行が上限に達したことを言う。
    expect(screen.getByText(/上限/)).toBeTruthy();
  });
});

describe("視点と選択(裁定B136)", () => {
  /** URLから読むのと同じく、描くたびに新しい配列を渡す。 */
  function Url({ start, center = CENTER }: { start: Partial<GraphParams>; center?: EntityRef | undefined }) {
    const [params, setParams] = useState<GraphParams>({ ...DEFAULT_GRAPH_PARAMS, ...start });
    return (
      <GraphView
        center={center}
        params={{ ...params, types: params.types ? [...params.types] : undefined }}
        onParamsChange={setParams}
        onRecenter={() => {}}
      />
    );
  }
  const svg = () => document.querySelector<SVGSVGElement>(".jg-graph-svg")!;
  const ministry = () => screen.getByRole("button", { name: "府省: 厚生労働省" });

  it("絞り込んでいる間に点を選んでも、拡大した視点を戻さない", async () => {
    render(<Url start={{ types: ["BudgetProject"] }} />);
    await screen.findByRole("button", { name: /^予算事業: 出産費用情報提供推進等経費/ });
    fireEvent.click(screen.getByRole("button", { name: "拡大" }));
    const zoomed = parseViewBox(svg()).w;
    fireEvent.click(ministry());
    expect(ministry().getAttribute("aria-pressed")).toBe("true");
    expect(parseViewBox(svg()).w).toBeCloseTo(zoomed);
  });

  it("中心を選んでいる間、全部の線に名前を重ねない。中心以外なら、触れる線の名前を出す", async () => {
    const labels = () => document.querySelectorAll(".jg-graph-edge__label").length;
    render(<Url start={{ selected: CENTER.id_path }} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    expect(labels()).toBe(0);
    cleanup();
    render(<Url start={{ selected: "budget/2025/18695" }} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    expect(labels()).toBe(1);
  });

  it("折り畳みを開いても、動かした視点を選んだ点へ引き戻さない", async () => {
    render(<Url start={{ selected: CENTER.id_path }} />);
    const more = await screen.findByRole("button", { name: /残り7件を表示する/ });
    for (let i = 0; i < 8; i += 1) fireEvent.keyDown(svg(), { key: "ArrowDown" });
    const moved = parseViewBox(svg()).y;
    fireEvent.click(more);
    expect(parseViewBox(svg()).y).toBeCloseTo(moved);
  });

  it("詳細が先に届いて図が後から決まっても、「図に足す」で点が増える", async () => {
    const start = { selected: CENTER.id_path };
    const { rerender } = render(<GraphView center={undefined} params={{ ...DEFAULT_GRAPH_PARAMS, ...start }} onParamsChange={() => {}} onRecenter={() => {}} />);
    await new Promise((r) => setTimeout(r, 20));
    rerender(<GraphView center={CENTER} params={{ ...DEFAULT_GRAPH_PARAMS, ...start }} onParamsChange={() => {}} onRecenter={() => {}} />);
    const before = (await screen.findByText(/^記録26件/)).textContent;
    fireEvent.click(screen.getAllByRole("button", { name: /図に足す/ })[0]!);
    expect(screen.getByText(/^記録\d+件・つながり/).textContent).not.toBe(before);
  });

  it("選んだ物が図に無くても、打ち切りの告知を消さない", async () => {
    render(<Url start={{ selected: "budget/none" }} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    expect(document.querySelectorAll(".jg-dock__notes")).toHaveLength(1);
    expect(document.querySelector(".jg-graph-view")!.getAttribute("data-card")).toBe("false");
  });

  it("操作とカードは、数百の点と線より先に Tab で着ける", async () => {
    render(<Url start={{ selected: CENTER.id_path }} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    for (const part of [".jg-mapcard", ".jg-dock", ".jg-zoom"]) {
      expect(document.querySelector(part)!.compareDocumentPosition(svg()) & Node.DOCUMENT_POSITION_FOLLOWING, part).toBeTruthy();
    }
  });

  it("Escape で選択を外せる。線も、もう一度押すと外せる", async () => {
    render(<Url start={{}} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    fireEvent.click(ministry());
    expect(ministry().getAttribute("aria-pressed")).toBe("true");
    fireEvent.keyDown(ministry(), { key: "Escape" });
    expect(ministry().getAttribute("aria-pressed")).toBe("false");
    const edge = document.querySelector(".jg-graph-edge")!;
    fireEvent.keyDown(edge, { key: "Enter" });
    fireEvent.keyDown(edge, { key: "Enter" });
    expect(edge.getAttribute("aria-pressed")).toBe("false");
  });
});

describe("中心を移す間の図(裁定B142)", () => {
  const NEXT = nbhdProject();
  const other: EntityRef = { id: "https://x/id/none", id_path: "org/none", type: "Ministry", label: null, described_by: null };
  /** 厚労省の図は、次の中心(事業)を含むように1点だけ差し替える。 */
  const FIRST = {
    ...NBHD,
    nodes: [...NBHD.nodes, NEXT.center, { ...other, label: "次の図に無い府省" }],
    edges: [...NBHD.edges, { source: NEXT.center.id, target: NBHD.center.id, predicate: "ministry", graph: NBHD.edges[0]!.graph }],
  };
  let arrive: (() => void) | undefined;
  beforeEach(() => {
    arrive = undefined;
    vi.stubGlobal("fetch", vi.fn(async (input: string | URL) => {
      const url = String(input);
      const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
      if (url.includes("/entity/")) return json(DETAIL);
      if (url.includes(CENTER.id_path)) return json(FIRST);
      await new Promise<void>((done) => { arrive = done; });
      return json(NEXT);
    }));
  });
  const view = (center: EntityRef, selected?: string) => (
    <GraphView center={center} params={{ ...DEFAULT_GRAPH_PARAMS, layout: "organic", selected }} onParamsChange={() => {}} onRecenter={() => {}} />
  );

  it("次の図が届くまで、いまの図と打ち切りの告知を残し、届いたら入れ替える", async () => {
    const { rerender } = render(view(CENTER));
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    const svg = document.querySelector(".jg-graph-svg");
    const notice = screen.getByText(/^記録\d+件・つながり/).textContent;
    expect(notice).toContain("一部だけ");
    const count = () => document.querySelectorAll(".jg-graph-node").length;
    const before = count();

    rerender(view(NEXT.center, NEXT.center.id_path));
    expect(screen.getByText(/つながりを取得中/)).toBeTruthy();
    expect(count()).toBe(before);
    expect(screen.getByText(/^記録\d+件・つながり/).textContent).toBe(notice);
    expect(document.querySelector(".jg-graph-svg")).toBe(svg);

    // 消える点を指したままにする。その点は「離れた」と言わずに消える。
    fireEvent.mouseEnter(screen.getByRole("button", { name: "府省: 次の図に無い府省" }));
    expect(document.querySelectorAll(".is-dim").length).toBeGreaterThan(0);
    await vi.waitFor(() => expect(arrive).toBeTruthy());
    arrive!();
    await vi.waitFor(() => expect(count()).toBe(NEXT.nodes.length));
    expect(screen.queryByText(/つながりを取得中/)).toBeNull();
    expect(document.querySelectorAll(".is-dim")).toHaveLength(0);
    // 器ごと作り直さない。作り直すと、押した点からフォーカスが外れる。
    expect(document.querySelector(".jg-graph-svg")).toBe(svg);
  });

  it("押したあと、動かしていないポインタの下に来た点は、指したことにしない", async () => {
    render(view(CENTER));
    const project = await screen.findByRole("button", { name: /^予算事業: 出産費用情報提供推進等経費/ });
    const at = { clientX: 300, clientY: 200 };
    fireEvent.click(project, { ...at, detail: 1 });
    const slidIn = screen.getByRole("button", { name: "府省: 次の図に無い府省" });
    fireEvent.mouseEnter(slidIn, at);
    expect(slidIn.getAttribute("class")).not.toContain("is-hovered");
    fireEvent.mouseMove(slidIn, at);
    expect(slidIn.getAttribute("class")).not.toContain("is-hovered");
    fireEvent.mouseMove(slidIn, { clientX: 301, clientY: 200 });
    expect(slidIn.getAttribute("class")).toContain("is-hovered");
  });

  it("待つ間にポインタが少し動いても、止まったあとに下へ来た点は、指したことにしない", async () => {
    const { rerender } = render(view(CENTER));
    const project = await screen.findByRole("button", { name: /^予算事業: 出産費用情報提供推進等経費/ });
    fireEvent.click(project, { clientX: 300, clientY: 200, detail: 1 });
    rerender(view(NEXT.center, NEXT.center.id_path));
    fireEvent.mouseMove(project, { clientX: 301, clientY: 200 });
    await vi.waitFor(() => expect(arrive).toBeTruthy());
    arrive!();
    await vi.waitFor(() => expect(document.querySelectorAll(".jg-graph-node")).toHaveLength(NEXT.nodes.length));
    fireEvent.mouseEnter(document.querySelectorAll(".jg-graph-node")[3]!, { clientX: 301, clientY: 200 });
    expect(document.querySelectorAll(".is-hovered, .is-dim")).toHaveLength(0);
  });

  it("次の図を待つ間に別の点を押したら、戻る先の名前は、待っていた中心になる", async () => {
    const onRecenter = vi.fn();
    const at = (center: EntityRef) => <GraphView center={center} params={{ ...DEFAULT_GRAPH_PARAMS, layout: "organic" }} onParamsChange={() => {}} onRecenter={onRecenter} />;
    const { rerender } = render(at(CENTER));
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    rerender(at(NEXT.center));
    fireEvent.click(screen.getByRole("button", { name: /^予算事業: 出産費用情報提供推進等経費/ }));
    expect(onRecenter.mock.calls[0]?.[1]).toContain(NEXT.center.label);
  });

  it("「図に足す」で足した点は、別の点を見て戻っても残る", async () => {
    const { rerender } = render(view(CENTER, CENTER.id_path));
    fireEvent.click((await screen.findAllByRole("button", { name: /図に足す/ }))[0]!);
    const count = () => document.querySelectorAll(".jg-graph-node").length;
    const added = count();
    expect(added).toBeGreaterThan(FIRST.nodes.length);
    rerender(view(NEXT.center, NEXT.center.id_path));
    await vi.waitFor(() => expect(arrive).toBeTruthy());
    arrive!();
    await vi.waitFor(() => expect(count()).toBe(NEXT.nodes.length));
    rerender(view(CENTER, CENTER.id_path));
    await vi.waitFor(() => expect(count()).toBe(added));
  });

  it("ダブルクリックの2回目が背景や線に当たっても、開いた詳細を閉じない", async () => {
    const onParamsChange = vi.fn();
    render(<GraphView center={CENTER} params={{ ...DEFAULT_GRAPH_PARAMS, selected: CENTER.id_path }} onParamsChange={onParamsChange} onRecenter={() => {}} />);
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    fireEvent.click(document.querySelector(".jg-graph-svg-bg")!, { detail: 2 });
    fireEvent.click(document.querySelector(".jg-graph-edge")!, { detail: 2 });
    expect(onParamsChange).not.toHaveBeenCalled();
    expect(screen.queryByRole("complementary", { name: "関係の出典" })).toBeNull();
    fireEvent.click(document.querySelector(".jg-graph-svg-bg")!, { detail: 1 });
    expect(onParamsChange).toHaveBeenCalledTimes(1);
  });

  it("中心以外の点を選んだまま深さを変えても、その点が見える所へ寄る", async () => {
    // 器(1000x600)に収まらない、縦に長い配置のいちばん下の点で確かめる。
    const at = (depth: number, selected?: string) => <GraphView center={CENTER} params={{ ...DEFAULT_GRAPH_PARAMS, layout: "graph", depth, selected }} onParamsChange={() => {}} onRecenter={() => {}} />;
    const place = (g: Element) => /translate\(([-\d.]+)[, ]+([-\d.]+)\)/.exec(g.getAttribute("transform") ?? "")!.slice(1).map(Number) as [number, number];
    const first = render(at(1));
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    const lowest = [...document.querySelectorAll(".jg-graph-node:not(.jg-graph-node--more)")].sort((a, b) => place(b)[1] - place(a)[1])[0]!;
    const name = lowest.getAttribute("aria-label")!;
    const target = FIRST.nodes.find((n) => n.label !== null && name.includes(n.label))!;
    first.unmount();

    const { rerender } = render(at(1, target.id_path));
    await vi.waitFor(() => expect(document.querySelector(".jg-graph-node.is-selected")).toBeTruthy());
    const calls = () => vi.mocked(fetch).mock.calls.filter(([u]) => String(u).includes("/neighborhood/")).length;
    const asked = calls();
    rerender(at(2, target.id_path));
    await vi.waitFor(() => expect(calls()).toBeGreaterThan(asked));
    await vi.waitFor(() => expect(screen.queryByText(/つながりを取得中/)).toBeNull());
    const y = place(document.querySelector(".jg-graph-node.is-selected")!)[1];
    const box = parseViewBox(document.querySelector<SVGSVGElement>(".jg-graph-svg")!);
    expect(y).toBeGreaterThan(box.y);
    expect(y).toBeLessThan(box.y + box.h);
  });

  it("「戻る」が消えたら、押した人のフォーカスを図へ移す", async () => {
    const at = (center: EntityRef, back?: { label: string; onBack: () => void }) => <GraphView center={center} params={DEFAULT_GRAPH_PARAMS} onParamsChange={() => {}} onRecenter={() => {}} back={back} />;
    const { rerender } = render(at(CENTER, { label: "厚生労働省", onBack: () => {} }));
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    act(() => screen.getByRole("button", { name: /に戻る$/ }).focus());
    // 戻る先がいまの図に無いので、図も一度消える。
    rerender(at({ ...other, id_path: "org/absent" }));
    expect(document.querySelector(".jg-graph-svg")).toBeNull();
    await vi.waitFor(() => expect(arrive).toBeTruthy());
    arrive!();
    await vi.waitFor(() => expect(document.querySelector(".jg-graph-svg")).toBeTruthy());
    expect(document.activeElement).toBe(document.querySelector(".jg-graph-svg"));
  });

  it("いまの図に無い対象へ移るときは、前の対象の図を残さない", async () => {
    const { rerender } = render(view(CENTER));
    await screen.findByRole("button", { name: "府省: 厚生労働省" });
    rerender(view({ ...other, id_path: "org/absent" }));
    expect(document.querySelectorAll(".jg-graph-node")).toHaveLength(0);
  });
});
