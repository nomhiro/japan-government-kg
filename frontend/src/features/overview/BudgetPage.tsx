// 予算・資金の流れ(裁定B103の集計)。トップの折りたたみから独立させた(裁定B136)。
//
// **お金を前面に出さない(裁定B116)。** トップは活動・制度・組織の地図にし、
// 予算はここへ来た人にだけ見せる。
//
// **数字の規律。** ここに出す数字は`/overview`(=CQの答え)だけ。コンポーネントは
// 別の集計をしない——`overview-format.ts`の関数だけを通す(裁定B103)。
import { useEffect, type JSX } from "react";
import { apiUnavailableReason, fetchOverview } from "../../api/client";
import { useApiQuery } from "../../api/useApiQuery";
import { Band, Empty, ErrorBox, Loading, Section } from "../../components/ui";
import {
  distinctSheetYears,
  latestFiscalYear,
  latestSheetRows,
  ministriesForFiscalYear,
  OVERVIEW_UNAVAILABLE_TEXT,
} from "../../lib/overview-format";
import { Entrances } from "./Entrances";
import { FlowStages } from "./FlowStages";
import { Hero } from "./Hero";
import { History } from "./History";
import { MinistryTreemap } from "./MinistryTreemap";
import { RecipientMix } from "./RecipientMix";
import "./overview.css";

export function BudgetPage(): JSX.Element {
  const unavailable = apiUnavailableReason();
  const query = useApiQuery(unavailable ? null : "overview", fetchOverview);

  useEffect(() => {
    // 利用者には内部事情(503・起動時の集約)を出さないが、調査できるように
    // コンソールには実際の例外を出す。
    if (query.status === "error") console.error("予算の画面(/overview)の取得に失敗した", query.error);
  }, [query.status, query.error]);

  const data = query.status === "ready" ? query.data : undefined;
  const fiscalYear = latestFiscalYear(data?.ministries ?? []);
  const currentMinistries = ministriesForFiscalYear(data?.ministries ?? [], fiscalYear);

  const history = latestSheetRows(data?.budget_and_execution ?? []);
  const sheetNote = fiscalYear !== null ? `${fiscalYear}年度のレビューシート` : undefined;

  return (
    <div className="jg-doc jg-top">
      <Band wide>
        <h1 className="jg-h1 jg-top__title">予算・資金の流れ</h1>
      </Band>
      {unavailable ? <Band wide><ErrorBox>{unavailable}</ErrorBox></Band> : null}
      {query.status === "loading" ? <Band wide><Loading label="予算の集計を読み込み中" /></Band> : null}
      {query.status === "error" ? <Band wide><ErrorBox>{OVERVIEW_UNAVAILABLE_TEXT}</ErrorBox></Band> : null}
      {data ? (
        <>
      <Band wide>
        <Hero
          fiscalYear={fiscalYear}
          currentMinistries={currentMinistries}
          budgetAndExecution={history}
          sheetYears={distinctSheetYears(data.budget_and_execution)}
          governmentPaid={data.government_paid}
          releaseFreshness={data.release_freshness}
          naiveSumVsEntryOnly={data.naive_sum_vs_entry_only}
          typeCounts={data.type_counts}
          sources={data.sources}
          computedAt={data.computed_at}
        />
      </Band>

      <Band wide sunken>
        <Section
          title="府省ごとの予算額"
          note={fiscalYear !== null ? `${fiscalYear}年度` : undefined}
        >
          {currentMinistries.length === 0 ? (
            <Empty>府省ごとの予算額のデータがありません。</Empty>
          ) : (
            <MinistryTreemap ministries={currentMinistries} fiscalYear={fiscalYear} sources={data.sources} />
          )}
        </Section>
      </Band>

      <Band wide>
        <Section
          title="資金の流れ"
          note={`同じお金が、段を経て記録されています。${sheetNote ? `（${sheetNote}）` : ""}`}
        >
          <FlowStages rows={data.money_through_stages} sources={data.sources} />
        </Section>
      </Band>

      <Band wide>
        <Section title="年度の推移">
          <History
            budgetAndExecution={history}
            requestExactlyGranted={data.request_exactly_granted}
            sources={data.sources}
          />
        </Section>
      </Band>

      <Band wide>
        <Section title="支払先はどこまで特定できているか" note={sheetNote}>
          <RecipientMix rows={data.recipient_identification} sources={data.sources} />
        </Section>
      </Band>

      <Band wide sunken>
        <Section title="つながりを辿る">
          <Entrances />
        </Section>
      </Band>
        </>
      ) : null}
    </div>
  );
}
