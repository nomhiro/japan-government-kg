// 府省(`Ministry` / `GovernmentOrgan` / `AbolishedGovernmentOrgan`)の本体。
// 所管する予算事業の一覧を表で。廃止機関なら後継機関を目立たせる。
import type { JSX } from "react";
import type { EntityDetailResponse } from "../../../api/client";
import { Section } from "../../../components/ui";
import { typeLabel } from "../../../labels";
import { navigate, routeToHash } from "../../../router";
import {
  countLabel,
  displayLabel,
  emptyLabelFor,
  incomingTotal,
  omitRelationshipTypes,
  relationshipsOfType,
} from "../entity-model";
import { Awards } from "../Awards";
import { Relationships } from "../Relationships";

// 後継になり得る型。APIは最も具体的な型で返すので、府省なら`Ministry`になる。
const SUCCESSOR_TYPES = ["Ministry", "GovernmentOrgan", "AbolishedGovernmentOrgan"] as const;

// この府省が公表した物。資料、補助金等、科目の順に見せる。
const SUBSIDY_GROUPS = ["SubsidyDisclosure", "SubsidyProgram", "BudgetItem"] as const;

export function MinistryBody({ entity }: { entity: EntityDetailResponse }): JSX.Element {
  const budgetProjects = relationshipsOfType(entity, "BudgetProject", {
    predicate: "ministry",
    direction: "incoming",
  });
  const budgetProjectTotal = incomingTotal(entity, "BudgetProject", "ministry");
  const isAbolished = entity.type === "AbolishedGovernmentOrgan";
  const successors = isAbolished
    ? SUCCESSOR_TYPES.flatMap((t) => relationshipsOfType(entity, t, { predicate: "succeededBy", direction: "outgoing" }))
    : [];

  const published = SUBSIDY_GROUPS.map((type) => ({
    type,
    rows: relationshipsOfType(entity, type, { predicate: "grantingMinistry", direction: "incoming" }),
    total: incomingTotal(entity, type, "grantingMinistry"),
  })).filter((g) => g.total > 0);

  // 後継の節に出した関係だけを除く。型ごと除くと、同じ型の別の関係まで消える。
  const shownAsSuccessor = new Set(successors);
  const rest = Object.fromEntries(
    Object.entries(omitRelationshipTypes(entity.relationships, ["BudgetProject", "SubsidyAward", ...SUBSIDY_GROUPS]))
      .map(([t, rs]) => [t, rs.filter((r) => !shownAsSuccessor.has(r))] as const)
      .filter(([, rs]) => rs.length > 0),
  );

  return (
    <div className="jg-stack jg-stack--7">
      {isAbolished ? (
        <Section title="後継機関" count="この機関は廃止されています">
          {successors.length > 0 ? (
            <ul className="jg-stack jg-stack--2">
              {successors.map((r) => (
                <li key={r.related.id_path}>
                  <a
                    href={routeToHash({ name: "entity", idPath: r.related.id_path })}
                    onClick={(e) => {
                      e.preventDefault();
                      navigate({ name: "entity", idPath: r.related.id_path });
                    }}
                  >
                    {displayLabel(r.related)}
                  </a>
                </li>
              ))}
            </ul>
          ) : (
            <p className="jg-sm jg-muted">後継機関は記録されていません。</p>
          )}
        </Section>
      ) : null}

      <Section
        title="所管する予算事業"
        count={countLabel(budgetProjects.length, budgetProjectTotal)}
        note="同じ事業も、レビューシートの年度ごとに1件と数えています。"
      >
        <Relationships
          relationships={{ BudgetProject: budgetProjects }}
          emptyLabel={emptyLabelFor(budgetProjectTotal, "所管する予算事業は記録されていません。")}
        />
      </Section>

      {published.length > 0 ? (
        <Section
          title="公表した補助金等"
          count={published.map((g) => `${typeLabel(g.type)} ${countLabel(g.rows.length, g.total)}`).join("、")}
          note="名前は資料の書き方のままです。書き方が違えば、別の補助金等として数えています。"
        >
          {published.map((g) => (
            <Relationships
              key={g.type}
              relationships={{ [g.type]: g.rows }}
              emptyLabel={emptyLabelFor(g.total, "")}
            />
          ))}
        </Section>
      ) : null}

      {/* 国の機関も、ほかの府省から補助金を受けることがある。 */}
      <Awards entity={entity} predicate="awardedTo" hide="recipient" />

      {Object.keys(rest).length > 0 ? (
        <Section title="その他の関係">
          <Relationships relationships={rest} />
        </Section>
      ) : null}
    </div>
  );
}
