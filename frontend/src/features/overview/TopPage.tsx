// トップ。政府の活動・制度・組織の地図(裁定B116・B136)。
//
// 府省を陸、名前がテーマに一致した事業・法令を場所として、画面いっぱいに置く。
// 線と置き場所は `/neighborhood` の辺だけから決める。検索結果の要約に書かれた
// 府省名からは作らない(出典を示せない線になる)。
import { useCallback, useEffect, useMemo, useState, type JSX } from "react";
import { apiUnavailableReason, fetchOverview, type NeighborhoodResponse, type SearchHit } from "../../api/client";
import { useApiQuery } from "../../api/useApiQuery";
import { useRoute } from "../../app/useRoute";
import { ErrorBox, Loading, SourceNote, TypeBadge } from "../../components/ui";
import { displayName, newestSheetOnly } from "../../lib/display-name";
import { latestFiscalYear, ministriesForFiscalYear, ministryDisplayName, OVERVIEW_UNAVAILABLE_TEXT, sourceCitation } from "../../lib/overview-format";
import { exploreHash, navigate, parseGraphParams, parseTopParams, replaceTopParams, routeToHash, EXPLORE_DEFAULT_LAYOUT } from "../../router";
import { AtlasMap, linksOf } from "../atlas/AtlasMap";
import { layoutLands, layoutPlaces, smallestProportionalCount, type AtlasLayout, type Land, type Place } from "../atlas/layout-atlas";
import { THEMES, useThemeMap, type ThemeMap } from "../atlas/useThemeMap";
import { CloseButton } from "../map/MapParts";

const GROUPS = [
  { title: "活動・事業", types: ["BudgetProject"] },
  { title: "制度・法令", types: ["Law"] },
  { title: "組織・行政機関", types: ["Organization", "Ministry", "GovernmentOrgan", "AbolishedGovernmentOrgan"] },
] as const;
const FIRST_SHOWN = 4;
const NO_LANDS: readonly Land[] = [];

export function TopPage(): JSX.Element {
  useRoute();
  const unavailable = apiUnavailableReason();
  const overview = useApiQuery(unavailable ? null : "overview", fetchOverview);
  useEffect(() => {
    // 利用者には内部事情(503・起動時の集約)を出さないが、調査できるように
    // コンソールには実際の例外を出す。
    if (overview.status === "error") console.error("トップページ(/overview)の取得に失敗した", overview.error);
  }, [overview.status, overview.error]);

  const params = parseTopParams(location.hash);
  // 地図のテーマは用意した6つだけ。知らない値なら最初のテーマにする。
  const theme = THEMES.find((t) => t === params.theme) ?? THEMES[0];
  const [retry, setRetry] = useState(0);
  const themeMap = useThemeMap(theme, retry, !unavailable);

  const data = overview.status === "ready" ? overview.data : undefined;
  const year = latestFiscalYear(data?.ministries ?? []);
  const lands = useMemo(
    () => data
      ? layoutLands(ministriesForFiscalYear(data.ministries, year).map((m) => ({
          id: m.id, idPath: m.id_path, name: ministryDisplayName(m), projectCount: m.project_count,
        })))
      : NO_LANDS,
    [data, year],
  );
  const layout = useMemo(
    () => layoutPlaces(lands, themeMap.hits, themeMap.neighborhoods),
    [lands, themeMap.hits, themeMap.neighborhoods],
  );

  const setTheme = (next: string) => replaceTopParams({ theme: next });
  const select = useCallback(
    (idPath: string | undefined) => replaceTopParams({ theme: parseTopParams(location.hash).theme, selected: idPath }),
    [],
  );

  const land = lands.find((l) => l.idPath === params.selected);
  const place = layout.places.find((p) => p.hit.id_path === params.selected);
  const detail = land
    ? <LandCard land={land} theme={theme} year={year} layout={layout} themeMap={themeMap} citation={sourceCitation(data?.sources ?? {}, "ministries")} onSelect={select} />
    : place
      ? <PlaceCard place={place} layout={layout} lands={lands} neighborhood={themeMap.neighborhoods[themeMap.hits.indexOf(place.hit)]} onSelect={select} />
      : null;

  const retryTheme = () => setRetry((n) => n + 1);

  return (
    <AtlasMap
      lands={lands}
      year={year}
      detail={land ? { key: land.id, label: land.name } : place ? { key: place.hit.id, label: displayName(place.hit) } : null}
      layout={layout}
      selectedIdPath={params.selected}
      onSelect={select}
      chips={
        <div className="jg-mapchips" role="group" aria-label="探索するテーマ">
          {THEMES.map((t) => (
            <button key={t} type="button" className="jg-mapchip" aria-pressed={t === theme} onClick={() => setTheme(t)}>
              {t}
            </button>
          ))}
        </div>
      }
      card={
        <>
          {detail}
          <div hidden={detail !== null}>
            <ThemeCard
              theme={theme}
              themeMap={themeMap}
              layout={layout}
              lands={lands}
              onSelect={select}
              onRetry={retryTheme}
              problem={unavailable ?? (overview.status === "error" ? OVERVIEW_UNAVAILABLE_TEXT : null)}
              landsLoading={overview.status === "loading"}
            />
          </div>
          <MapNotes themeMap={themeMap} layout={layout} landsKnown={overview.status === "ready"} landsFailed={overview.status === "error"} onRetry={retryTheme} />
        </>
      }
      footnote={
        <>
          島の位置と形に意味はありません。
          {lands.length > 0 ? `${smallestProportionalCount(lands)}件に満たない府省は同じ広さです。` : ""}
          島の中の点は、地図にある府省のうち、その1つとだけ直接つながる記録です。入りきらない物は、岸の外に線でつないで置いています。
        </>
      }
    />
  );
}

function ThemeCard({ theme, themeMap, layout, lands, onSelect, onRetry, problem, landsLoading }: {
  readonly theme: string;
  readonly themeMap: ThemeMap;
  readonly layout: AtlasLayout;
  readonly lands: readonly Land[];
  readonly onSelect: (idPath: string) => void;
  readonly onRetry: () => void;
  readonly problem: string | null;
  readonly landsLoading: boolean;
}): JSX.Element {
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => { setOpened(new Set()); }, [theme]);
  const { query } = themeMap;
  const data = query.status === "ready" ? query.data : undefined;
  const onMap = useMemo(
    () => new Set([...layout.places.map((p) => p.hit.id_path), ...lands.map((l) => l.idPath)]),
    [layout.places, lands],
  );
  return (
    <div className="jg-panel">
      <div className="jg-stack jg-stack--2">
        <h1 className="jg-panel__title">政府の活動と、関わる組織・制度を辿る</h1>
        <p className="jg-sm jg-ink2">名前に「{theme}」を含む記録を、地図に置いています。府省や点を選ぶと、つながりを辿れます。</p>
      </div>
      {problem ? <ErrorBox>{problem}</ErrorBox> : null}
      {landsLoading ? <Loading label="府省を読み込み中" /> : null}
      {query.status === "loading" ? <Loading label={`「${theme}」の記録を読み込み中`} /> : null}
      {query.status === "error" ? (
        <ErrorBox>
          テーマの一覧をいま取得できません。府省は選べます。
          <button className="jg-btn jg-btn--sm" type="button" onClick={onRetry}>一覧を再取得</button>
        </ErrorBox>
      ) : null}
      {data && themeMap.loading ? (
        <p className="jg-panel__count">つながりを確かめて地図に置いています（{themeMap.doneCount} / {themeMap.hits.length}件）</p>
      ) : null}
      {data ? GROUPS.map((group) => {
        const hits = newestSheetOnly(data.results).filter((h) => (group.types as readonly string[]).includes(h.type));
        const open = opened.has(group.title);
        const shown = open ? hits : hits.slice(0, FIRST_SHOWN);
        return (
          <section key={group.title} className="jg-panel__group" aria-label={group.title}>
            <h2>{group.title}<span className="jg-panel__count">{hits.length}件</span></h2>
            {hits.length === 0 ? <p className="jg-sm jg-muted">取得した一覧に一致する記録がありません。</p> : null}
            <ul className="jg-list">
              {shown.map((hit) => (
                <li key={hit.id_path}>
                  <HitRow hit={hit} onMap={onMap.has(hit.id_path)} onSelect={onSelect} />
                </li>
              ))}
            </ul>
            {!open && hits.length > FIRST_SHOWN ? (
              <button type="button" className="jg-more" onClick={() => setOpened((prev) => new Set([...prev, group.title]))}>
                残り{hits.length - FIRST_SHOWN}件を見る
              </button>
            ) : null}
          </section>
        );
      }) : null}
      <nav className="jg-panel__links" aria-label="ほかの調べ方">
        {data ? <a href={routeToHash({ name: "search", q: theme })}>「{theme}」の検索結果を開く</a> : null}
        <a href={routeToHash({ name: "budget" })}>予算・資金の流れから調べる</a>
        <a href={routeToHash({ name: "data" })}>収録範囲と一次資料を確認する</a>
      </nav>
    </div>
  );
}

/**
 * 件数を読むときの断り。**府省や点を選んでいる間も出しておく**——選んだ状態の
 * URLを受け取った人は、一覧を見ずにここへ来る(裁定B82・B116・B122)。
 */
function MapNotes({ themeMap, layout, landsKnown, landsFailed, onRetry }: {
  readonly themeMap: ThemeMap;
  readonly layout: AtlasLayout;
  /** 府省の一覧を取得できたか。取れていないと、どの記録も置けない。 */
  readonly landsKnown: boolean;
  readonly landsFailed: boolean;
  readonly onRetry: () => void;
}): JSX.Element {
  const data = themeMap.query.status === "ready" ? themeMap.query.data : undefined;
  return (
    <div className="jg-panel__fine jg-panel__notes">
      <p>名前の部分一致で選んでいます。テーマとの関与を示すものではありません。</p>
      <p>同じ予算事業が複数の年度にあるときは、新しい年度だけを出しています。</p>
      {data?.truncated ? <p>名前に一致する先頭{data.limit}件だけです。収録された全件・全活動ではありません。</p> : null}
      {landsFailed && themeMap.hits.length > 0 ? <p>府省の一覧を取得できないため、記録を地図に置いていません。</p> : null}
      {landsKnown && !themeMap.loading && layout.unplaced.length > 0 ? (
        <p>{layout.unplaced.length}件は、取得した範囲に府省などとのつながりの記録がないため、地図に置いていません。現実に関係がないことを意味しません。</p>
      ) : null}
      {!themeMap.loading && themeMap.failedCount > 0 ? (
        <p>
          {themeMap.failedCount}件は、つながりを取得できませんでした。{" "}
          <button type="button" className="jg-more" onClick={onRetry}>取得できなかった分を取り直す</button>
        </p>
      ) : null}
      <p>法人は支出を通じてつながるため、地図には置かず一覧に出しています。</p>
      <p>地図の府省は、予算の集計に現れるものです。府省・行政機関のすべてではありません。</p>
      <p>人物・役職・会議・発言の関係は、現在のKGには未収録です。</p>
    </div>
  );
}

/** 地図にある物は地図の上で選び、無い物はつながりの図を開く。 */
function HitRow({ hit, onMap, onSelect }: { readonly hit: SearchHit; readonly onMap: boolean; readonly onSelect: (idPath: string) => void }): JSX.Element {
  return (
    <a
      href={routeToHash({ name: "explore", center: hit.id_path })}
      onClick={(e) => {
        if (!onMap || e.metaKey || e.ctrlKey || e.shiftKey) return;
        e.preventDefault();
        onSelect(hit.id_path);
      }}
    >
      {displayName(hit)}
      {hit.summary ? <small>{hit.summary}</small> : null}
    </a>
  );
}

function openExplore(idPath: string): void {
  location.hash = exploreHash(idPath, parseGraphParams("", { defaultLayout: EXPLORE_DEFAULT_LAYOUT }));
}

function LandCard({ land, theme, year, layout, themeMap, citation, onSelect }: {
  readonly land: Land;
  readonly theme: string;
  readonly year: number | null;
  readonly layout: AtlasLayout;
  readonly themeMap: ThemeMap;
  readonly citation: string | null;
  readonly onSelect: (idPath: string | undefined) => void;
}): JSX.Element {
  const places = layout.places.filter((p) => p.landIds.includes(land.id));
  // 取得していない物を「0件」と書かない(裁定B122)。
  const known = themeMap.query.status === "ready" && !themeMap.loading;
  return (
    <div className="jg-panel">
      <div className="jg-panel__head">
        <div className="jg-stack jg-stack--2">
          <h2 className="jg-panel__title">{land.name}</h2>
          <p className="jg-sm jg-ink2">
            {year !== null ? `${year}年度に` : ""}記録された事業 {land.projectCount.toLocaleString("ja-JP")}件
          </p>
        </div>
        <CloseButton label="地図の一覧に戻る" onClick={() => onSelect(undefined)} />
      </div>
      <div className="jg-row jg-row--tight">
        <button type="button" className="jg-btn jg-btn--primary" onClick={() => openExplore(land.idPath)}>つながりを開く</button>
        <button type="button" className="jg-btn" onClick={() => navigate({ name: "entity", idPath: land.idPath })}>詳細ページを開く</button>
      </div>
      <section className="jg-panel__group" aria-label={`「${theme}」と直接つながる記録`}>
        <h2>名前に「{theme}」を含む記録{known ? <span className="jg-panel__count">{places.length}件</span> : null}</h2>
        {themeMap.query.status === "error" ? <p className="jg-sm jg-muted">テーマの一覧を取得できていないため、つながる記録があるかは分かりません。</p> : null}
        {themeMap.query.status !== "error" && !known ? <Loading label="つながりを確かめています" /> : null}
        {known && themeMap.failedCount > 0 ? <p className="jg-sm jg-muted">つながりを取得できなかった記録が{themeMap.failedCount}件あり、ここには入っていません。</p> : null}
        {known && places.length === 0 && themeMap.failedCount === 0 ? <p className="jg-sm jg-muted">取得した範囲に、この府省と直接つながる記録はありません。</p> : null}
        <ul className="jg-list">
          {places.map((p) => (
            <li key={p.hit.id_path}><HitRow hit={p.hit} onMap onSelect={onSelect} /></li>
          ))}
        </ul>
      </section>
      {citation ? <p className="jg-panel__fine">{citation}</p> : null}
    </div>
  );
}

function PlaceCard({ place, layout, lands, neighborhood, onSelect }: {
  readonly place: Place;
  readonly layout: AtlasLayout;
  readonly lands: readonly Land[];
  readonly neighborhood: NeighborhoodResponse | null | undefined;
  readonly onSelect: (idPath: string | undefined) => void;
}): JSX.Element {
  const links = linksOf(place, layout, lands);
  return (
    <div className="jg-panel">
      <div className="jg-stack jg-stack--3">
        <div className="jg-row"><TypeBadge type={place.hit.type} /><CloseButton label="地図の一覧に戻る" onClick={() => onSelect(undefined)} /></div>
        <h2 className="jg-panel__title">{displayName(place.hit)}</h2>
        {place.hit.summary ? <p className="jg-sm jg-ink2">{place.hit.summary}</p> : null}
      </div>
      <div className="jg-row jg-row--tight">
        <button type="button" className="jg-btn jg-btn--primary" onClick={() => openExplore(place.hit.id_path)}>つながりを開く</button>
        <button type="button" className="jg-btn" onClick={() => navigate({ name: "entity", idPath: place.hit.id_path })}>詳細ページを開く</button>
      </div>
      <section className="jg-panel__group" aria-label="地図の中のつながり">
        <h2>地図の中のつながり</h2>
        <ul className="jg-list">
          {links.map((l) => (
            <li key={l.key}><button type="button" onClick={() => onSelect(l.idPath)}><small>{l.predicate}</small>{l.name}</button></li>
          ))}
        </ul>
        <p className="jg-xs jg-muted">支出・年度ごとの予算などは「つながりを開く」で見られます。</p>
      </section>
      <SourceNote graphs={neighborhood?.graphs} onlyGraphs={links.map((l) => l.graph)} />
    </div>
  );
}
