// 検索結果画面(#/search?q=…)。
//
// **一覧ではなくグラフを主にする(裁定B109)。** 利用者の評価:
//   検索した後に一覧がでるのではなくて、検索で引っかかった情報をGraph表示した
//   ほうがいい。ただの一覧表示が微妙。全体を俯瞰してみたいのに、一つの情報の
//   関連性しか見れない。
//
// 深さ1の近傍を合算した図を画面いっぱいに置き、すぐに読める一覧を横のカードに
// 出す（裁定B115・B136）。検索欄は共通の枠にある1つだけで、探す言葉が無いときは
// トップの地図を見せる（App.tsx）。近傍の取得は最大4件同時で、一部の失敗によって
// 検索結果や成功した近傍を消さない。
import { useEffect, useMemo, useState, type JSX } from "react";
import {
  apiUnavailableReason,
  search,
  type NeighborhoodResponse,
  type SearchHit,
  type SearchResponse,
} from "../../api/client";
import { SEARCH_LIMIT } from "../../api/limits";
import { useApiQuery, type QueryState } from "../../api/useApiQuery";
import { useRoute } from "../../app/useRoute";
import { ErrorBox, Loading, Truncation } from "../../components/ui";
import { GraphView } from "../graph/GraphView";
import { typeLabel } from "../../labels";
import { displayName } from "../../lib/display-name";
import { axisColorVarForType } from "../../lib/ontology-view";
import {
  exploreOneHash,
  navigate,
  parseGraphParams,
  pushGraphHash,
  readFromHistory,
  replaceSearchGraphParams,
  saveInHistory,
  SEARCH_DEFAULT_LAYOUT,
} from "../../router";
import { pathRouteWith } from "../path/path-ends";
import { buildSearchGraph } from "./search-graph";
import { loadNeighborhoods } from "./load-neighborhoods";
import "./search.css";

// 検索対象の型(`src/jgkg/api/queries.py`の`_SEARCHABLE_TYPES`と同じ7種)。
// APIはこの一覧自体を応答に含まないため、ここに固定する——表示名は必ず
// `typeLabel`で引く(手書きの日本語対応表をここに作らない)。
const SEARCHABLE_TYPE_NAMES = [
  "Ministry",
  "GovernmentOrgan",
  "AbolishedGovernmentOrgan",
  "Organization",
  "Law",
  "BudgetProject",
  "SubsidyProgram",
] as const;

/**
 * `state`から実データだけを取り出す(`ready`かつ`data`が本物のとき)。
 *
 * **`state.status === "ready"`だけでは判定できない**: `useApiQuery`は
 * `key`が`null`(検索語が空)のときの初期値として`{status:"ready",
 * data: undefined as T}`を返す——型は`T`と嘘をついているが、実行時には
 * `undefined`である。`key`が`null`から実の検索語に変わった直後の1レンダー分
 * (`useEffect`が走ってloadingに切り替わる前)は、この古い初期値がまだ
 * 残っている。ここで実行時に`undefined`を弾くことで、その1レンダーで
 * `undefined.results`のような例外を起こさない。
 */
function readyData<T>(state: QueryState<T>): T | undefined {
  return state.status === "ready" && state.data !== undefined ? state.data : undefined;
}

/** 現在の結果に実際に現れた型を、最初に出現した順で返す(重複なし)。 */
function typesPresentIn(hits: readonly SearchHit[]): string[] {
  const seen = new Set<string>();
  const ordered: string[] = [];
  for (const hit of hits) {
    if (!seen.has(hit.type)) {
      seen.add(hit.type);
      ordered.push(hit.type);
    }
  }
  return ordered;
}

interface SearchView {
  readonly limit: number;
  readonly types: readonly string[];
}

/**
 * 点を押すと探索の画面へ移り、この画面は外れる(裁定B142)。「検索結果に戻る」で
 * 離れる前と同じ図に戻れるように、件数と型の絞り込みを履歴の項目に残しておく。
 */
function savedView(q: string): SearchView {
  const saved = readFromHistory("search") as (SearchView & { readonly q: string }) | undefined;
  return saved?.q === q ? saved : { limit: SEARCH_LIMIT.default, types: [] };
}

export function SearchPage({ q }: { q: string }): JSX.Element {
  // ハッシュの変化(グラフの並べ方・軸の絞り込み・選択)を購読するために呼ぶ。
  useRoute();

  const trimmed = q.trim();
  const [limit, setLimit] = useState<number>(() => savedView(trimmed).limit);
  const [activeTypes, setActiveTypes] = useState<ReadonlySet<string>>(() => new Set(savedView(trimmed).types));
  const [retry, setRetry] = useState(0);
  // **既定は「点と線」配置**(裁定B114)。型で列を決めるレーン図は1つの事業の
  // 資金の流れには正しいが、検索結果のような集合では列の中の並びが辺と
  // 無関係なので辺が最大限に交差する。`lay=` が明示されていればそれに従う。
  const graphParams = parseGraphParams(location.hash, { defaultLayout: SEARCH_DEFAULT_LAYOUT });

  // 検索語が変わったら、前の検索語に対する絞り込み・「もっと表示」状態を持ち越さない。
  useEffect(() => {
    const view = savedView(trimmed);
    setLimit(view.limit);
    setActiveTypes(new Set(view.types));
  }, [trimmed]);

  function changeView(nextLimit: number, nextTypes: ReadonlySet<string>): void {
    setLimit(nextLimit);
    setActiveTypes(nextTypes);
    saveInHistory("search", { q: trimmed, limit: nextLimit, types: [...nextTypes] });
  }

  const key = trimmed ? `${trimmed}::${limit}` : null;
  const state = useApiQuery(key, () => search(trimmed, limit));
  const data: SearchResponse | undefined = readyData(state);

  const presentTypes = useMemo(() => (data ? typesPresentIn(data.results) : []), [data]);

  const visibleHits: SearchHit[] = useMemo(() => {
    if (!data) return [];
    if (activeTypes.size === 0) return data.results;
    return data.results.filter((h) => activeTypes.has(h.type));
  }, [data, activeTypes]);

  // --- ヒット全件の近傍を1回だけ取る -----------------------------------------
  // **型で絞るたびに取り直さない**(絞り込みは取得済みのものから作り直すだけ)。
  // 本番実測では1件あたり0.03〜0.04秒で、20件でも体感できる待ちにならない。
  const allHits = data?.results ?? [];
  const nbhdKey = allHits.length > 0 ? `${allHits.map((h) => h.id_path).join("|")}::${retry}` : null;
  const nbhdState = useApiQuery(nbhdKey, () =>
    loadNeighborhoods(allHits),
  );
  const neighborhoods: readonly (NeighborhoodResponse | null)[] | undefined = readyData(nbhdState)?.neighborhoods;

  const graph = useMemo(() => {
    if (!neighborhoods || visibleHits.length === 0) return null;
    const byIdPath = new Map(allHits.map((h, i) => [h.id_path, neighborhoods[i] ?? null]));
    return buildSearchGraph({
      hits: visibleHits,
      neighborhoods: visibleHits.map((h) => byIdPath.get(h.id_path) ?? null),
    });
    // `allHits` は `neighborhoods` と同じ取得に対応する(同じ `nbhdKey`)。
  }, [neighborhoods, visibleHits, allHits]);

  // 視点と選択は、図が同じである間だけ保つ。描き直すたびに作り直さない。
  const supplied = useMemo(() => graph && {
    graphs: Object.assign({}, ...(neighborhoods ?? []).filter((n) => n !== null).map((n) => n.graphs)),
    raw: graph.raw,
    centerId: graph.centerId,
    fanoutTruncatedIds: graph.fanoutTruncatedIds,
    emphasizedIds: graph.hitIds,
    nodesTruncated: graph.nodesTruncated,
    edgesTruncated: graph.edgesTruncated,
  }, [graph, neighborhoods]);

  function toggleType(t: string): void {
    const next = new Set(activeTypes);
    if (next.has(t)) next.delete(t);
    else next.add(t);
    changeView(limit, next);
  }

  const unavailable = apiUnavailableReason();
  const isolatedHits = graph ? visibleHits.filter((h) => graph.isolatedHitIds.has(h.id)) : [];
  const failedCount = readyData(nbhdState)?.failedCount ?? 0;

  const panel = (
    <div className="jg-panel">
      <div className="jg-stack jg-stack--2">
        <h1 className="jg-panel__title">「{trimmed}」の検索結果</h1>
        {data ? <p className="jg-panel__count">{data.results.length}件</p> : null}
        {data?.truncated ? <p className="jg-sm jg-ink2">一致する記録は{data.limit}件より多くあります。すべては表示していません。</p> : null}
      </div>
      {unavailable ? <ErrorBox>データ検索は準備中です。{unavailable}</ErrorBox> : null}
      {!unavailable && state.status === "error" ? <ErrorBox>検索に失敗しました: {state.error.message}</ErrorBox> : null}
      {/* `status==="loading"`と、`key`が変わった直後の1レンダー(`ready`だが
          `data`が初期値の`undefined`)の両方をまとめて「検索中」にする。 */}
      {!unavailable && state.status !== "error" && !data ? <Loading label="検索中" /> : null}
      {data && data.results.length === 0 ? (
        <p className="jg-sm jg-ink2">
          見つかりませんでした。検索は部分一致で行っており、検索できる型は
          {SEARCHABLE_TYPE_NAMES.map((t) => typeLabel(t)).join("・")}
          の6種類です。支出・年度ごとの予算は件数が非常に多いため、検索の対象には含めていません。
        </p>
      ) : null}

      {data && data.results.length > 0 ? (
        <>
          {presentTypes.length > 1 ? (
            <div className="jg-row jg-row--tight" role="group" aria-label="型で絞り込む">
              <button type="button" className="jg-chip" aria-pressed={activeTypes.size === 0} onClick={() => changeView(limit, new Set())}>
                すべて
              </button>
              {presentTypes.map((t) => (
                <button
                  key={t}
                  type="button"
                  className="jg-chip"
                  aria-pressed={activeTypes.has(t)}
                  onClick={() => toggleType(t)}
                >
                  <span className="jg-chip__dot" aria-hidden="true" style={{ background: axisColorVarForType(t) }} />
                  {typeLabel(t)}
                </button>
              ))}
            </div>
          ) : null}

          {failedCount ? (
            <ErrorBox>
              つながりの取得に失敗しました（{failedCount}件）。取得できた範囲と検索結果は表示しています。
              <button className="jg-btn jg-btn--sm" type="button" onClick={() => setRetry((n) => n + 1)}>つながりを再取得</button>
            </ErrorBox>
          ) : null}
          {nbhdState.status === "error" ? <ErrorBox>つながりの取得に失敗しました: {nbhdState.error.message}</ErrorBox> : null}

          <details className="jg-search-list" open>
            <summary>検索結果の一覧({visibleHits.length}件)</summary>
            <HitList hits={visibleHits} />
          </details>

          <Truncation truncated={data.truncated} limit={data.limit} what="検索結果">
            {limit < SEARCH_LIMIT.max ? (
              <button type="button" className="jg-btn jg-btn--sm" onClick={() => changeView(SEARCH_LIMIT.max, activeTypes)}>
                もっと表示(最大{SEARCH_LIMIT.max}件まで)
              </button>
            ) : null}
          </Truncation>

          {isolatedHits.length > 0 ? (
            <section className="jg-stack jg-stack--2">
              <h2 className="jg-h3">つながりの記録がない結果({isolatedHits.length}件)</h2>
              <p className="jg-xs jg-muted">
                取得した深さ1の範囲に表示対象の関係がありません。現実に関係がないことを意味しません。
              </p>
              <HitList hits={isolatedHits} />
            </section>
          ) : null}

          {graph ? (
            <div className="jg-panel__fine">
              <p>
                {graphParams.layout === "organic"
                  ? `塗りつぶした点が、検索で見つかった${visibleHits.length}件です。白抜きの点は、その相手です。`
                  : `太枠が、検索で見つかった${visibleHits.length}件です。`}
                各件の深さ1のつながりを合わせています。
                {graphParams.layout === "organic" ? "点の大きさは、つながりの本数です。" : ""}
              </p>
              {graph.droppedNodeCount > 0 ? (
                <p>
                  見つかった物どうしを繋ぎえない記録(年度ごとの予算・支出・支出先ブロック・間接経費。
                  いずれも1つの事業にしか属さない){graph.droppedNodeCount}件は、この図から外しています。
                  各件のページを開くと出ます。
                </p>
              ) : null}
              {graph.missingNeighborhoodCount > 0 ? <p>つながりを取得できなかった結果が{graph.missingNeighborhoodCount}件あります。</p> : null}
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );

  return (
    <GraphView
      frame="full"
      panel={panel}
      waiting={allHits.length > 0 && nbhdState.status !== "error" ? `${allHits.length}件のつながりを取得中` : undefined}
      supplied={supplied ?? undefined}
      showDepth={false}
      params={graphParams}
      onParamsChange={(next) => replaceSearchGraphParams(trimmed, next)}
      onRecenter={(idPath) => openFromResults(idPath)}
      onUseAsPathEnd={(end, idPath) => navigate(pathRouteWith(end, idPath))}
    />
  );
}

function openFromResults(idPath: string): void {
  pushGraphHash(exploreOneHash(idPath), "検索結果");
}

/** 図の点を押したときと同じ所へ移る。一覧だけ別の画面へ行くと、図を見失う(裁定B143)。 */
function HitList({ hits }: { readonly hits: readonly SearchHit[] }): JSX.Element {
  return (
    <ul className="jg-list">
      {hits.map((hit) => (
        <li key={hit.id_path}>
          <a
            href={exploreOneHash(hit.id_path)}
            onClick={(e) => {
              if (e.metaKey || e.ctrlKey || e.shiftKey) return;
              e.preventDefault();
              openFromResults(hit.id_path);
            }}
          >
            {displayName(hit)}
            <small>
              {typeLabel(hit.type)}
              {hit.summary ? `、${hit.summary}` : ""}
            </small>
          </a>
        </li>
      ))}
    </ul>
  );
}
