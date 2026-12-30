// 出典・個人情報の扱い・ソースコードへの行き先。
// **どの画面からも1回で行けるようにする(裁定B130)。** 図の画面では、広ければ隅の
// 1行に、狭ければカードの終わりに出す。
import type { JSX } from "react";
import { routeToHash } from "../router";

export const REPO_URL = "https://github.com/nomhiro/japan-government-kg";

export function LegalLinks(): JSX.Element {
  return (
    <>
      <a href={routeToHash({ name: "data" })}>出典とライセンス</a>
      <a href={routeToHash({ name: "privacy" })}>個人情報の扱い</a>
      <a href={REPO_URL} target="_blank" rel="noopener noreferrer">ソースコード</a>
    </>
  );
}
