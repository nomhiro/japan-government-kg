// 集めている資料と、個人情報の扱い(#/privacy)。
//
// **文面は所有者が承認したものである(裁定B130・B134・B140)。** 言い回しの都合で変えない。
// 実際の運用(公開しないもの、保存する場所、期限)が変わったら、先にここを直す。
import type { JSX } from "react";
import { Band, Section } from "../../components/ui";

const CONTACT = "info@norr-tech.com";
const PUBLISHED_ON = "2026年12月27日";
const UPDATED_ON = "2026年12月31日";

export function PrivacyPage(): JSX.Element {
  return (
    <Band reading>
      <Section page title="集めている資料と、個人情報の扱い">
        <div className="jg-stack jg-stack--7">
          <p>
            このサイトは、国の機関が公開している資料(行政事業レビュー、補助金等の交付決定、法令、法人番号、組織の資料、政治資金収支報告書)を集め、保存しています。政府による公式のサイトではありません。
          </p>
          <div className="jg-stack jg-stack--3">
            <h3 className="jg-h3">使う目的</h3>
            <p>
              政府の活動と政治資金の記録を作って公開すること、出典を確かめること、誤りを直すこと、訂正や削除の求めに対応することに使います。
            </p>
          </div>
          <div className="jg-stack jg-stack--3">
            <h3 className="jg-h3">含まれることがある個人情報</h3>
            <p>
              資料には、国の担当者や個人の支払先の氏名、文章の中の氏名や所在地が含まれることがあります。政治資金収支報告書には、寄附をした人などの氏名、住所、職業が含まれます。
            </p>
          </div>
          <div className="jg-stack jg-stack--3">
            <h3 className="jg-h3">公開しないもの</h3>
            <p>
              担当者の氏名と、個人の氏名かもしれない支払先の名前は公開しません。支払いの金額と出典は公開します。規則と検査で取り除いていますが、漏れが残ることがあります。見つけた場合はお知らせください。政治資金収支報告書は、今は保存だけをしていて、公開していません。今後、記録を作って公開する場合も、寄附をした個人の情報は公開しません。
            </p>
          </div>
          <div className="jg-stack jg-stack--3">
            <h3 className="jg-h3">保存のしかた</h3>
            <p>
              元の資料は公開せず、運営者だけが読める場所に保存しています。保存には、米国の会社であるMicrosoftとGoogleのクラウドを使っています。Microsoftの保存場所は日本国内です。Googleの保存場所の国は、運営者には特定できません。
            </p>
          </div>
          <div className="jg-stack jg-stack--3">
            <h3 className="jg-h3">お問い合わせ</h3>
            <p>
              開示、訂正、利用の停止、削除の求めと苦情は、<a href={`mailto:${CONTACT}`}>{CONTACT}</a>{" "}
              で受け付けます。手数料はかかりません。対象のページのURLと、求める内容をお書きください。ご本人であることの確認をお願いする場合があります。受け付けた後、該当する表示をいったん外し、2週間以内を目安に結果をお知らせします。運営者の名称と住所、安全管理の内容は、お求めに応じて遅滞なくお答えします。
            </p>
          </div>
          <p className="jg-sm jg-muted">公開日: {PUBLISHED_ON}(更新: {UPDATED_ON})</p>
        </div>
      </Section>
    </Band>
  );
}
