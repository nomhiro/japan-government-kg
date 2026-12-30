// テーマの検索結果と、そのつながりを順に集める(裁定B136)。
import { useEffect, useRef, useState } from "react";
import { neighborhood, search, type NeighborhoodResponse, type SearchHit, type SearchResponse } from "../../api/client";
import { SEARCH_LIMIT } from "../../api/limits";
import { useApiQuery, type QueryState } from "../../api/useApiQuery";
import { newestSheetOnly } from "../../lib/display-name";

/** 編集上の入口。テーマの意味や関与をKGの事実として追加しない(裁定B116)。 */
export const THEMES = ["防災", "教育", "医療", "環境", "科学", "デジタル"] as const;

/**
 * 地図に置くためにつながりを調べる型。
 *
 * **法人は調べない。** 法人の深さ1のつながりは支出の記録だけで、府省と直接
 * つながる辺を持たない(2026-12-30に本番で「防災」の21件、「デジタル」の14件を
 * 全部確かめ、0件だった)。置けないと分かっている物のためにAPIを呼ばない。
 */
const MAPPED_TYPES: ReadonlySet<string> = new Set([
  "BudgetProject",
  "Law",
  "GovernmentOrgan",
  "AbolishedGovernmentOrgan",
]);

const CONCURRENCY = 4;

/** 同じ画面を開いている間は、1度取ったつながりを取り直さない。 */
const cache = new Map<string, NeighborhoodResponse>();

export function isMapped(hit: SearchHit): boolean {
  return MAPPED_TYPES.has(hit.type);
}

export interface ThemeMap {
  readonly query: QueryState<SearchResponse>;
  /** 地図に置く候補(検索結果の順)。 */
  readonly hits: readonly SearchHit[];
  /** `hits` と同じ順。まだなら undefined、取れなければ null。 */
  readonly neighborhoods: readonly (NeighborhoodResponse | null | undefined)[];
  readonly doneCount: number;
  readonly failedCount: number;
  readonly loading: boolean;
}

const NO_HITS: readonly SearchHit[] = [];

export function useThemeMap(theme: string, retry: number, enabled: boolean): ThemeMap {
  const query = useApiQuery(enabled ? `theme:${theme}:${retry}` : null, () => search(theme, SEARCH_LIMIT.max));
  const data = query.status === "ready" ? query.data : undefined;
  const [state, setState] = useState<{
    hits: readonly SearchHit[];
    neighborhoods: readonly (NeighborhoodResponse | null | undefined)[];
  }>({ hits: NO_HITS, neighborhoods: [] });
  const dataRef = useRef<SearchResponse | undefined>(undefined);
  dataRef.current = data;

  useEffect(() => {
    if (!data) {
      setState({ hits: NO_HITS, neighborhoods: [] });
      return;
    }
    let cancelled = false;
    const hits = newestSheetOnly(data.results).filter(isMapped);
    const got: (NeighborhoodResponse | null | undefined)[] = hits.map((h) => cache.get(h.id_path));
    const publish = () => {
      if (!cancelled) setState({ hits, neighborhoods: [...got] });
    };
    publish();
    let next = 0;
    let sincePublish = 0;
    const worker = async () => {
      while (next < hits.length && !cancelled) {
        const i = next++;
        if (got[i] !== undefined) continue;
        const idPath = hits[i]!.id_path;
        try {
          const n = await neighborhood(idPath, { depth: 1 });
          if (n) cache.set(idPath, n);
          got[i] = n;
        } catch {
          got[i] = null;
        }
        // 1件ごとに描き直さず、まとめて出す。
        if (++sincePublish >= 8) {
          sincePublish = 0;
          publish();
        }
      }
    };
    void Promise.all(Array.from({ length: Math.min(CONCURRENCY, hits.length) }, worker)).then(publish);
    return () => {
      cancelled = true;
    };
  }, [data]);

  // 届いた順ではなく検索結果の順に置くため、先頭から途切れずに届いた所までを渡す。
  const firstGap = state.neighborhoods.findIndex((n) => n === undefined);
  const ready = firstGap === -1 ? state.neighborhoods.length : firstGap;
  return {
    query,
    hits: state.hits,
    neighborhoods: state.neighborhoods.map((n, i) => (i < ready ? n : undefined)),
    doneCount: state.neighborhoods.filter((n) => n !== undefined).length,
    failedCount: state.neighborhoods.filter((n) => n === null).length,
    loading: query.status === "loading" || state.neighborhoods.some((n) => n === undefined),
  };
}

/** テストの後始末。 */
export function clearThemeMapCache(): void {
  cache.clear();
}
