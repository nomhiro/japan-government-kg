// エンティティ画面全体(型で分岐)。裁定: 全ての型を同じ属性表で見せない。
//
// **主内容は `.jg-grid--sidebar`**: 本体(グラフ+型別の節)+サイド(事実+出典)。
// グラフは折りたたまず、説明文で下に押し出さない——グラフの見出しの直後に
// 描き、注記(`Caveat`)はグラフの**下**に置く。
//
// **`GraphView`(`features/graph/`)は別のエージェントが同時に実装している。**
// ここでは契約(`GraphViewProps`)だけを前提に呼び出す。まだ存在しない間は
// ビルドが通らないので、このファイルのテストは呼び出し側のロジックだけを
// `GraphView`をモックして検査する(`EntityPage.test.tsx`)。
import { useState, type JSX } from "react";
import { entityDetail, type EntityRef } from "../../api/client";
import { ENTITY_RELATIONSHIPS_LIMIT } from "../../api/limits";
import { useApiQuery } from "../../api/useApiQuery";
import { pageTitle, useDocumentTitle } from "../../app/document-title";
import { useRoute } from "../../app/useRoute";
import { Band, Caveat, ErrorBox, Loading, Truncation } from "../../components/ui";
import { predicateLabel, typeLabel } from "../../labels";
import { GraphView } from "../graph/GraphView";
import { pathRouteWith } from "../path/path-ends";
import { entityHash, graphFrom, navigate, parseGraphParams, pushGraphHash, replaceGraphParams, routeToHash, type GraphLayout, type GraphParams } from "../../router";
import { EntityHeader } from "./EntityHeader";
import { FactsPanel } from "./FactsPanel";
import { breadcrumbMinistryRef, countLabel, graphCaveatText, kindOf, unfetchedIncoming } from "./entity-model";
import { ExpenditureBody } from "./kinds/ExpenditureBody";
import { GenericBody } from "./kinds/GenericBody";
import { LawBody } from "./kinds/LawBody";
import { MinistryBody } from "./kinds/MinistryBody";
import { OrganizationBody } from "./kinds/OrganizationBody";
import { ProjectBody } from "./kinds/ProjectBody";
import { SubsidyBody } from "./kinds/SubsidyBody";
import "./entity.css";
import { displayName, displayNameWithYear } from "../../lib/display-name";

export function EntityPage({ idPath }: { idPath: string }): JSX.Element {
  // ハッシュの変化(グラフの状態。深さ・並べ方・軸の絞り込み・選択)を
  // 購読するためだけに呼ぶ——戻り値の`Route`は使わない(`parseGraphParams`を
  // 毎回のレンダーで直接読む)。
  useRoute();

  const [limit, setLimit] = useState<number | undefined>(undefined);
  const queryKey = `${idPath}::${limit ?? "default"}`;
  const state = useApiQuery(queryKey, () => entityDetail(idPath, limit));

  // タブの名前をこのエンティティの表示名にする(`AppShell` は entity の題を
  // 書かない。document-title.ts 参照)。**表示名はAPIの `label` だけを使う**
  // ——無ければ `(表示名なし)` と言う(裁定B78/B88)。
  useDocumentTitle(
    pageTitle(
      state.status === "loading"
        ? "読み込み中"
        : state.status === "error"
          ? "読み込みに失敗しました"
          : state.data === null
            ? "見つかりませんでした"
            : displayNameWithYear(state.data),
    ),
  );

  if (state.status === "loading") {
    return (
      <Band>
        <Loading label="エンティティを読み込み中" />
      </Band>
    );
  }

  if (state.status === "error") {
    return (
      <Band>
        <ErrorBox>読み込みに失敗しました: {state.error.message}</ErrorBox>
      </Band>
    );
  }

  const entity = state.data;
  if (entity === null) {
    return (
      <Band>
        <ErrorBox>このエンティティは見つかりませんでした。</ErrorBox>
        <p className="jg-sm">
          <a
            href={routeToHash({ name: "top" })}
            onClick={(e) => {
              e.preventDefault();
              navigate({ name: "top" });
            }}
          >
            全体を見る
          </a>
        </p>
      </Band>
    );
  }

  const kind = kindOf(entity.type);
  const ministryRef = breadcrumbMinistryRef(entity);
  const centerRef: EntityRef = { id: entity.id, id_path: entity.id_path, label: entity.label, type: entity.type, described_by: entity.described_by };
  // お金の流れを持つ型は左から右へ段で並べ、ほかは点と線で見せる(裁定B136)。
  const defaultLayout: GraphLayout = kind === "project" || kind === "expenditure" ? "lanes" : "organic";
  const graphParams: GraphParams = parseGraphParams(location.hash, { defaultLayout });
  // 図の中だけを先へ辿れる。本文は、このページの対象のまま動かさない(裁定B142)。
  const movedTo = graphParams.center;
  const from = graphFrom();
  const back = from
    ? { label: from, onBack: () => history.back() }
    : movedTo
      // 中心を移したURLを直接開いたときは、戻る履歴が無い。
      ? { label: displayName(entity), onBack: () => replaceGraphParams(idPath, { ...graphParams, center: undefined, selected: undefined }, defaultLayout) }
      : undefined;
  const canLoadMore = entity.relationships_truncated && (limit === undefined || limit < ENTITY_RELATIONSHIPS_LIMIT.max);

  const unfetched = unfetchedIncoming(entity);

  let body: JSX.Element;
  switch (kind) {
    case "ministry":
      body = <MinistryBody entity={entity} />;
      break;
    case "project":
      body = <ProjectBody entity={entity} />;
      break;
    case "organization":
      body = <OrganizationBody entity={entity} />;
      break;
    case "law":
      body = <LawBody entity={entity} />;
      break;
    case "expenditure":
      body = <ExpenditureBody entity={entity} />;
      break;
    case "subsidy":
      body = <SubsidyBody entity={entity} />;
      break;
    default:
      body = <GenericBody entity={entity} />;
      break;
  }

  return (
    <>
      <EntityHeader entity={entity} idPath={idPath} kind={kind} ministryRef={ministryRef} />

      {/* **グラフは独立した全幅の帯に置く。** サイドの「事実」とグラフ自身の
          インスペクタに挟むと、5レーンの流れ図が幅641pxまで圧され、カードの
          文字が読めなくなる(実ブラウザで確認した)。流れ図は左右方向に読む図なので
          横幅が命であり、この画面で最も広い場所を与える。 */}
      <Band wide>
        <div id="graph" className="jg-stack jg-stack--4 entity-graph-band">
          <h2 className="jg-h2">つながり</h2>
          <GraphView
            frame="inline"
            center={movedTo ? { id_path: movedTo } : centerRef}
            params={graphParams}
            onParamsChange={(next) => replaceGraphParams(idPath, next, defaultLayout)}
            onRecenter={(next, name) => pushGraphHash(
              entityHash(idPath, { ...graphParams, center: next, selected: next, types: [], predicates: [] }, defaultLayout), name)}
            back={back}
            onUseAsPathEnd={(end, nextIdPath) => navigate(pathRouteWith(end, nextIdPath))}
          />
          <Caveat>{graphCaveatText(movedTo ? "generic" : kind)}</Caveat>
        </div>
      </Band>

      <Band wide>
        <div className="jg-grid jg-grid--sidebar entity-layout">
          <div className="jg-stack jg-stack--7 entity-main">
            <Truncation truncated={entity.relationships_truncated} limit={entity.relationships_limit} what="この相手に向かう関係">
              {canLoadMore ? (
                <button
                  type="button"
                  className="jg-btn jg-btn--sm"
                  onClick={() => setLimit(ENTITY_RELATIONSHIPS_LIMIT.max)}
                >
                  もっと見る(上限{ENTITY_RELATIONSHIPS_LIMIT.max}件まで取得)
                </button>
              ) : null}
            </Truncation>
            {unfetched.length > 0 ? (
              <ul className="jg-sm jg-stack jg-stack--1" aria-label="まだ全部は取得していない関係">
                {unfetched.map((t) => (
                  <li key={`${t.predicate}-${t.type}`}>
                    {typeLabel(t.type)}({predicateLabel(t.predicate)}): {countLabel(t.shown, t.total)}
                  </li>
                ))}
              </ul>
            ) : null}

            {body}
          </div>
          <FactsPanel entity={entity} />
        </div>
      </Band>
    </>
  );
}
