"""支払先の名前のうち、団体と確かめられないものを公開物から外す(裁定B128)。

RSの支払先には、個人の氏名が入ることがある。個人かどうかを名前だけで言い切る
方法は無いので、**団体か総称だと分かるものだけを出し、残りは伏せる**。金額と出典は
残す。判定は決まった語だけで行い、形態素解析は使わない(辞書の版で結果が変わる)。

- 法人番号のある支払先は、法人の名前を出す。RSの表記が団体の形をしておらず、
  登録名とも違うときは、登録名に替える(後ろに個人名が添えられている場合がある)。
- 法人番号の無い支払先は、`is_shown()` が真のものだけを出す。
- 規則で言い切れない総称や部署の名前は、読んで確かめた一覧(`reviewed_names.txt`)と
  全体が一致したときだけ出す(裁定B138)。一覧に無い新しい名前は、伏せる側に入る。
- ブロック名は、支払先の名前をそのまま使っていることが多い。同じ規則を当て、
  仕事の説明と分かるものは残す。
- 役割と資金の流れの説明に、同じ事業で伏せた名前があれば、そこも置き換える。

**N-Quadsのファイルに対して働く。** 前のリリースから据え置いたグラフも含めて、
出荷する最後の形に1回当てれば漏れないようにするため。`publish` が `count_exposed()` で
もう一度確かめる。

件数だけを報告し、名前は出力しない。
"""
import argparse
import json
import os
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

#: 伏せた名前の代わりに置く文字列。
WITHHELD = "（名前は公開していません）"

#: 補助金の交付決定のグラフ(裁定B144)。
SUBSIDY_GRAPH = "/graph/subsidy-awards"

# 「﨑」や「𠮷」のような、基本の範囲の外の漢字も氏名に使われる
_KANJI = "一-鿿々ヶ〆\u3400-\u4dbf\uf900-\ufaff\U00020000-\U0003ffff"
_JA = _KANJI + "ぁ-んァ-ヶー"


def normalize(name: str) -> str:
    """幅、ハイフン、空白をそろえる。"""
    name = unicodedata.normalize("NFKC", name)
    name = re.sub(r"[‐‑‒–—―−ｰ]", "-", name)
    return re.sub(r"\s+", " ", name).strip()


def _alt(words: str) -> str:
    return "|".join(sorted(set(words.split()), key=len, reverse=True))


# ---- 会社と法人の種類 ----
_FORM = (
    r"株式会社|有限会社|合同会社|合資会社|合名会社"
    r"|(?:(?:一般|公益|特例)?(?:社団|財団)|学校|医療|社会福祉|国立大学|公立大学|独立行政|国立研究開発"
    r"|地方独立行政|特定非営利活動|NPO|宗教|弁護士|税理士|監査|特許業務|司法書士|社会保険労務士|農事組合"
    r"|管理組合|職業訓練|更生保護|外国)法人(?:社団|財団)?|有限責任事業組合"
    r"|\((?:株|有|同|資|名|股|一社|一財|公社|公財|特非|国研|地独|独|社福|社|財|大)\)"
)

# ---- 総称 ----
_GENERIC = _alt(
    "職員 農家 個人 企業 事業主 事業者 業者 委員 有識者 専門家 調査員 講師 申請者 研究員 "
    "出張者 参加者 補佐員 日系人 公館 コンサル コンサルタント 自治体 受賞者 授賞者 機関 説明員 "
    "外国人 漁業者 生産者 雇用主 保護司会 専門員 関係者 学生 留学生 会員 研究者 経営体 所有者 "
    "邦人 団体 メディア 媒体 学校 委託先 参与員 参与 弁護士 研究班 相談員 医師 有権者 代理店 "
    "出席者 支出先 レセプション 法律事務所 フェロー 家族 会食 対象者 受給者 研修員 研修生 "
    "付添人 通訳者 通訳 コーディネーター セグメント 出張 民間 補助員 労働者 地権者 都道府県 "
    "市区町村 市町村 各国 求職者 農業者 農林漁業者 入校者 未決 示達 不用額 補足情報ブロック "
    "都府県 府県 指定都市 中核市 矯正施設 地方厚生局 民間企業 民間団体 諸謝金 "
    "事務費 庁費 共通 共通セグメント 法人 施設 コンソーシアム "
    "某 部長 招へい者 デザイナー アドバイザー 受給対象者 被保険者 申請人 役職員 審査員 立替者 建築主 "
    "土地所有者 常勤職員 会議出席者 事業実施主体 実施主体 事業主体 受託事業者 受託者 受注者 外注先 "
    "契約相手方 相手先 広告代理店 請負業者 運送業者 印刷業者 リース事業者 輸入業者 調査業者 検査機関 "
    "港湾管理者 農業委員会 教育委員会 実行委員会 検討会 政令市 政令指定都市 特別区 道府県 都道県 "
    "保健所設置市 地方公共団体 広域連合 交付金 補助金 当初予算 補正予算 繰越予算 一般会計 物件費 調査費 "
    "合計 支出 費用 概算払い 書籍 会議 協定派遣 学位取得型 外国 内国 研究支援 公募 省庁 内部部局 "
    "再委託 共同実施 助成 代表 共同 参考 市町 "
    "一般競争入札 一般競争契約 随意契約 企画競争 総合評価 最低価格 一般管理費 雑役務費 団体営事業"
)
_MODIFIER = _alt(
    "その他 未定 各 国内 海外 現地 在外 本省 地方 外部 非常勤 臨時 期間業務 研究 被災 補助 "
    "間接 旅費 謝金 手当 給与 賃金 人件費 経費 旅行 警察 の 及び および 等 ほか 非公表 非公開 "
    "不開示 匿名 不明 なし 本邦 再委託先 委託"
)
_COUNT = (
    r"(?:約|計|合計|延べ|のべ|外|他|ほか|全)?\s?\d[\d,]*\s?"
    r"(?:名|人|者|社|件|団体|機関|校|か所|箇所|カ所|か国|カ国|回|万円|千円|円|年度|年|月|日"
    r"|県|市|町|村|組合|施設|法人)?(?:分|程度)?"
)
_LETTER = (
    r"(?<![A-Za-z])[A-Z]{1,3}(?:社|者|氏|国|市|県|町|村|校|大学|病院|団体|法人|組合)?(?![A-Za-z])"
)
_SYMBOL = r"[ ・、,。/()\[\]\-~:;&「」『』【】<>○●◯△※*.①-⑳_]"
_GENERIC_ALL = re.compile(rf"(?:{_GENERIC}|{_MODIFIER}|{_COUNT}|{_LETTER}|{_SYMBOL})+")
_GENERIC_ANY = re.compile(
    rf"{_GENERIC}|{_MODIFIER}|(?<![A-Za-z])[A-Z]{{1,3}}(?![A-Za-z])|\d|^-+$"
)

# ---- 国の機関と地名 ----
_MINISTRY = _alt(
    "内閣官房 内閣法制局 内閣府 復興庁 総務省 法務省 外務省 財務省 文部科学省 厚生労働省 "
    "農林水産省 経済産業省 国土交通省 環境省 防衛省 人事院 会計検査院 宮内庁 警察庁 金融庁 "
    "消費者庁 デジタル庁 こども家庭庁 防災庁 国税庁 水産庁 気象庁 林野庁 特許庁 文化庁 "
    "スポーツ庁 観光庁 海上保安庁 中小企業庁 資源エネルギー庁 公安調査庁 出入国在留管理庁 "
    "検察庁 消防庁 原子力規制庁 防衛装備庁 "
    "警視庁 国土地理院"
)
_PREFECTURE = _alt(
    "北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 "
    "東京都 神奈川県 新潟県 富山県 石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 "
    "滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 "
    "香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県"
)
_COUNTRY = _alt(
    "米国 英国 仏国 独国 日本 中国 韓国 台湾 香港 アメリカ イギリス フランス ドイツ イタリア "
    "スペイン ポルトガル オランダ ベルギー スイス オーストリア スウェーデン ノルウェー "
    "デンマーク フィンランド ポーランド チェコ ハンガリー ルーマニア ブルガリア ギリシャ "
    "トルコ ロシア ウクライナ カナダ メキシコ ブラジル アルゼンチン チリ ペルー コロンビア "
    "オーストラリア 豪州 ニュージーランド インド インドネシア マレーシア シンガポール タイ "
    "ベトナム フィリピン ミャンマー カンボジア ラオス バングラデシュ スリランカ ネパール "
    "パキスタン イラン イラク イスラエル ヨルダン エジプト ケニア エチオピア 南アフリカ "
    "ナイジェリア ガーナ タンザニア ウガンダ ルワンダ ザンビア モザンビーク マラウイ モロッコ "
    "チュニジア アルジェリア セネガル コートジボワール カメルーン ジンバブエ ボツワナ ナミビア "
    "アンゴラ マダガスカル スーダン リビア シリア レバノン クウェート オマーン バーレーン イエメン "
    "アフガニスタン ブルネイ 東ティモール ブータン モルディブ キルギス タジキスタン ジョージア "
    "アルメニア アゼルバイジャン ベラルーシ モルドバ リトアニア ラトビア エストニア スロバキア "
    "スロベニア クロアチア セルビア アイルランド アイスランド ルクセンブルク マルタ キプロス "
    "キューバ パナマ コスタリカ グアテマラ ホンジュラス エルサルバドル ニカラグア ドミニカ ハイチ "
    "ジャマイカ エクアドル ボリビア パラグアイ ウルグアイ ベネズエラ フィジー パラオ サモア トンガ "
    "バヌアツ ミクロネシア マーシャル パプアニューギニア UAE 南スーダン ブルキナファソ マリ "
    "チュニジア モンゴル カザフスタン ウズベキスタン サウジアラビア アラブ首長国連邦 カタール"
)
_CITY = _alt(
    "ジュネーブ ニューヨーク パリ ロンドン ワシントン ウィーン ローマ ブリュッセル バンコク 北京 上海 "
    "広州 ソウル 釜山 台北 シドニー メルボルン ジャカルタ マニラ ハノイ ホーチミン デリー ニューデリー "
    "ムンバイ ドバイ ドーハ アブダビ カイロ ナイロビ ヨハネスブルグ サンパウロ メキシコシティ "
    "ロサンゼルス サンフランシスコ シカゴ ボストン ヒューストン シアトル ホノルル トロント バンクーバー "
    "モスクワ ベルリン フランクフルト ミュンヘン デュッセルドルフ ミラノ マドリード バルセロナ "
    "アムステルダム ハーグ コペンハーゲン ストックホルム ヘルシンキ オスロ チューリッヒ クアラルンプール"
)
_PLACE = _alt(
    "東京 大阪 名古屋 京都 関東 関西 近畿 中部 東北 九州 四国 中国 北陸 東海 北海道 沖縄 札幌 "
    "仙台 横浜 神戸 広島 福岡 本店 支店 本社 支社 本部 事務局 代表 代表者 代表機関 代表幹事 "
    "幹事 内 外"
)
_KNOWN_PART = re.compile(
    rf"(?:{_FORM}|{_PREFECTURE}|{_MINISTRY}|{_COUNTRY}|{_CITY}|{_PLACE})+"
)
# 「マリ」のように人の名と重なる国名があるので、国名だけでは公的機関とみなさない
_PUBLIC_BODY = re.compile(
    rf"(?:{_MINISTRY})|(?:{_PREFECTURE})(?:知事)?"
    rf"|(?:在(?:{_COUNTRY})(?:大|大使館|日本国大使館|日本大使館)"
    rf"|(?:{_COUNTRY})(?:共和国|王国|政府|大使館|軍|[^ ]{{0,6}}省))"
    rf"|(?:{_COUNTRY}|{_CITY})事務所"
    r"|(?:国際連合|国連)(?:[^ ]{0,14}(?:計画|機関|機構|基金|事務所|本部|委員会|大学|センター|事務局"
    r"|総会議長室|オフィス|ミッション|条約|[縮計宙]部|サービス部))?"
    r"|国際赤十字・赤新月社連盟|ユネスコ|ユニセフ|グローバルファンド|ユニットエイド|世界食糧計画"
    r"|植物新品種保護国際同盟|(?:OECD|OECD/NEA|IOM|EROPA|UNESCO|UNICEF|APEC|ASEF|ASEAN|WHO|WTO|IAEA)"
)

# =============================================================================
# 規則: 名前を区切り、どの部分も「団体・総称・地名」として説明できるときだけ出す。
# 説明できない部分が1つでも残れば、そこに氏名があるかもしれないので伏せる。
# =============================================================================

_GENERIC_ONE = re.compile(rf"(?:{_GENERIC}|{_MODIFIER}|{_COUNT}|{_LETTER}|{_SYMBOL})+")
_GENERIC_WORD = re.compile(rf"{_GENERIC}|{_MODIFIER}|\d")
_CODE = re.compile(r"[A-Z](?:社|者|氏|国|市|県|町|村|校|大学|病院|団体|法人|組合|委員)?|-+")
_GENERIC_TAIL = re.compile(
    rf"(.*?)(?:{_GENERIC})(?:[A-Z]{{1,2}}|\d{{1,4}}|[①-⑳]|[ア-ン]|(?<=[者人員])[a-z])~?"
)
# 「事務補佐員A」「医療機関B」。大文字1つの符号は、名前を伏せた印である
_ANONYMIZED = re.compile(r"[^ ]*(?:[員者主]|会社|機関|組合|法人|団体)[A-Z]")
_GRANT = re.compile(
    r"(?:[^ ]*(?:助成金|給付金|手当|補助金|コース))?を受給(?:している|する)(?:その他)?"
    r"(?:事業主|事業者|法人|団体|者)?[A-Z]?社?(?:その他)?"
)
_AGENT = re.compile(
    r"個人[A-Z](?:ほか|外|他)\d+名代理人(?:兼本人[A-Z]|[^ ]{2,8}[市区町村]長)"
)
# 費目と会計の名前。氏名の後ろには付かない語だけを、末尾で見る
_EXPENSE = re.compile(
    r"[^ ]{2,}(?:特別会計|勘定|セグメント|拠出金|分担金|借入金|出資金|交付金|負担金|物件費|助成金|コース"
    r"|関係業務|に関する業務|整備業務|関係経費|合同訓練)"
)
_FORM_ALONE = re.compile(rf"(?:{_FORM})")
_ORG_END = re.compile(
    r"(?:.*[^ ])?(?:"
    + _alt(
        "大学 大学院 高等専門学校 高専 協会 組合 連合会 協議会 委員会 審議会 財団 社団 公社 公団 銀行 "
        "研究所 研究院 観測所 学校 学園 病院 センター アカデミー 補習授業校 訓練校 会議 会議所 連合 連盟 "
        "組織 団体 機関 機構 基金 共同体 提案体 企業体 事業体 研究体 JV コンソーシアム グループ "
        "ネットワーク プロジェクト フォーラム クラブ チーム 協定 空港 赤十字社 中央会 土地改良区 公庫 "
        "ユニット パートナーシップ アライアンス プラットフォーム 会社 公司 企業 金庫 旅行社 ホテル "
        "美術館 博物館 図書館 資料館 会館 公民館 体育館 大使館 総領事館 領事館 "
        "庁 局 署 代表部 監督部 本部 支部 支所 管区 政府 議会 裁判所 刑務所 拘置所 少年院 検疫所 "
        "外国法共同事業 試験場 気象台 科学院 警察 監理部 税関 省庁 司令部"
    )
    + r")"
)
_GROUP_END = re.compile(r".*[^ ]{2}(?:(?<!商)会|団|隊)")
_PUBLIC_OFFICE = re.compile(
    r"(?:.*(?:局|省|庁|国営|国道|河川|港湾|砂防|空港|水利|用地|出張所|税関|領事"
    r"|駐在員|開発建設|河口堰|ダム|機構|大学|組合|協会|国連|役場|森林管理|自然保護官|植物防疫"
    r"|航空交通|公文書|農地|海岸|農業))[^ ・]{0,10}(?:事務所|事業所|出張所|管理所|駐在官)"
)
# 団体の中の組織。単独では根拠にならず、前に団体があるときだけ使う
_UNIT = re.compile(
    r"[^ ]*(?:学部|学科|研究科|専攻|支店|支社|本社|本店|営業所|事業部|事業所|事務所|工場|局|課|室|係"
    r"|支部|本部|支所|分校|キャンパス|校|事務局)"
)
_DEPARTMENT = re.compile(
    rf"(?:{_MINISTRY}|{_PREFECTURE}|[^ ]{{2,8}}[市区町村]|[^ ]+(?:局|庁|署|警察))[^ ]{{0,14}}"
    r"(?:局|課|室|係|班|[務設木林業済画境祉健道育工産防策生量信]部|本部|部隊)"
)
_KATAKANA_COMPANY = re.compile(r"(?:[ァ-ヶー]{4,}|[A-Za-z]{4,})社")
_LATIN_ORG = re.compile(
    r"\b(?:(?i:Inc|Ltd|LLC|Corp|Corporation|GmbH|University|Universit\w+|Institut\w*|Foundation"
    r"|Association|Limited|Company|PLC|SRL|AISBL|TNHH|Ltda|LDA|Pvt|Pte|LLP|SARL|Government"
    r"|Laborator(?:y|ies)|Academy|Trust|Nations|Department|Hotel|Cent(?:er|re|ro)|Society|Council"
    r"|Museum|Union|Agency|Forum|Technologies|Incorporated|Bank|Ministry|Embassy|Authority"
    r"|Commission|Organi[sz]ation|School|College|Fund|Federation|Committee|Secretariat|Consortium"
    r"|Network|Programme|Bureau|Hospital)\b|(?:SAS|UNDP|PT|Bhd|Co|AG|BV|SpA)\b|B\.V|S\.A\b|L\.L\.C)"
)

# 法人の種類を示すラテン文字の略語。氏名を冠していても会社である
_LATIN_FORM = re.compile(
    r"(?<![A-Za-z])(?:Inc|Ltd|LLC|Corp|Corporation|GmbH|Limited|PLC|Ltda|LLP|Pvt|Pte|Bhd)(?![A-Za-z])",
    re.IGNORECASE,
)
# 「EBS (UK) LTD.」の、会社名の中の国名
_LATIN_COUNTRY = re.compile(
    r"\s*\((UK|USA?|Asia|Thailand|Singapore|India|Japan|China|Australia|Overseas|Pty)\)\s*", re.IGNORECASE
)

# ---- 団体の語があっても伏せる形 ----
_PERSON_PREFIX = re.compile(r"(?:Mr|Ms|Mrs|Miss|Dr|Prof(?:essor)?)\b\.? ?[A-Za-z]", re.IGNORECASE)
_PRACTICE = re.compile(
    r"(?:法律|律師|会計|税理士|税務|会計士|書士|労務士|社労士|弁理士|特許|商標|調査士|測量士|鑑定士?"
    r"|福祉士|設計|建築士?|技術士|デザイン|弁護士|写真|計画).{0,4}(?:事務所|オフィス|アトリエ)$"
    r"|(?:建築|経営|税務|会計|法務|労務)(?:研究所|センター)$"
    r"|(?:医院|クリニック|歯科|動物病院|薬局|訓練所)$"
)
_LABORATORY = re.compile(r".*(?:研究室|教室|ゼミ|ゼミナール)")
# 団体名の後ろに肩書きが続く。「見本協会理事見本太郎」
_OFFICER = re.compile(
    r"(?:代表取締役|代表理事|代表社員|理事長?|取締役|社長|会長|学長|所長|院長|校長|教授|准教授|助教"
    r"|講師|研究員|店主|代表者?|会社員|会社役員|職員|大学生|大学院生)[^ ]{2,}"
)
_OFFICER_IS_ORG = re.compile(r"代表(?:機関|会社|企業|構成員|者|部|幹事)|職員(?:組合|会|共済|研修|互助)|理事会|講師団")
# 共同体の構成員のうち、会社の略称ではなく氏名かもしれない形(漢字とかな3〜6字で、業種の語が無い)
_FULL_NAME = re.compile(rf"[{_KANJI}ぁ-ん]{{3,6}}")
_BUSINESS = re.compile(
    r"(?:建設|工業|組|設計|電気|電設|道路|土木|興業|技研|商事|開発|工務店|造園|建築|重工|製作所|製鋼|鉄工"
    r"|産業|興産|設備|測量|地質|コンサル\w*|エンジ\w*|総研|技術|通信|航業|印刷|林業|運輸|倉庫|海運|物産)$"
)
# 姓らしい2字に、個人でも営む業種が付いた形。会社とは確かめられない
_SMALL_TRADE = re.compile(rf"(?!日本|全国|国際)[{_KANJI}]{{2}}(?:設計|林業|木材|造園|農園|商店|写真)")
_PHRASE = re.compile(
    r".+の(?:構築|推進|強化|開催|育成|手配|修繕|実施|作成|検討|分析|設置|更新|改修|提供|確保|促進|整備|運営)"
    r"|.*[のをにる].{4,}(?:業務|調査|事業|経費|整備|事項|プログラム)"
)
_ACTIVITY = re.compile(
    r"業務|事業|調査|委託|請負|契約|経費|謝金|補助金|交付金|負担金|支援|整備|工事|購入|借料|保守"
    r"|運営|開発|研修|補助|費$|勘定|会計|予算|年金|保険"
    r"|の(?:構築|推進|強化|開催|育成|手配|修繕|実施|作成|検討|分析|設置|更新|改修|提供|確保|促進)"
)
_TAG = re.compile(
    r"[【\[](?:代表|共同|再委託|助成|共同実施|補助金等交付|支出委任|参考|委託|補助)[】\]]"
)
_AND_OTHERS = re.compile(
    r"\s?(?:\(?(?:ほか|外|他)\s?\d*\s?"
    r"(?:名|者|社|件|人|団体|機関|校|か所|箇所|カ所|か国|カ国|市町村|市町|町村|市|県|組合|館"
    r"|公館)?\)?|等|など)$"
)
_TRANSFER = re.compile(
    r"(?:(?:に対する|への)(?:予算示達|示達|支出委任|移替え?|振替|繰入れ?)(?:額|分)?|そのほか)$"
)


#: 規則では言い切れないが、読んで団体か総称と確かめた呼び名(裁定B138)。
REVIEWED_NAMES_FILE = Path(__file__).with_name("reviewed_names.txt")
_REVIEWED = frozenset(
    line for line in REVIEWED_NAMES_FILE.read_text(encoding="utf-8").splitlines()
    if line and not line.startswith("#")
)


def _is_generic(text: str) -> bool:
    if _CODE.fullmatch(text):
        return True
    if re.search(r"(?<![A-Z])[A-Z]{2,3} [A-Z]{2,3}(?![A-Z])", text):
        return False  # 「LI MIN 講師」のような、短いローマ字の氏名
    return _GENERIC_ONE.fullmatch(text) is not None and _GENERIC_WORD.search(text) is not None


def _without_others(text: str) -> str:
    """末尾の「ほか3名」「等」「に対する示達」を外す。"""
    for _ in range(3):
        m = _AND_OTHERS.search(text) or _TRANSFER.search(text)
        if not m or m.start() == 0:
            break
        text = text[: m.start()].strip()
    return text


def _is_municipality(text: str, municipalities: frozenset[str]) -> bool:
    if text.endswith("長") and text[:-1] in municipalities:
        return True
    m = re.match(_PREFECTURE, text)
    rest = text[m.end() :] if m else text
    return len(text) >= 2 and rest in municipalities


def _explain(part: str, municipalities: frozenset[str]) -> str | None:
    """区切った1つの部分が何か。`org`(団体) / `generic`(総称) / `place`(地名)。不明ならNone。"""
    part = part.strip(" -・&,.:;~")
    if not part or _is_generic(part) or _GRANT.fullmatch(part) or _ANONYMIZED.fullmatch(part):
        return "generic"
    if (m := _GENERIC_TAIL.fullmatch(part)) and (
        not m.group(1) or _explain(m.group(1), municipalities)
    ):
        return "generic"
    if _EXPENSE.fullmatch(part) or _PHRASE.fullmatch(part):
        # 「見本太郎による調査業務」のように、相手の名前が前に付く形は、相手を調べる
        return None if _names_someone(part, municipalities) else "generic"
    if _PUBLIC_BODY.fullmatch(part) or _is_municipality(part, municipalities):
        return "org"
    if _KNOWN_PART.fullmatch(part):
        return "place"
    if (m := re.fullmatch(r"(.+)(?:会計管理者|公営企業管理者|知事)", part)) and (
        _is_municipality(m.group(1), municipalities) or re.fullmatch(_PREFECTURE, m.group(1))
    ):
        return "org"
    if _LABORATORY.fullmatch(part):
        return None
    has_form = _FORM_ALONE.search(part) is not None
    if not has_form and _PRACTICE.search(part):
        return None
    if _OFFICER.search(_FORM_ALONE.sub(" ", part)) and not _OFFICER_IS_ORG.search(part):
        return None
    if has_form:
        if re.search(r"(?:部長|専務|常務|顧問|弁護士)[^ ]{3,}$", part) and not re.search(
            r"(?:法人|会|事務所)$", part
        ):
            return None
        m = re.search(
            rf"^(?:{_FORM})[^ ]+|[^ ]+(?:{_FORM})(?:[^ ]{{0,8}}(?:支店|支社|営業所|本社|本店|事業部))?$", part
        )
        return "org" if m else None
    if (
        _ORG_END.fullmatch(part)
        or _GROUP_END.fullmatch(part)
        or _PUBLIC_OFFICE.fullmatch(part)
        or _DEPARTMENT.fullmatch(part)
        or _KATAKANA_COMPANY.fullmatch(part)
    ):
        # 「見本太郎・見本協会」のように、つないだ相手がいるとき
        return "org" if _members_are_safe(part, municipalities) else None
    if re.fullmatch(r"[^ぁ-んァ-ヶ一-龥]+", part) and _LATIN_ORG.search(part):
        return "org"
    return None


def _split(text: str) -> list[str]:
    """名前を部分に分ける。会社の形に付いた空白と、ラテン文字の語の間では分けない。"""
    if _LATIN_FORM.search(text):
        text = _LATIN_COUNTRY.sub(r" \1 ", text).strip()
    text = re.sub(r",\s*(?=(?:Inc|Ltd|LLC|Corp|Co|Limited)\b)", " ", text, flags=re.IGNORECASE)
    text = re.sub(rf"(^|[、,/;(「])\s*({_FORM}) (?=[^ ])", r"\1\2", text)
    text = re.sub(rf"([^ ]) ({_FORM})(?=$|[、,/;)」])", r"\1\2", text)
    # 会社の種類の括弧は、区切りの括弧と分ける
    text = re.sub(rf"({_FORM})", lambda m: m.group(1).replace("(", "\ue000").replace(")", "\ue001"), text)
    parts: list[str] = []
    for chunk in re.split(r"[、,/:;()\[\]「」『』【】〈〉]+| - ", text):
        chunk = chunk.replace("\ue000", "(").replace("\ue001", ")").strip()
        if re.search(r"[ぁ-んァ-ヶ一-龥]", chunk):
            # ラテン文字と日本語の境目の空白でも分ける
            parts += chunk.split(" ")
        elif chunk:
            parts.append(chunk)
    return [p for p in parts if p.strip()]


def _names_someone(text: str, municipalities: frozenset[str]) -> bool:
    """「見本太郎による調査」のように、前に氏名かもしれない相手が付いているか。"""
    m = re.match(r"(.{2,14}?)(?:氏|様|先生)?(?:への|による|に対する|が行う|の謝金)", text)
    return (
        m is not None
        and _looks_like_name(m.group(1))
        and not _shown_by_rule(m.group(1), municipalities)
    )


def _members_are_safe(text: str, municipalities: frozenset[str]) -> bool:
    """「A・B・C共同企業体」の構成員に、氏名かもしれないものが無いか。

    会社の略称(「見本建設」「作例」)は、氏名と区別できるとは限らない。漢字3〜6字で
    業種の語が無いもの、ひらがなの混じるもの、空白のあるラテン文字は伏せる側に倒す。
    """
    body = re.sub(
        r"(?:(?:特定|業務|異工種|設計|建設|工事)*共同(?:企業)?体|共同(?:提案|研究|事業)体"
        r"|(?:企業|提案|研究|事業|共同)体|グループ|協議会)$",
        "",
        text,
    )
    members = [m.strip() for m in re.split(r"[・&、,/()\-]", body) if m.strip()]
    if any(_SMALL_TRADE.fullmatch(m) for m in members):
        return False
    if len(members) == 1 and not re.search("[・&、,/( ]", body):
        return True
    # 「見本・作例協議会」。姓だけを並べた集まりは、会社の共同体と違って個人かもしれない
    if re.search("(?:グループ|協議会)$", text) and all(
        re.fullmatch(rf"[{_KANJI}]{{2,3}}", m) and _explain(m, municipalities) is None for m in members
    ):
        return False
    for member in members:
        joined = member.replace(" ", "")
        if re.match("日本|全国|国際", joined) and len(joined) >= 4:
            continue
        if re.search(_FORM, member) or (joined != text and _explain(joined, municipalities)):
            continue
        if all(_explain(p, municipalities) for p in member.split(" ") if p != text):
            continue
        name = re.sub(r"(?:風景|景観|都市)計画$", "", joined)
        if _PRACTICE.search(joined) or re.fullmatch(r"[A-Za-z.']+(?: [A-Za-z.']+)+", member):
            return False
        if _FULL_NAME.fullmatch(name) and not _BUSINESS.search(name):
            return False
    return True


def is_shown(name: str, municipalities: frozenset[str] = frozenset()) -> bool:
    """法人番号の無い支払先の名前を、公開してよいか。迷うものは偽にする。"""
    return normalize(name) in _REVIEWED or _shown_by_rule(name, municipalities)


def _shown_by_rule(name: str, municipalities: frozenset[str]) -> bool:
    if name == WITHHELD:
        return True
    text = _TAG.sub("", normalize(name)).strip()
    if _is_generic(text):
        return True
    text = _without_others(text)
    if _is_generic(text) or _AGENT.fullmatch(text):
        return True
    if _PERSON_PREFIX.match(text):
        return False
    if re.search(r"(?:共同体|企業体|提案体|事業体|研究体|グループ|協議会)$", text) and (
        "・" in text or " " in text
    ):
        return _members_are_safe(text, municipalities)
    parts = [_without_others(p) for p in _split(text)]
    found = "place"
    for i, part in enumerate(parts):
        kind = _explain(part, municipalities)
        if kind is None and i > 0 and found == "org" and _UNIT.fullmatch(part):
            kind = "org" if not _LABORATORY.fullmatch(part) else None
        if (
            kind is None
            and found == "org"
            and i == 1
            and re.fullmatch(r"[A-Z]{2,8}", part)
            and re.search(rf"\({part}\)|{re.escape(parts[0])}{part}", text)
            and not re.search(rf"大学|学校|{_FORM}", re.sub("^(?:独立行政|[^ ]{2}[財社]団)法人", "", parts[0]))
        ):
            kind = "org"  # 「アジア太平洋経済協力機構(APEC)」の略称
        if kind is None and i == 1 and re.fullmatch(_COUNTRY, parts[0]):
            # 「米国(海軍省)」
            kind = "org" if re.fullmatch(r"[^ ]+(?:省|軍)", part) else None
        if kind is None:
            return False
        if kind == "org" or (kind == "generic" and found == "place"):
            found = kind
    return found != "place"


def _is_description(name: str, municipalities: frozenset[str]) -> bool:
    """ブロック名が、支払先の名前ではなく仕事の説明だと言えるか。"""
    text = normalize(name)
    if len(text) < 4 or not _ACTIVITY.search(text) or _PERSON_PREFIX.match(text):
        return False
    if _names_someone(text, municipalities):
        return False
    return " " not in text or not any(
        _looks_like_name(p) and _explain(p, municipalities) is None for p in text.split(" ")
    )


def _looks_like_name(text: str) -> bool:
    """氏名として読める形か(漢字・かな・ラテン文字だけの短い語で、仕事の語を含まない)。"""
    return (
        re.fullmatch(rf"[{_JA}・]{{2,12}}|[A-Za-z][A-Za-z .'-]{{2,40}}", text) is not None
        and _ACTIVITY.search(text) is None
        and re.search(r"(?:誌|費|品|料|物|器|機|材|書|的|用|等|化|性|計画|設計|広報|講演|会議|システム)$", text)
        is None
    )


def _core(name: str) -> str:
    """幅、空白、大文字小文字、会社の種類を除いた形。照合に使う。括弧書きは残す。"""
    return re.sub(rf"{_FORM}|\s", "", normalize(name)).casefold()


def _needles(label: str, municipalities: frozenset[str]) -> set[str]:
    """伏せた名前を説明文の中で探すための語。全体と、説明できなかった部分。"""
    if normalize(label) in _REVIEWED:
        return set()
    text = _without_others(normalize(label))
    found = {_core(text)} if len(_core(text)) >= 3 and not is_shown(text, municipalities) else set()
    unknown: list[str] = []
    for part in [*_split(text), *re.split("[・ ]", text)]:
        part = re.sub(
            r"(?:氏|様|殿|先生|教授|博士|医師|[弁計理税護書築術]士|理事長|(?:代表)?取締役)$", "",
            part.strip("()（）"),
        )
        if part and _explain(part, municipalities) is None and _looks_like_name(part):
            unknown.append(part)
    found |= {_core(p) for p in unknown}
    if len(unknown) == 2 and all(re.fullmatch(r"[A-Za-z.'-]+", p) for p in unknown):
        found.add(_core(unknown[1] + unknown[0]))
    return {n for n in found if len(n) >= 2}


def _replace_names(text: str, names: list[str]) -> str:
    """説明の中の名前を置き換える。幅、空白、大文字小文字の違いを無視して探す。"""
    folded: list[str] = []
    origin: list[tuple[int, int]] = []
    # 濁点などの結合文字は、前の文字と合わせて1つの単位として正規化する
    for m in re.finditer(r".[\u3099\u309a\u0300-\u036fﾞﾟ]*", text, re.DOTALL):
        for c in re.sub(r"\s", "", normalize(m.group())).casefold():
            folded.append(c)
            origin.append(m.span())
    haystack = "".join(folded)
    letter = re.compile(rf"[{_JA}a-z]")
    spans: list[tuple[int, int]] = []
    for name in names:
        at = haystack.find(name)
        while at >= 0:
            stop = at + len(name)
            # 2文字の名前は、別の語の一部を消さないように、前後が文字でないときだけ
            alone = not (at and letter.match(haystack[at - 1])) and not (
                stop < len(haystack) and letter.match(haystack[stop])
            )
            titled = re.match("氏|様|先生|教授|博士", haystack[stop : stop + 2])
            if len(name) >= 3 or alone or titled:
                spans.append((origin[at][0], origin[stop - 1][1]))
            at = haystack.find(name, stop)
    out, end = [], 0
    for start, stop in sorted(spans):
        if start >= end:
            out += [text[end:start], WITHHELD]
        end = max(end, stop)
    return "".join(out) + text[end:]


# =============================================================================
# N-Quads
# =============================================================================

_QUAD = re.compile(r"^(<[^>]*>|_:\S+) <([^>]*)> (.*) <([^>]*)> \.$")
_LITERAL = re.compile(r'^"((?:[^"\\]|\\.)*)"(.*)$', re.DOTALL)
_NAME_TERMS = frozenset({"prefLabel", "payeeLabel", "unresolved_text", "unresolved_key"})
_TEXT_TERMS = frozenset({"role", "flowNote"})


def _unescape(raw: str) -> str:
    # N-Quadsのエスケープは、JSONのものに \U と \' を足した形である。左から1回で読む
    def one(m: re.Match[str]) -> str:
        if m.group(1):
            return chr(int(m.group(1), 16))
        return "'" if m.group() == "\\'" else json.loads(f'"{m.group()}"')

    return re.sub(r"\\U([0-9A-Fa-f]{8})|(?:\\u[0-9A-Fa-f]{4})+|\\.", one, raw)


def _escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    )


def _quads(path: Path) -> Iterator[tuple[str, tuple[str, str, str, str] | None]]:
    with path.open(encoding="utf-8", newline="\n") as f:
        for line in f:
            m = _QUAD.match(line.rstrip("\r\n"))
            if m is None and line.strip():
                # 読めない行を素通しすると、名前が残っていても0件と数えてしまう
                raise ValueError("N-Quadsとして読めない行がある")
            yield line, (m.group(1), m.group(2), m.group(3), m.group(4)) if m else None


def _term(iri: str) -> str:
    return re.split(r"[/#]", iri)[-1]


@dataclass
class WithholdReport:
    """置き換えた件数。名前は持たない。"""

    expenditures: int = 0
    registered_names: int = 0
    blocks: int = 0
    unresolved: int = 0
    texts: int = 0
    changed_lines: int = 0


@dataclass
class _Plan:
    labels: dict[str, str] = field(default_factory=dict)
    renamed: dict[str, str] = field(default_factory=dict)
    names_by_project: dict[str, list[str]] = field(default_factory=dict)
    project_of: dict[str, str] = field(default_factory=dict)
    report: WithholdReport = field(default_factory=WithholdReport)
    withheld: set[str] = field(default_factory=set)
    requested: frozenset[str] = frozenset()


def parse_requested(text: str) -> frozenset[str]:
    """求めで外す名前の一覧(1行に1つ)を、照合に使う形にする。"""
    return frozenset(core for core in map(_core, text.splitlines()) if len(core) >= 2)


def requested_names() -> frozenset[str]:
    """本人の求めで外す名前(1行に1つ)。リポジトリには置かず、環境変数でファイルを指す。

    ビルド、作り直し、公開前の検査の全部がここから読む。片方だけに渡すと、
    次の版で名前が戻る。指しているファイルが無ければ例外で止まる。
    """
    path = os.environ.get("JGKG_WITHHELD_NAMES_FILE")
    return parse_requested(Path(path).read_text(encoding="utf-8-sig") if path else "")


def _plan(path: Path) -> _Plan:
    nodes: dict[str, dict[str, str]] = defaultdict(dict)
    organizations: dict[str, str] = {}
    city_of: dict[str, str] = {}
    city_names: set[str] = set()
    for _, quad in _quads(path):
        if quad is None:
            continue
        s, p, o, g = quad
        term = _term(p)
        if "/graph/houjin-bangou" in g:
            if term not in ("prefLabel", "cityName") or not (m := _LITERAL.match(o)):
                continue
            text = _unescape(m.group(1))
            if term == "prefLabel":
                organizations[s] = text
            elif "/graph/houjin-bangou/" in g:
                city_names.add(text)
            else:
                city_of[s] = text
        elif "/graph/rs-system" in g:
            if term == "type":
                nodes[s]["type"] = _term(o.rstrip(">"))
            elif term in ("recipient", "inBlock", "project", "unresolvedFor"):
                nodes[s][term] = o
            elif term in ("prefLabel", "unresolved_text") and (m := _LITERAL.match(o)):
                nodes[s]["label"] = _unescape(m.group(1))
    # 会社の形を書き落とした社名。短い名前は人名と重なりうるので使わない
    # 支払先として参照された法人に限る(全法人を載せると、集合が大きくなりすぎる)
    paid = {n["recipient"] for n in nodes.values() if "recipient" in n}
    # 市区町村の名前も、国の事業の支払先の物だけを使う。補助金の交付先(裁定B144)を足しても、
    # 支払先の名前の判定が変わらないようにするため
    municipalities: set[str] = set()
    for city in city_names | {city_of[o] for o in paid if o in city_of}:
        # 「見本郡見本町」「見本市見本区」の形なので、町と市も名前として使う
        municipalities |= {city, city.split("郡")[-1]}
        if m := re.fullmatch(r"(.+市).+区", city):
            municipalities.add(m.group(1))
    towns = frozenset(m for m in municipalities if len(m) >= 2)
    companies = frozenset(
        c for c in (_core(organizations[o]) for o in paid if o in organizations) if len(c) >= 5
    )

    requested = requested_names()

    def shown(name: str, judge: Callable[[str, frozenset[str]], bool] = is_shown) -> bool:
        core = _core(name)
        if any(r in core for r in requested):
            return False
        return judge(name, towns) or (core in companies and " " not in normalize(name))

    plan = _Plan(requested=requested)
    withheld: dict[str, set[str]] = defaultdict(set)

    def withhold_payee(s: str, label: str, project: str) -> None:
        plan.labels[s] = WITHHELD
        plan.report.expenditures += 1
        withheld[project] |= _needles(label, towns) | {r for r in requested if r in _core(label)}

    def names_withheld_payee(label: str, project: str) -> bool:
        core = _core(label)
        if any(r in core for r in requested):
            return True
        # 会社の形があれば、伏せた名前と綴りが重なるだけの会社とみなす。
        # 「IEA」のような略称を伏せたときに、それを含む団体まで伏せない
        if re.search(_FORM, normalize(label)) or _LATIN_FORM.search(normalize(label)):
            return False
        explained = is_shown(label, towns)
        return any(
            len(n) >= 3 and n in core and not (explained and re.fullmatch("[a-z]{3,8}", n))
            for n in withheld.get(project, ())
        )

    without_number: list[tuple[str, str, str]] = []
    payees_in_block: dict[str, set[str]] = defaultdict(set)
    for s, node in nodes.items():
        kind = node.get("type")
        if kind in ("Expenditure", "ExpenditureBlock", "UnresolvedReference"):
            plan.project_of[s] = node.get("project", "")
        elif kind == "BudgetProject":
            plan.project_of[s] = s
        if kind != "Expenditure" or "label" not in node:
            continue
        label = node["label"]
        if registered := organizations.get(node.get("recipient", "")):
            payees_in_block[node.get("inBlock", "")].add(_core(registered))
            # 読んで確かめた一覧は使わない。使うと、登録名が「業務経費」のような総称に替わる
            if shown(label, _shown_by_rule) or _core(label) == _core(registered):
                continue
            plan.labels[s] = registered
            plan.report.registered_names += 1
            # 登録名に無い部分(添えられた個人名)は、説明文からも外す
            withheld[node.get("project", "")] |= {
                n for n in _needles(label, towns) if n not in _core(registered) and len(n) >= 3
                and _core(registered) not in n
            }
        elif shown(label):
            without_number.append((s, label, node.get("project", "")))
        else:
            withhold_payee(s, label, node.get("project", ""))
    # それだけなら出してよい表記でも、同じ事業で伏せた名前を含めば伏せる。
    # 伏せる名前が増えなくなるまで繰り返す
    while found := [x for x in without_number if names_withheld_payee(x[1], x[2])]:
        for s, label, project in found:
            withhold_payee(s, label, project)
        without_number = [x for x in without_number if x not in found]

    # 求めを受けた名前は、支払先に無くても、全部の事業の説明文から外す
    for project in set(plan.project_of.values()) if requested else withheld:
        plan.names_by_project[project] = sorted(withheld[project] | requested)
    for s, node in nodes.items():
        if node.get("type") == "ExpenditureBlock" and "label" in node:
            label = node["label"]
            if _core(_without_others(normalize(label))) in payees_in_block[s]:
                continue
            named = names_withheld_payee(label, node.get("project", ""))
            title = nodes.get(node.get("project", ""), {}).get("label", "")
            if not named and len(_core(label)) >= 4 and _core(label) in _core(title):
                continue  # 事業の名前の一部である
            if not named and (shown(label) or _is_description(label, towns)):
                continue
            plan.labels[s] = WITHHELD
            plan.report.blocks += 1
        elif node.get("type") == "UnresolvedReference" and "label" in node:
            target = nodes.get(node.get("unresolvedFor", ""), {})
            if target.get("type") != "Expenditure":
                continue
            if node["unresolvedFor"] not in plan.labels and shown(node["label"]):
                continue
            plan.labels[s] = WITHHELD
            plan.renamed[s] = f"{s.rsplit('/', 1)[0]}/{quote(WITHHELD, safe='')}>"
            plan.report.unresolved += 1
    return plan


def _rewrite(path: Path, plan: _Plan) -> Iterator[tuple[str, bool]]:
    written: set[str] = set()
    for line, quad in _quads(path):
        if quad is None or not any(graph in quad[3] for graph in ("/graph/rs-system", SUBSIDY_GRAPH)):
            yield line, False
            continue
        s, p, o, g = quad
        term = _term(p)
        if SUBSIDY_GRAPH in g:
            # 交付先の名前は、このグラフに無い。補助金と科目の名前に、求めで外す名前があれば伏せる
            m = _LITERAL.match(o)
            if m and plan.requested and not m.group(2).startswith("^^"):
                text = _unescape(m.group(1))
                core = _core(text)
                if any(r in core for r in plan.requested):
                    plan.withheld.add(text)
                    plan.report.texts += 1
                    yield f'{s} <{p}> "{_escape(WITHHELD)}"{m.group(2)} <{g}> .\n', True
                    continue
            yield line, False
            continue
        new_o = plan.renamed.get(o, o)
        if (m := _LITERAL.match(o)) and term in _NAME_TERMS | _TEXT_TERMS:
            text = _unescape(m.group(1))
            replaced = text
            if term in _NAME_TERMS and s in plan.labels:
                replaced = plan.labels[s]
            elif term in _TEXT_TERMS:
                names = plan.names_by_project.get(plan.project_of.get(s, ""))
                if names:
                    kept = [_replace_names(t, names) for t in text.split(WITHHELD)]
                    replaced = WITHHELD.join(kept)
                plan.report.texts += replaced != text
            if replaced != text:
                plan.withheld.add(text)
                new_o = f'"{_escape(replaced)}"{m.group(2)}'
        new_s = plan.renamed.get(s, s)
        if new_s == s and new_o == o:
            yield line, False
        else:
            new_line = f"{new_s} <{p}> {new_o} <{g}> .\n"
            # 名前だけが違う2つの文は、置き換えると同じ行になる
            if new_line not in written:
                written.add(new_line)
                yield new_line, True


def withhold(
    path: Path, out: Path | None = None, *, withheld: set[str] | None = None
) -> WithholdReport:
    """`path`のN-Quadsから名前を外す。`out`を省くと、同じファイルを置き換える。

    `withheld` に集合を渡すと、置き換える前の元の文字列をそこへ足す。氏名を含みうるので、
    所有者だけが読む場所の外に出さない。
    """
    plan = _plan(path)
    target = out or path
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as dst:
            for line, changed in _rewrite(path, plan):
                plan.report.changed_lines += changed
                dst.write(line)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    if withheld is not None:
        withheld |= plan.withheld
    return plan.report


def count_exposed(path: Path) -> int:
    """外すべきなのに残っている行の数。0でなければ公開しない。

    **同じ規則をもう一度当てているだけである。** 古いコードで作った版は止まるが、
    規則そのものの見落としは見つからない。
    """
    return sum(changed for _, changed in _rewrite(path, _plan(path)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="支払先の名前を外したN-Quadsを書き出す")
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    print(withhold(args.source, args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
