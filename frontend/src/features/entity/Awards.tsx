// 補助金等の交付決定の表(裁定B144)。決定には名前が無いので、`Relationships` ではなく、
// 応答の `subsidy_awards` にある中身を並べる。**金額の合計は出さない。**
import { useState, type JSX } from "react";
import type { AwardSummary, EntityDetailResponse } from "../../api/client";
import { Caveat, Section } from "../../components/ui";
import { formatAmountFull } from "../../format";
import { NO_LABEL } from "../../lib/display-name";
import { awardYear } from "../../lib/subsidies";
import { navigate, routeToHash } from "../../router";
import { countLabel, emptyLabelFor, incomingTotal, relationshipsOfType } from "./entity-model";

const ROWS_AT_FIRST = 15;

function EntityLink({ idPath, children }: { idPath: string; children: string }): JSX.Element {
  return (
    <a
      href={routeToHash({ name: "entity", idPath })}
      onClick={(e) => {
        e.preventDefault();
        navigate({ name: "entity", idPath });
      }}
    >
      {children}
    </a>
  );
}

interface Row {
  readonly idPath: string;
  readonly award: AwardSummary;
}

export function Awards({
  entity,
  predicate,
  hide,
}: {
  entity: EntityDetailResponse;
  predicate: "awardedTo" | "underProgram" | "inDisclosure" | "chargedTo";
  /** このページ自身を指すので、並べても意味の無い列。 */
  hide?: "program" | "recipient";
}): JSX.Element | null {
  const [all, setAll] = useState(false);
  const total = incomingTotal(entity, "SubsidyAward", predicate);
  if (total === 0) return null;

  const rows: Row[] = relationshipsOfType(entity, "SubsidyAward", { predicate, direction: "incoming" }).flatMap((r) => {
    const award = entity.subsidy_awards?.[r.related.id];
    return award ? [{ idPath: r.related.id_path, award }] : [];
  });
  const shown = all ? rows : rows.slice(0, ROWS_AT_FIRST);
  const years = [...new Set(shown.map((r) => awardYear(r.idPath)))];

  return (
    <Section
      title="補助金等の交付決定"
      count={countLabel(rows.length, total)}
      note="府省が公表した資料の1行を1件としています。新しい年度から、額の大きい順に並べています。"
    >
      {rows.length === 0 ? (
        <p className="jg-sm jg-muted">{emptyLabelFor(total, "")}</p>
      ) : (
        <div className="jg-stack jg-stack--5">
          {years.map((year) => (
            <div key={year} className="jg-stack jg-stack--2">
              <h3 className="jg-h3">{year}年度の資料</h3>
              <div className="jg-scroll-x">
                <table className="jg-table entity-awards">
                  <thead>
                    <tr>
                      <th scope="col">決定の日</th>
                      {/* 狭い画面でも金額が見えるように、名前より前に置く */}
                      <th scope="col" className="jg-table__num">交付決定額</th>
                      {hide === "program" ? null : <th scope="col">補助金等</th>}
                      {hide === "recipient" ? null : <th scope="col">交付先</th>}
                      <th scope="col"><span className="jg-sr">この決定</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.filter((r) => awardYear(r.idPath) === year).map(({ idPath, award }) => (
                      <tr key={idPath}>
                        <td className="jg-num entity-awards__day">{award.decided_on ?? "記載なし"}</td>
                        <td className="jg-table__num jg-num">
                          {formatAmountFull(award.amount)}
                          {award.amount_before_change === null ? null : (
                            <span className="jg-xs jg-muted entity-awards__before">
                              変更前 {formatAmountFull(award.amount_before_change)}
                            </span>
                          )}
                        </td>
                        {hide === "program" ? null : (
                          <td><EntityLink idPath={award.program.id_path}>{award.program.label ?? NO_LABEL}</EntityLink></td>
                        )}
                        {hide === "recipient" ? null : (
                          <td><EntityLink idPath={award.recipient.id_path}>{award.recipient.label ?? NO_LABEL}</EntityLink></td>
                        )}
                        <td className="entity-awards__more"><EntityLink idPath={idPath}>資料と科目</EntityLink></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
          {rows.length > ROWS_AT_FIRST ? (
            <button type="button" className="jg-btn jg-btn--quiet jg-btn--sm" onClick={() => setAll(!all)}>
              {all ? "折りたたむ" : `すべて見る(${rows.length}件)`}
            </button>
          ) : null}
        </div>
      )}
      <Caveat>
        合計は出していません。変更の決定を、変更後の全額でもう1件載せる府省があるためです。行政事業レビューの支出と同じお金も含みます。
        載せているのは一部の府省の、法人番号のある交付先だけです(<EntityOfficesLink />)。ここに無いことは、交付が無かったことを意味しません。
      </Caveat>
    </Section>
  );
}

function EntityOfficesLink(): JSX.Element {
  return (
    <a
      href={routeToHash({ name: "data" })}
      onClick={(e) => {
        e.preventDefault();
        navigate({ name: "data" });
      }}
    >
      載せている府省
    </a>
  );
}
