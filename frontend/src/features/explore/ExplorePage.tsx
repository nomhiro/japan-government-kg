// つながりを辿る画面(#/explore)。中心を1つ決めて、画面いっぱいの図で見せる(裁定B136)。
import { apiUnavailableReason, entityDetail, fetchOverview, type EntityRef } from "../../api/client";
import { useApiQuery } from "../../api/useApiQuery";
import { useRoute } from "../../app/useRoute";
import { Empty, ErrorBox, Loading, TypeBadge } from "../../components/ui";
import { displayName } from "../../lib/display-name";
import { latestFiscalYear, ministriesForFiscalYear } from "../../lib/overview-format";
import { EXPLORE_DEFAULT_LAYOUT, exploreHash, graphFrom, navigate, parseGraphParams, pushGraphHash, replaceExploreParams } from "../../router";
import { GraphView } from "../graph/GraphView";
import { pathRouteWith } from "../path/path-ends";

export function ExplorePage({ center }: { center?: string }) {
  useRoute();
  const unavailable = apiUnavailableReason();
  const overview = useApiQuery(unavailable ? null : "explore-overview", fetchOverview);
  const data = overview.status === "ready" ? overview.data : undefined;
  const year = latestFiscalYear(data?.ministries ?? []);
  const ministries = ministriesForFiscalYear(data?.ministries ?? [], year)
    .sort((a, b) => displayName(a).localeCompare(displayName(b), "ja"));
  const initialMinistry = [...ministries].sort((a, b) => b.project_count - a.project_count || a.id_path.localeCompare(b.id_path))[0];
  const idPath = center ?? initialMinistry?.id_path;
  const detail = useApiQuery(!unavailable && idPath ? idPath : null, () => entityDetail(idPath!));
  const entity: EntityRef | undefined = detail.status === "ready" && detail.data ? detail.data : undefined;
  const params = parseGraphParams(location.hash, { defaultLayout: EXPLORE_DEFAULT_LAYOUT });

  const from = graphFrom();

  const panel = (
    <div className="jg-panel">
      <div className="jg-stack jg-stack--3">
        {entity ? <div><TypeBadge type={entity.type} /></div> : null}
        <h1 className="jg-panel__title">{entity ? `${displayName(entity)}のつながり` : "つながりを辿る"}</h1>
        <p className="jg-sm jg-ink2">点を押すと、その点を中心にした図に切り替わり、内容と出典が出ます。</p>
      </div>
      {unavailable ? <ErrorBox>{unavailable}</ErrorBox> : null}
      {!unavailable && overview.status === "error" ? <ErrorBox>府省の一覧をいま取得できません。対象のURLがあれば、その図は表示できます。</ErrorBox> : null}
      {!unavailable && !idPath && overview.status === "loading" ? <Loading label="府省の一覧を読み込み中" /> : null}
      {!unavailable && !idPath && data ? <Empty>入口となる府省が記録されていません。</Empty> : null}
      {!unavailable && idPath && detail.status === "loading" ? <Loading label="対象を読み込み中" /> : null}
      {detail.status === "error" ? <ErrorBox>対象をいま取得できません。ページを再読み込みするか、別の府省を選んでください。</ErrorBox> : null}
      {idPath && detail.status === "ready" && detail.data === null ? <Empty>この対象は見つかりませんでした。別の府省を選んでください。</Empty> : null}
      {entity && idPath ? (
        <button type="button" className="jg-btn jg-btn--primary" onClick={() => navigate({ name: "entity", idPath })}>
          詳細ページを開く
        </button>
      ) : null}
      {ministries.length ? (
        <label className="jg-panel__field">
          入口の府省
          <select value={ministries.some((m) => m.id_path === idPath) ? idPath : ""}
            onChange={(e) => navigate({ name: "explore", center: e.target.value })}>
            <option value="" disabled>府省以外を表示中</option>
            {ministries.map((m) => <option key={m.id_path} value={m.id_path}>{displayName(m)}</option>)}
          </select>
        </label>
      ) : null}
      <div className="jg-panel__fine">
        {ministries.length ? (
          <p>{year}年度の予算集計に現れる府省から選べます。{!center ? "最初は、記録された事業が最も多い府省を表示します。" : ""}</p>
        ) : null}
        {entity ? (
          <p>
            この対象から深さ{params.depth}の範囲です。KG全体ではありません。
            {params.layout === "organic" ? "点の大きさは、取得したつながりの本数です。" : ""}
            記録がないことは、現実に関係がないことを意味しません。
          </p>
        ) : null}
      </div>
    </div>
  );

  return (
    <GraphView
      frame="full"
      panel={panel}
      // 図は id だけで引ける。名前が届くのを待つと、切り替えが2回分遅くなる。
      center={!unavailable && idPath ? { id_path: idPath } : undefined}
      params={params}
      onParamsChange={(next) => { if (idPath) replaceExploreParams(idPath, next); }}
      onRecenter={(next, name) => pushGraphHash(exploreHash(next, { ...params, selected: next, types: [], predicates: [] }), name)}
      back={from ? { label: from, onBack: () => history.back() } : undefined}
      onUseAsPathEnd={(end, next) => navigate(pathRouteWith(end, next))}
    />
  );
}
