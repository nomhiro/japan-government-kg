// 補助金等(`SubsidyProgram`)・公表資料(`SubsidyDisclosure`)・科目(`BudgetItem`)・
// 交付決定(`SubsidyAward`)の本体(裁定B144)。
import type { JSX } from "react";
import type { EntityDetailResponse } from "../../../api/client";
import { Section, Stat } from "../../../components/ui";
import { formatAmountFull } from "../../../format";
import { Awards } from "../Awards";
import { firstAttributeValue, omitRelationshipTypes, relationshipsOfType } from "../entity-model";
import { Relationships } from "../Relationships";

function Count({ label, value }: { label: string; value: string | undefined }): JSX.Element {
  return <Stat label={label} value={value === undefined ? "—" : Number(value).toLocaleString("ja-JP")} unit="行" />;
}

export function SubsidyBody({ entity }: { entity: EntityDetailResponse }): JSX.Element {
  const candidates = relationshipsOfType(entity, "BudgetProject", { predicate: "usedByProject", direction: "outgoing" });
  const amount = firstAttributeValue(entity, "awardAmount")?.value;
  const before = firstAttributeValue(entity, "amountBeforeChange")?.value;
  const rest = omitRelationshipTypes(entity.relationships, ["SubsidyAward", "BudgetProject"]);

  return (
    <div className="jg-stack jg-stack--7">
      {entity.type === "SubsidyAward" && amount !== undefined ? (
        <div className="jg-grid jg-grid--3">
          <Stat
            label="交付決定額"
            value={formatAmountFull(Number(amount))}
            note={before === undefined ? undefined : `変更前 ${formatAmountFull(Number(before))}`}
          />
          <Stat label="決定の日" value={firstAttributeValue(entity, "decidedOn")?.value ?? "記載なし"} />
        </div>
      ) : null}

      {entity.type === "SubsidyDisclosure" ? (
        <Section
          title="この資料の行"
          note="法人番号が無い、正しくない、または金額の無い行は、件数だけを数えて載せていません。個人への交付を含むことがあるためです。"
        >
          <div className="jg-grid jg-grid--3">
            <Count label="資料にある行" value={firstAttributeValue(entity, "rowsPublished")?.value} />
            <Count label="載せていない行" value={firstAttributeValue(entity, "rowsNotShown")?.value} />
          </div>
        </Section>
      ) : null}

      {entity.type === "SubsidyProgram" ? <Awards entity={entity} predicate="underProgram" hide="program" /> : null}
      {entity.type === "SubsidyDisclosure" ? <Awards entity={entity} predicate="inDisclosure" /> : null}
      {entity.type === "BudgetItem" ? <Awards entity={entity} predicate="chargedTo" /> : null}

      {candidates.length > 0 ? (
        <Section
          title="同じ科目を使う事業(候補)"
          count={`${candidates.length}件`}
          note="行政事業レビューで、同じ府省が同じ名前の科目を使っている事業です。この事業から補助金が出たことを示すものではありません。"
        >
          <Relationships relationships={{ BudgetProject: candidates }} />
        </Section>
      ) : null}

      {Object.keys(rest).length > 0 ? (
        <Section title={entity.type === "SubsidyAward" ? "この決定" : "その他の関係"}>
          <Relationships relationships={rest} />
        </Section>
      ) : null}
    </div>
  );
}
