// 右カラム: 選択したノードの詳細(裁定B106)。
// `/entity/{id_path}`の取得はここでは行わない —— 同じ応答を`GraphView`が
// 「この型の先を展開」の材料としても使うため、取得は`GraphView`に1本化し、
// 結果(`QueryState`)だけをここに渡す(重複フェッチを避ける)。
import type { JSX } from "react";
import type { EntityDetailResponse } from "../../api/client";
import type { QueryState } from "../../api/useApiQuery";
import { enumValueLabel, predicateLabel, typeLabel } from "../../labels";
import { axisBgVarForType, axisColorVarForType } from "../../lib/ontology-view";
import { Amount, SourceNote } from "../../components/ui";
import { CloseButton } from "../map/MapParts";
import type { PathEnd } from "../path/path-ends";
import type { PlacedNode } from "./types";
import { displayLabel } from "./graph-model";

/** 金額の述語は丸めて出し、正確な値を title と読み上げに添える(`Amount`)。 */
const AMOUNT_PREDICATES = new Set([
  "amount_jpy",
  "budgetAmount",
  "initialBudget",
  "supplementaryBudget",
  "carriedOverFromPreviousYear",
  "reserveFund",
  "totalBudgetAvailable",
  "executedAmount",
  "carriedOverToNextYear",
  "nextYearRequest",
]);

function AttributeValueText({ predicate, value }: { predicate: string; value: string }): JSX.Element {
  if (AMOUNT_PREDICATES.has(predicate)) {
    const n = Number(value);
    if (Number.isFinite(n)) return <Amount yen={n} />;
  }
  return <>{enumValueLabel(predicate, value)}</>;
}

export interface InspectorProps {
  readonly node: PlacedNode | null;
  readonly isCenter: boolean;
  readonly detail: QueryState<EntityDetailResponse | null>;
  /** すでにグラフに足した関係の型キー(このノードについて)。 */
  readonly expandedTypes: ReadonlySet<string>;
  readonly onExpandType: (typeKey: string) => void;
  readonly onRecenter: (idPath: string) => void;
  readonly onOpenDetail: (idPath: string) => void;
  readonly onUseAsPathEnd?: (end: PathEnd, idPath: string) => void;
  readonly onClose: () => void;
}

export function Inspector(props: InspectorProps): JSX.Element | null {
  const { node, isCenter, detail, expandedTypes, onExpandType, onRecenter, onOpenDetail, onUseAsPathEnd, onClose } = props;

  if (!node) {
    return null;
  }

  return (
    <aside className="jg-graph-inspector" aria-label="選んだ記録の詳細">
      <div className="jg-graph-inspector__head">
        <span
          className="jg-badge"
          style={{ color: axisColorVarForType(node.type), background: axisBgVarForType(node.type) }}
        >
          {typeLabel(node.type)}
        </span>
        {isCenter ? <span className="jg-graph-inspector__center-tag">中心</span> : null}
        <CloseButton label="詳細を閉じる" onClick={onClose} />
      </div>
      <h2 className="jg-graph-inspector__title">{displayLabel(node)}</h2>
      <p className="jg-sm jg-muted">
        図の中で{node.degree}件とつながっています。
        {node.hasMore ? "ほかにもつながりがあります。" : ""}
      </p>

      <div className="jg-graph-inspector__actions">
        {/* 主な動きは1つだけ塗る。いま中心の点なら、詳しいページがそれになる。 */}
        {!isCenter ? (
          <button type="button" className="jg-btn jg-btn--primary" onClick={() => onRecenter(node.idPath)}>
            ここを中心にする
          </button>
        ) : null}
        <button type="button" className={`jg-btn${isCenter ? " jg-btn--primary" : ""}`} onClick={() => onOpenDetail(node.idPath)}>
          詳細ページを開く
        </button>
        {onUseAsPathEnd ? (
          <>
            <button type="button" className="jg-btn" onClick={() => onUseAsPathEnd("from", node.idPath)}>経路の始点にする</button>
            <button type="button" className="jg-btn" onClick={() => onUseAsPathEnd("to", node.idPath)}>経路の終点にする</button>
          </>
        ) : null}
      </div>

      {detail.status === "loading" ? <p className="jg-sm jg-muted" role="status">読み込み中…</p> : null}
      {detail.status === "error" ? (
        <p className="jg-sm jg-error" role="alert">
          属性・関係を取得できませんでした({detail.error.message})
        </p>
      ) : null}
      {detail.status === "ready" && detail.data === null ? (
        <p className="jg-sm jg-muted">詳細が見つかりませんでした。</p>
      ) : null}

      {detail.status === "ready" && detail.data ? (
        <InspectorDetail detail={detail.data} expandedTypes={expandedTypes} onExpandType={onExpandType} />
      ) : null}
    </aside>
  );
}

function InspectorDetail({
  detail,
  expandedTypes,
  onExpandType,
}: {
  detail: EntityDetailResponse;
  expandedTypes: ReadonlySet<string>;
  onExpandType: (typeKey: string) => void;
}): JSX.Element {
  const attributeKeys = Object.keys(detail.attributes).sort();
  const relationshipTypeKeys = Object.keys(detail.relationships).sort();

  return (
    <>
      {attributeKeys.length > 0 ? (
        <section className="jg-graph-inspector__section">
          <h3 className="jg-h3">記録されている内容</h3>
          <dl className="jg-graph-inspector__attrs">
            {attributeKeys.map((pred) => (
              <div key={pred} className="jg-graph-inspector__attr">
                <dt>{predicateLabel(pred)}</dt>
                <dd>
                  {/* **出典を値ごとに繰り返さない。** 節の下に1行でまとめる
                      (`SourceNote`)。旧実装は1つの値のうしろに
                      「(一次資料 (取得: … / 公共データ利用規約…))」を毎回付け、
                      出典が値より長くなっていた。 */}
                  {detail.attributes[pred]?.map((av, i) => (
                    <span key={i} className="jg-graph-inspector__val">
                      {i > 0 ? "、" : ""}
                      <AttributeValueText predicate={pred} value={av.value} />
                    </span>
                  )) ?? null}
                </dd>
              </div>
            ))}
          </dl>
        </section>
      ) : null}

      {relationshipTypeKeys.length > 0 ? (
        <section className="jg-graph-inspector__section">
          <h3 className="jg-h3">この先のつながり</h3>
          <ul className="jg-graph-inspector__rel-list">
            {relationshipTypeKeys.map((typeKey) => {
              const group = detail.relationships[typeKey] ?? [];
              const added = expandedTypes.has(typeKey);
              return (
                <li key={typeKey}>
                  {/* 押したあと `disabled` にすると、キーボードの居場所が失われる。 */}
                  <button type="button" aria-disabled={added} onClick={() => { if (!added) onExpandType(typeKey); }}>
                    <span>{typeLabel(typeKey)}</span>
                    <span className="jg-graph-inspector__rel-count">
                      {group.length}件{added ? "を図に追加済み" : "を図に足す"}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
          {detail.relationships_truncated ? (
            <p className="jg-sm jg-muted">
              関係が{detail.relationships_limit}件を超えています。先頭{detail.relationships_limit}件までです。
            </p>
          ) : null}
        </section>
      ) : null}

      <SourceNote graphs={detail.graphs} />
    </>
  );
}
