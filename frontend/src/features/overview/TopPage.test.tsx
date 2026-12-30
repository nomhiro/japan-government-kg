// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { NeighborhoodResponse, OverviewResponse, SearchResponse } from "../../api/client";
import { clearThemeMapCache } from "../atlas/useThemeMap";
import { TopPage } from "./TopPage";

// 実APIの応答をそのまま使う(架空の政府データを作らない)。
const sample = <T,>(name: string): T =>
  JSON.parse(readFileSync(resolve(process.cwd(), `../.superpowers/apisamples/${name}.json`), "utf8")) as T;
const overview = sample<OverviewResponse>("overview");
const found = sample<SearchResponse>("search"); // 「年金」の20件。truncated=true
const EMPTY: SearchResponse = { ...found, results: [], truncated: false, limit: 100 };
const project = found.results.find((r) => r.type === "BudgetProject")!;
const law = found.results.find((r) => r.type === "Law")!;
const corporation = found.results.find((r) => r.type === "Organization")!;
const MHLW = overview.ministries.find((m) => m.id_path === "org/6000012070001")!;

/** 画面の検索は空白をまとめて比べるので、名前の全角の空白も同じ形にする。 */
const shown = (hit: { label: string | null }) => hit.label!.replace(/\s+/g, " ");

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

/** 近傍の合成。事業だけが厚労省につながり、ほかは何ともつながらない。 */
function nbhdFor(idPath: string): NeighborhoodResponse {
  const hit = found.results.find((r) => r.id_path === idPath)!;
  const linked = hit.type === "BudgetProject";
  return {
    ...sample<NeighborhoodResponse>("nbhd-ministry"),
    center: hit,
    nodes: linked ? [hit, MHLW] : [hit],
    edges: linked ? [{ source: hit.id, target: MHLW.id, predicate: "ministry", graph: "g/1" }] : [],
    fanout_truncated_nodes: [],
  } as NeighborhoodResponse;
}

function stub(overrides: { overview?: () => Response | Promise<Response>; search?: (url: string) => Response | Promise<Response> } = {}) {
  const fetcher = vi.fn(async (input: string | URL) => {
    const url = String(input);
    if (url.endsWith("/overview")) return overrides.overview?.() ?? json(overview);
    if (url.includes("/search?")) return overrides.search?.(url) ?? json(found);
    return json(nbhdFor(decodeURIComponent(url.split("/neighborhood/")[1]!.split("?")[0]!)));
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

afterEach(async () => {
  cleanup();
  // 途中の取得が終わってから控えを消す(次のテストに残さない)。
  await new Promise((r) => setTimeout(r, 0));
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  clearThemeMapCache();
  window.location.hash = "";
});

const land = (name: string) => screen.findByRole("button", { name: new RegExp(`^${name}。記録された事業`) });

describe("トップの地図(裁定B136)", () => {
  it("最新年度の府省を全部、件数を読み上げる島として出す", async () => {
    stub();
    render(<TopPage />);
    expect(screen.getByRole("heading", { level: 1, name: "政府の活動と、関わる組織・制度を辿る" })).toBeTruthy();
    await land("厚生労働省");
    const latest = Math.max(...overview.ministries.map((m) => m.fiscal_year!));
    const expected = overview.ministries.filter((m) => m.fiscal_year === latest);
    expect(document.querySelectorAll(".jg-atlas-land")).toHaveLength(expected.length);
    expect(screen.getByRole("button", { name: `厚生労働省。記録された事業 ${MHLW.project_count.toLocaleString("ja-JP")}件` })).toBeTruthy();
    expect(screen.getByRole("link", { name: "予算・資金の流れから調べる" }).getAttribute("href")).toBe("#/budget");
    // 金額は前面に出さない(裁定B116)。
    expect(document.body.textContent).not.toMatch(/[兆億]円/);
  });

  it("つながりの記録がある物だけを地図に置き、置けなかった件数を言う。法人の近傍は取りに行かない", async () => {
    const fetcher = stub();
    render(<TopPage />);
    await land("厚生労働省");
    const projects = found.results.filter((r) => r.type === "BudgetProject").length;
    const laws = found.results.filter((r) => r.type === "Law").length;
    await waitFor(() => expect(document.querySelectorAll(".jg-atlas-place")).toHaveLength(projects));
    expect(screen.getByText(new RegExp(`^${laws}件は、取得した範囲に`)).textContent).toContain("現実に関係がないことを意味しません");
    const asked = fetcher.mock.calls.map(([u]) => String(u)).filter((u) => u.includes("/neighborhood/"));
    expect(asked).toHaveLength(projects + laws);
    expect(asked.some((u) => u.includes(corporation.id_path))).toBe(false);
  });

  it("型ごとに一覧を出し、名前の一致を関与と断定せず、未収録と打ち切りを言う", async () => {
    stub();
    render(<TopPage />);
    for (const [title, hit] of [["活動・事業", project], ["制度・法令", law], ["組織・行政機関", corporation]] as const) {
      const region = await screen.findByRole("region", { name: title });
      const row = within(region).getByText(shown(hit)).closest("a")!;
      expect(row.getAttribute("href")).toBe(`#/explore?center=${encodeURIComponent(hit.id_path)}`);
    }
    expect(screen.getByText(/テーマとの関与を示すものではありません/)).toBeTruthy();
    expect(screen.getByText(/人物・役職・会議・発言.*未収録/)).toBeTruthy();
    expect(screen.getByText(/先頭20件/)).toBeTruthy();
  });

  it("場所を選ぶとカードにつながりと出典が出て、つながった府省へ移れる", async () => {
    stub();
    render(<TopPage />);
    await waitFor(() => expect(document.querySelector(".jg-atlas-place")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: `予算事業: ${project.label}` }));
    expect(screen.getByRole("heading", { level: 2, name: project.label! })).toBeTruthy();
    expect(location.hash).toContain(`sel=${encodeURIComponent(project.id_path)}`);
    const links = screen.getByRole("region", { name: "地図の中のつながり" });
    fireEvent.click(within(links).getByRole("button", { name: /厚生労働省/ }));
    expect(screen.getByRole("heading", { level: 2, name: "厚生労働省" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "つながりを開く" }));
    expect(location.hash).toBe(`#/explore?center=${encodeURIComponent(MHLW.id_path)}`);
  });

  it("テーマを変えると前の候補を消し、0件を「KGに無い」と言わない。島は動かない", async () => {
    let finish!: (value: Response) => void;
    stub({ search: (url) => url.includes(encodeURIComponent("教育")) ? new Promise((r) => { finish = r; }) : json(found) });
    render(<TopPage />);
    const before = (await land("厚生労働省")).getAttribute("transform");
    await screen.findByText(shown(law));
    fireEvent.click(screen.getByRole("button", { name: "教育" }));
    expect(screen.queryByText(shown(law))).toBeNull();
    finish(json(EMPTY));
    expect(await screen.findAllByText("取得した一覧に一致する記録がありません。")).toHaveLength(3);
    expect((await land("厚生労働省")).getAttribute("transform")).toBe(before);
    expect(location.hash).toBe(`#/?theme=${encodeURIComponent("教育")}`);
  });

  it("府省の集計が後から届いても、選んだテーマを戻さない", async () => {
    let finish!: (value: Response) => void;
    stub({ overview: () => new Promise((r) => { finish = r; }), search: () => json(EMPTY) });
    render(<TopPage />);
    fireEvent.click(screen.getByRole("button", { name: "教育" }));
    finish(json(overview));
    await land("厚生労働省");
    expect(screen.getByRole("button", { name: "教育" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("テーマの一覧を取れなくても府省は選べ、取り直せる", async () => {
    const search = vi.fn().mockReturnValueOnce(json("error", 503)).mockImplementation(() => json(found));
    stub({ search });
    render(<TopPage />);
    await land("厚生労働省");
    fireEvent.click(await screen.findByRole("button", { name: "一覧を再取得" }));
    await screen.findByText(shown(project));
    expect(search).toHaveBeenCalledTimes(2);
  });

  it("取得できていない間は、府省を選んでも「0件」「ありません」と言わない(裁定B122)", async () => {
    stub({ search: () => json("error", 503) });
    render(<TopPage />);
    await screen.findByRole("button", { name: "一覧を再取得" });
    fireEvent.click(await land("厚生労働省"));
    const region = screen.getByRole("region", { name: "「防災」と直接つながる記録" });
    expect(region.textContent).toContain("分かりません");
    expect(region.textContent).not.toMatch(/0件|ありません/);
  });

  it("府省を選んでいる間も、関与を示さないことと打ち切りを言う", async () => {
    stub();
    render(<TopPage />);
    await screen.findByText(shown(project));
    fireEvent.click(await land("厚生労働省"));
    for (const text of [/テーマとの関与を示すものではありません/, /先頭20件/]) {
      expect(screen.getByText(text).closest("[hidden]")).toBeNull();
    }
  });

  it("府省の集計に失敗したら、内部の事情を出さずに言い、調査用に記録する", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    stub({ overview: () => json({ detail: "aggregation failed" }, 503) });
    render(<TopPage />);
    await screen.findByText("全体の数字をいま出せません。");
    expect(screen.queryByText(/503/)).toBeNull();
    // 府省を取れていないだけなのに「つながりの記録がない」と言わない(裁定B122)。
    await screen.findByText(/府省の一覧を取得できないため/);
    expect(screen.queryByText(/つながりの記録がない/)).toBeNull();
    await waitFor(() => expect(consoleError).toHaveBeenCalled());
  });
});
