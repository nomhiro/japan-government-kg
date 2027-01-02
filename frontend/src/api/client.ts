// API層(D-3/D-4)への薄いクライアント。表示だけを作る段(D-5ブリーフ)なので、
// ここにドメインロジックを持たせない——SPARQLもURL組み立ての規則も、
// 既にAPIが決めている。ここでやるのは「その規則を守って呼ぶ」だけ。
import type { components } from "./openapi-types";

export type SearchResponse = components["schemas"]["SearchResponse"];
export type SearchHit = components["schemas"]["SearchHit"];
export type EntityRef = components["schemas"]["EntityRef"];
export type EntityDetailResponse = components["schemas"]["EntityDetailResponse"];
export type AttributeValue = components["schemas"]["AttributeValue"];
export type AwardSummary = components["schemas"]["AwardSummary"];
export type DescribingValue = components["schemas"]["DescribingValue"];
export type ReleaseFreshness = components["schemas"]["ReleaseFreshness"];
export type NeighborhoodResponse = components["schemas"]["NeighborhoodResponse"];
export type GraphEdge = components["schemas"]["GraphEdge"];
export type Provenance = components["schemas"]["Provenance"];
export type PathResponse = components["schemas"]["PathResponse"];
export type Relationship = components["schemas"]["Relationship"];
export type ChatMessage = components["schemas"]["ChatMessage"];
export type ChatResponse = components["schemas"]["ChatResponse"];
export type ChatSource = components["schemas"]["ChatSource"];
export type ToolCallLogEntry = components["schemas"]["ToolCallLogEntry"];
export type OverviewResponse = components["schemas"]["OverviewResponse"];
export type MinistryBudget = components["schemas"]["MinistryBudget"];
export type BudgetAndExecution = components["schemas"]["BudgetAndExecution"];
export type TypeCount = components["schemas"]["TypeCount"];
export type GovernmentPaidTotal = components["schemas"]["GovernmentPaidTotal"];
export type RequestAndInitial = components["schemas"]["RequestAndInitial"];
export type RequestExactlyGranted = components["schemas"]["RequestExactlyGranted"];
export type NaiveSumVsEntryOnly = components["schemas"]["NaiveSumVsEntryOnly"];
export type MoneyThroughStage = components["schemas"]["MoneyThroughStage"];
export type RecipientIdentification = components["schemas"]["RecipientIdentification"];

// **APIの本番URLを直書きしない(base_uriと同じ規律。D-5ブリーフ)。**
// ビルド時の設定値にする——D-6b(配備先)が未決なため、既定はローカルの
// `uv run uvicorn jgkg.api.app:create_production_app --factory`(既定ポート8000)。
export const API_BASE: string = (import.meta.env.VITE_API_BASE ?? "http://localhost:8000").replace(
  /\/$/,
  "",
);

const _LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1"]);

/**
 * `apiBaseUrl`がループバックを指しているのに、`pageHostname`がループバック
 * ではないなら、そのAPIには原理的に到達できない(裁定B82(2))。
 *
 * D-6b(APIの配備先)が未決の間、本番デプロイでは`API_BASE`の既定値
 * (`http://localhost:8000`)がそのまま焼き込まれる——ページ自身は
 * `jgkg.norr-tech.com`のような別ホストから配信されるため、ブラウザは
 * `localhost`(=デプロイ先のサーバ自身ではなく、閲覧者のPCのlocalhost)に
 * 到達できない。**これは1回リクエストを送って確かめる必要がある事柄ではなく、
 * 2つの文字列の比較だけで確実に判定できる**——探りに行かない
 * (team-leadの裁定: 「ネットワークを1回も叩かずに分かる」)。
 *
 * ネットワークやDOMのグローバル(`location`)に依存しない形にしてある
 * ——テスト(`api/client.test.ts`)がjsdom等を必要とせずに呼べるように。
 */
export function computeApiUnavailableReason(apiBaseUrl: string, pageHostname: string): string | null {
  let apiHost: string;
  try {
    apiHost = new URL(apiBaseUrl).hostname;
  } catch {
    return null;
  }
  if (_LOOPBACK_HOSTS.has(apiHost) && !_LOOPBACK_HOSTS.has(pageHostname)) {
    return (
      "検索・エンティティ詳細などのデータを提供するAPIの配備先がまだ決まっていません" +
      "(ビルド時の設定 VITE_API_BASE が未設定のまま、既定のローカルアドレスを指しています)。"
    );
  }
  return null;
}

/** 実行中のページに対する`computeApiUnavailableReason()`。DOM(`location`)を使う実際の呼び出し口。 */
export function apiUnavailableReason(): string | null {
  return computeApiUnavailableReason(API_BASE, location.hostname);
}

/**
 * クエリ文字列の値を正しくエンコードする(裁定B73)。
 *
 * `URLSearchParams`は使わない——`application/x-www-form-urlencoded`の
 * シリアライズはスペースを`+`に変換するが、`app.py`の`/path`ハンドラは
 * `urllib.parse.unquote`(plain)を1回かけるだけで、`+`を空白に戻す
 * `unquote_plus`ではない。`id_path`は既にパーセントエンコード済みの文字列
 * (`%E5%8E%9A...`)を含むので、それをさらに`encodeURIComponent`で
 * 1回だけエンコードしたものをサーバに送る——サーバ側の`unquote`1回で
 * 元の`id_path`(パスセグメント経由で受け取る形と同じ)に戻る。
 */
function encodeQueryValue(v: string): string {
  return encodeURIComponent(v);
}

function buildQuery(params: Record<string, string | number | undefined>): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined) continue;
    parts.push(`${encodeQueryValue(k)}=${encodeQueryValue(String(v))}`);
  }
  return parts.join("&");
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function getJson<T>(url: string): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url);
  } catch (e) {
    throw new ApiError(0, `APIに接続できません(${API_BASE})。ローカルで開発中の場合は ` +
      "`uv run uvicorn jgkg.api.app:create_production_app --factory` を起動してください。" +
      `(${String(e)})`);
  }
  if (res.status === 404) {
    // 404はエラーではなく「見つからなかった」という値として呼び出し側に返す
    // (呼び出し側の型で null として表現する)。
    throw new ApiError(404, "not found");
  }
  if (!res.ok) {
    throw new ApiError(res.status, `APIが${res.status}を返しました: ${url}`);
  }
  return (await res.json()) as T;
}

export async function search(q: string, limit?: number): Promise<SearchResponse> {
  return getJson<SearchResponse>(`${API_BASE}/search?${buildQuery({ q, limit })}`);
}

/**
 * トップページ第1層(裁定B103)。**引数を取らない**——起動時に1回計算した
 * 値を返すだけのエンドポイントである(`overview.py`のモジュールdocstring
 * 参照。リクエストごとにCQを走らせない)。
 *
 * **起動時の集約が失敗していると503になる(`app.py`の`lifespan`が例外を
 * 飲んで`app.state.overview = None`にする設計)。** `getJson`は503でも
 * 例外(`ApiError`)を投げる——呼び出し側(`views/overview.ts`)が
 * `apiUnavailableReason()`(APIそのものが未配備)とは別の経路として
 * 扱う必要がある。
 */
export async function fetchOverview(): Promise<OverviewResponse> {
  return getJson<OverviewResponse>(`${API_BASE}/overview`);
}

/**
 * `idPath`は`EntityRef.id_path`をそのまま渡す(裁定B59/B69)。
 * ここでURLを組み立て直したり、`id`(完全IRI)からパスを作ったりしない。
 */
export async function entityDetail(
  idPath: string,
  limit?: number,
): Promise<EntityDetailResponse | null> {
  const qs = limit !== undefined ? `?${buildQuery({ limit })}` : "";
  try {
    return await getJson<EntityDetailResponse>(`${API_BASE}/entity/${idPath}${qs}`);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}

export interface NeighborhoodParams {
  depth?: number;
  node_limit?: number;
  edge_limit?: number;
  fanout_limit?: number;
}

export async function neighborhood(
  idPath: string,
  params: NeighborhoodParams = {},
): Promise<NeighborhoodResponse | null> {
  const qs = buildQuery(params as Record<string, number | undefined>);
  const url = qs ? `${API_BASE}/neighborhood/${idPath}?${qs}` : `${API_BASE}/neighborhood/${idPath}`;
  try {
    return await getJson<NeighborhoodResponse>(url);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}

export interface FindPathParams {
  max_depth?: number;
  visit_budget?: number;
  fanout_limit?: number;
}

export async function findPath(
  fromIdPath: string,
  toIdPath: string,
  params: FindPathParams = {},
): Promise<PathResponse | null> {
  const qs = buildQuery({ from: fromIdPath, to: toIdPath, ...params });
  try {
    return await getJson<PathResponse>(`${API_BASE}/path?${qs}`);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}

/**
 * チャット(E-2。裁定B92)。**履歴をサーバに保存しない**(仕様§6.3)ので、
 * 直前までの会話を毎回`history`として送る——他のGETエンドポイントと違い
 * POST + JSON本文なので、`getJson`(GET専用)を流用せずここに書く。
 *
 * **429(裁定B92裁定3: レート制限/日次トークン予算)を特別扱いする。**
 * `detail`に人間向けの正直な文言(「本日の利用上限に達しました」等)が
 * 入っているので、それをそのまま`ApiError.message`にする——`getJson`の
 * 汎用メッセージ(`APIが${status}を返しました`)に潰さない。
 */
export async function chat(message: string, history: ChatMessage[] = []): Promise<ChatResponse> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, history }),
    });
  } catch (e) {
    throw new ApiError(0, `APIに接続できません(${API_BASE})。(${String(e)})`);
  }
  if (!res.ok) {
    let detail = `APIが${res.status}を返しました`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (typeof body.detail === "string" && body.detail) detail = body.detail;
    } catch {
      // 本文がJSONでなければ既定の文言のまま
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as ChatResponse;
}
