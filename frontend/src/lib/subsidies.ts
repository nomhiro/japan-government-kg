// 補助金等の交付決定(裁定B144)を載せている府省。
//
// `src/jgkg/connectors/subsidies.py` の `OFFICES` と同じ並び。APIはこの一覧を返さないので
// ここに書き、`tests/test_subsidies.py` が食い違いを見つける。
export const SUBSIDY_OFFICES = [
  "内閣府", "内閣官房", "総務省", "財務省", "文部科学省", "厚生労働省", "農林水産省",
  "国土交通省", "環境省", "金融庁", "こども家庭庁",
] as const;

/** 交付決定のURI(`subsidy-award/{資料の年度}/…`)の年度。 */
export function awardYear(idPath: string): string {
  return idPath.split("/")[1] ?? "";
}
