from __future__ import annotations

import re
import sys
from datetime import (
    date,
    datetime,
    time
)
from decimal import Decimal
from enum import Enum
from typing import (
    Any,
    ClassVar,
    Literal,
    Optional,
    Union
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer
)


metamodel_version = "1.11.0"
version = "None"


class ConfiguredBaseModel(BaseModel):
    model_config = ConfigDict(
        serialize_by_alias = True,
        validate_by_name = True,
        validate_assignment = True,
        validate_default = True,
        extra = "forbid",
        arbitrary_types_allowed = True,
        use_enum_values = True,
        strict = False,
    )





class LinkMLMeta(RootModel):
    root: dict[str, Any] = {}
    model_config = ConfigDict(frozen=True)

    def __getattr__(self, key:str):
        return getattr(self.root, key)

    def __getitem__(self, key:str):
        return self.root[key]

    def __setitem__(self, key:str, value):
        self.root[key] = value

    def __contains__(self, key:str) -> bool:
        return key in self.root


linkml_meta = LinkMLMeta({'default_prefix': 'jgkgall',
     'default_range': 'string',
     'description': 'SHACL検証のために全モジュールを1つに束ねるだけのスキーマ。ここから生成した all.shacl.ttl '
                    'を検証の唯一の入力にする。モジュール別に生成すると、import された '
                    '上位モジュールのシェイプが各ファイルに重複して現れ、閉じたシェイプが同一クラスに 複数適用されて偽の違反になるため。 '
                    '新しいドメインモジュールを追加したら、必ずここの imports にも追加する。 '
                    'このオントロジーは日本国政府が公開するデータを第三者が構造化したものであり、日本国政府による公式なデータセットではない。',
     'id': 'https://jgkg.norr-tech.com/def/all',
     'imports': ['linkml:types', 'core', 'org', 'law', 'budget', 'review'],
     'license': 'https://creativecommons.org/licenses/by/4.0/',
     'name': 'jgkg-all',
     'prefixes': {'jgkgall': {'prefix_prefix': 'jgkgall',
                              'prefix_reference': 'https://jgkg.norr-tech.com/def/all#'},
                  'linkml': {'prefix_prefix': 'linkml',
                             'prefix_reference': 'https://w3id.org/linkml/'}},
     'source_file': 'schema/all.yaml',
     'title': '日本政府ナレッジグラフ 全モジュール統合(検証用)'} )

class UnresolvedReasonEnum(str, Enum):
    """
    参照が未解決である理由の分類
    """
    候補が見つからなかった = "NO_CANDIDATE"
    """
    候補が見つからず、政府機関の形(省/府/庁/院/委員会で終わる、又は 「人事院」「閣」そのもの)にも当たらない。抽出そのものを疑うべき警報
    """
    候補が複数あって決められない = "AMBIGUOUS"
    """
    候補が複数あり一意に決められなかった
    """
    府省庁らしい名称だが確認できない = "OBSOLETE_ORGANIZATION"
    """
    政府機関の形(省/府/庁/院/委員会で終わる、又は「人事院」「閣」 そのもの)をしているが、現存府省の参照表にも `old-ministries.csv` (OLD_MINISTRY が一致を見る、2001年の中央省庁再編で廃止された名称の 一覧)にも一致しない — **判定はOLD_MINISTRYを先に見て、そこに当たらなかったものの残り**。 2001年より前に廃止された省庁名や、参照表にまだ収録されていない 現存機関などが該当し得る(裁定B7。列挙ではなく形から導出するため、 参照表の完全性次第で現存機関がここに一時的に入り得る)
    """
    number_2001年の再編で廃止された府省名 = "OLD_MINISTRY"
    """
    参照表に一意に一致すれば resolved、複数一致すれば AMBIGUOUS が 先に成立する。**いずれでもない場合に限り** `old-ministries.csv`(2001年の中央省庁再編で廃止された名称の一覧。 高信頼・出典あり)との一致を見て、一致すればこの値になる。 **この一覧に一致しない場合は OBSOLETE_ORGANIZATION 側で判定する** (裁定B7でこの enum の意味をこの一覧との一致に狭めた — それ以前に廃止された省庁は `OBSOLETE_ORGANIZATION` に分類する)
    """


class RecipientMatchCategoryEnum(str, Enum):
    """
    Expenditureの支払先(recipient)の照合が、どの決定分岐を通ったかの分類 (D-2裁定)。パイプライン自身の分岐から書くので、値の一覧はrs.pyの `resolve_recipient`/`build_projects`が実際に区別する4分類そのもの
    """
    法人番号で特定できた = "resolved"
    """
    法人番号の直結、または名称正規化の一意一致で支払先(Agent)へ 解決できた(`recipient`スロットを持つ)
    """
    支払先を特定できなかった = "unresolved"
    """
    束ね行でもセンチネル・実在しない法人番号でもないが、解決を試みて 一致しなかった(NO_CANDIDATE/AMBIGUOUS。core:UnresolvedReferenceが 別に立つ)
    """
    複数の支払先をまとめた行 = "bundled"
    """
    「その他」等への意図的な集約行。そもそも1法人に帰属しないため 解決を試みない(RSのその他支出先フラグ・その他支出先名)
    """
    法人番号が仮の値かIDEOGRAPHIC_COMMA存在しない = "sentinel_or_nonexistent_houjin_bangou"
    """
    RSが法人番号を持たない支払先(個人・職員等)に使うセンチネル 法人番号(`9999999999999`。B18裁定)の行と、法人番号の形はして いるが法人番号公表サイトの全件データに存在しない行 (Ruling B27)の**合算**。グラフ上この2つを区別する情報は無い — 区別するにはemit側に理由トリプルを追加する必要があり、 Phase 2に送った(裁定B42。この値の名前自体が「合算である」ことを 示す)
    """



class Entity(ConfiguredBaseModel):
    """
    本KGが扱うすべての事物の基底
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'abstract': True,
         'children_are_mutually_disjoint': True,
         'from_schema': 'https://jgkg.norr-tech.com/def/core'})

    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class Agent(Entity):
    """
    「誰が」の軸。行為の主体。組織と人の上位
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'exact_mappings': ['prov:Agent'],
         'from_schema': 'https://jgkg.norr-tech.com/def/core',
         'title': '誰が(主体)'})

    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class Work(Entity):
    """
    「何を」の軸。法令・政策・事業・文書・司法判断の上位
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'close_mappings': ['schema:CreativeWork'],
         'from_schema': 'https://jgkg.norr-tech.com/def/core',
         'title': '何を(法令・事業など)'})

    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class Place(Entity):
    """
    「どこで」の軸。行政区域・住所・地物の上位
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'close_mappings': ['schema:Place'],
         'from_schema': 'https://jgkg.norr-tech.com/def/core',
         'title': 'どこで(場所)'})

    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class Event(Entity):
    """
    「いつ」の軸。時点を持つ出来事。関係を実体化するための中心クラス。 「AがBに影響した」を直接のエッジにせず、原則としてこのクラスを介す
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'close_mappings': ['prov:Activity'],
         'from_schema': 'https://jgkg.norr-tech.com/def/core',
         'title': 'いつ(出来事)'})

    occurred_on: Optional[date] = Field(default=None, description="""この出来事が起きた日""", json_schema_extra = { "linkml_meta": {'domain_of': ['Event']} })
    involves_agent: Optional[str] = Field(default=None, title="関与した主体", description="""この出来事に関与した主体""", json_schema_extra = { "linkml_meta": {'domain_of': ['Event']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class MonetaryItem(Entity):
    """
    「いくらで」の軸。予算科目・支出の上位
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/core', 'title': 'いくらで(金額)'})

    amount_jpy: Optional[int] = Field(default=None, title="金額(円)", description="""金額(円)""", json_schema_extra = { "linkml_meta": {'domain_of': ['MonetaryItem']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class Concept(Entity):
    """
    「何について」の軸。主題・指標・制度手続きの上位
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'exact_mappings': ['skos:Concept'],
         'from_schema': 'https://jgkg.norr-tech.com/def/core',
         'title': '何について(主題)'})

    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class UnresolvedReference(Entity):
    """
    正準IDに解決できなかった参照。設計書§8.2により、未解決を沈黙させず KGに残して計測できるようにするためのクラス
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/core',
         'title': '対応先が特定できなかった記述'})

    unresolved_text: Optional[str] = Field(default=None, title="元の記述", description="""正準IDに解決できなかった元の参照文字列""", json_schema_extra = { "linkml_meta": {'domain_of': ['UnresolvedReference']} })
    unresolved_reason: Optional[UnresolvedReasonEnum] = Field(default=None, title="特定できなかった理由", description="""解決できなかった理由""", json_schema_extra = { "linkml_meta": {'domain_of': ['UnresolvedReference']} })
    unresolved_key: Optional[str] = Field(default=None, title="元データでの識別子", description="""解決できなかった参照の、ソース側のキー(府省コード等)。ドメイン固有の プロパティを UnresolvedReference に足すと閉じたSHACLシェイプに違反するため、 汎用のキーとしてここで受ける""", json_schema_extra = { "linkml_meta": {'domain_of': ['UnresolvedReference']} })
    unresolvedFor: Optional[str] = Field(default=None, title="この記述が関わる項目", description="""この未解決参照が生じた主体(参照元のエンティティ)。CQ9等が未解決ノード からその主体へグラフパターンで辿れるようにするための辺(URIの再構成を 要しない。裁定B8)。方向はUnresolvedReference→主体(逆向きにすると、 未解決を持ち得る全クラスがこのプロパティを宣言する必要が生じ、閉じた シェイプが増殖する。unresolved_keyを汎用スロットとしてUnresolvedReference 側に置いたのと同じ設計)。**必須にしない** — 主体を特定できない未解決 (例: emit_ministriesの未解決府省。参照表の1行がどの組織にも対応しない だけで、特定の「この記述の主体」が無い)を壊さないため""", json_schema_extra = { "linkml_meta": {'domain_of': ['UnresolvedReference']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class Organization(Agent):
    """
    法人番号を持つ組織
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'close_mappings': ['schema:Organization'],
         'from_schema': 'https://jgkg.norr-tech.com/def/org',
         'title': '組織'})

    houjinBangou: Optional[str] = Field(default=None, title="法人番号", description="""国税庁が付与する13桁の法人番号。組織の正準ID。 required にしないのは、出典管理のためグラフをソース別に分けており、 1つのエンティティの記述が複数グラフに分かれるため。SHACL検証はグラフ単位 (グラフが置換の単位)なので、グラフを跨いだ必須制約は原理的に検証できない。 「全Organizationが法人番号を持つ」ことはCQのSPARQLテストで担保する""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    organizationKindCode: Optional[str] = Field(default=None, title="法人の種別", description="""法人番号公表サイトの法人種別コード""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    prefectureName: Optional[str] = Field(default=None, title="都道府県", description="""所在地の都道府県名""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    cityName: Optional[str] = Field(default=None, title="市区町村", description="""所在地の市区町村名""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })

    @field_validator('houjinBangou')
    def pattern_houjinBangou(cls, v):
        pattern=re.compile(r"^[0-9]{13}$")
        if isinstance(v, list):
            for element in v:
                if isinstance(element, str) and not pattern.match(element):
                    err_msg = f"Invalid houjinBangou format: {element}"
                    raise ValueError(err_msg)
        elif isinstance(v, str) and not pattern.match(v):
            err_msg = f"Invalid houjinBangou format: {v}"
            raise ValueError(err_msg)
        return v


class GovernmentOrgan(Organization):
    """
    法人種別が国の機関である組織
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/org', 'title': '国の機関'})

    houjinBangou: Optional[str] = Field(default=None, title="法人番号", description="""国税庁が付与する13桁の法人番号。組織の正準ID。 required にしないのは、出典管理のためグラフをソース別に分けており、 1つのエンティティの記述が複数グラフに分かれるため。SHACL検証はグラフ単位 (グラフが置換の単位)なので、グラフを跨いだ必須制約は原理的に検証できない。 「全Organizationが法人番号を持つ」ことはCQのSPARQLテストで担保する""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    organizationKindCode: Optional[str] = Field(default=None, title="法人の種別", description="""法人番号公表サイトの法人種別コード""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    prefectureName: Optional[str] = Field(default=None, title="都道府県", description="""所在地の都道府県名""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    cityName: Optional[str] = Field(default=None, title="市区町村", description="""所在地の市区町村名""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })

    @field_validator('houjinBangou')
    def pattern_houjinBangou(cls, v):
        pattern=re.compile(r"^[0-9]{13}$")
        if isinstance(v, list):
            for element in v:
                if isinstance(element, str) and not pattern.match(element):
                    err_msg = f"Invalid houjinBangou format: {element}"
                    raise ValueError(err_msg)
        elif isinstance(v, str) and not pattern.match(v):
            err_msg = f"Invalid houjinBangou format: {v}"
            raise ValueError(err_msg)
        return v


class Ministry(GovernmentOrgan):
    """
    府省及び外局等、行政事業レビューシステム(RS)実データの所管府省庁欄・ 府省庁欄に現れるか、又は法令(府省令・規則)の発令機関としてe-Gov法令API 実データに現れる、現存する国の行政機関(名称が主キーで、府省コードは 分かる場合のみ持つ。廃止済みの名称は`old-ministries.csv`により OLD_MINISTRYの未解決参照になり、このクラスのインスタンスにはならない)
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/org', 'title': '府省'})

    ministryCode: Optional[str] = Field(default=None, title="府省コード", description="""府省コード。分かる場合にのみ持つ任意の識別子プロパティ(裁定B12)。 現行の全府省を安定して網羅するコード出典が見つかっておらず、 Ministryの主キーは名称(skos:prefLabel)である""", json_schema_extra = { "linkml_meta": {'domain_of': ['Ministry']} })
    houjinBangou: Optional[str] = Field(default=None, title="法人番号", description="""国税庁が付与する13桁の法人番号。組織の正準ID。 required にしないのは、出典管理のためグラフをソース別に分けており、 1つのエンティティの記述が複数グラフに分かれるため。SHACL検証はグラフ単位 (グラフが置換の単位)なので、グラフを跨いだ必須制約は原理的に検証できない。 「全Organizationが法人番号を持つ」ことはCQのSPARQLテストで担保する""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    organizationKindCode: Optional[str] = Field(default=None, title="法人の種別", description="""法人番号公表サイトの法人種別コード""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    prefectureName: Optional[str] = Field(default=None, title="都道府県", description="""所在地の都道府県名""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    cityName: Optional[str] = Field(default=None, title="市区町村", description="""所在地の市区町村名""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })

    @field_validator('houjinBangou')
    def pattern_houjinBangou(cls, v):
        pattern=re.compile(r"^[0-9]{13}$")
        if isinstance(v, list):
            for element in v:
                if isinstance(element, str) and not pattern.match(element):
                    err_msg = f"Invalid houjinBangou format: {element}"
                    raise ValueError(err_msg)
        elif isinstance(v, str) and not pattern.match(v):
            err_msg = f"Invalid houjinBangou format: {v}"
            raise ValueError(err_msg)
        return v


class AbolishedGovernmentOrgan(GovernmentOrgan):
    """
    中央省庁等改革(2001年)等により廃止された、かつて国の行政機関で あった組織。旧省庁名の判定集合(`data/reference/old-ministries.csv`) に載る名称のうち、法令の対応表(`412CO0000000315`等)から後継が 解決できたものがこのクラスのインスタンスになる想定(C-1の `ministry_succession`参照)。解決できない名称は`OLD_MINISTRY`の 未解決参照のままで、このクラスのインスタンスにはならない (data/reference/old-ministries.csv・transform/old_ministries.py参照)
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/org', 'title': '廃止された行政機関'})

    succeededBy: list[str] = Field(default=..., title="後継機関", description="""この廃止された行政機関の事務を承継した現存の行政機関。**多値** (1つ以上)——1つの旧機関の異なる部分が異なる承継先を持つ実例がある (412CO0000000315「従前の府省等の相当の新府省等を定める政令」の対応表。 例: 総理府国土庁のうち防災局は内閣府へ、それ以外は国土交通省へ)。 C-1(ministry_succession)が抽出した対応表からの解決を想定するが、 このスロット自体は出典を限定しない""", json_schema_extra = { "linkml_meta": {'domain_of': ['AbolishedGovernmentOrgan']} })
    abolitionDate: date = Field(default=..., title="廃止日", description="""この行政機関が廃止された日付""", json_schema_extra = { "linkml_meta": {'domain_of': ['AbolishedGovernmentOrgan']} })
    houjinBangou: Optional[str] = Field(default=None, title="法人番号", description="""国税庁が付与する13桁の法人番号。組織の正準ID。 required にしないのは、出典管理のためグラフをソース別に分けており、 1つのエンティティの記述が複数グラフに分かれるため。SHACL検証はグラフ単位 (グラフが置換の単位)なので、グラフを跨いだ必須制約は原理的に検証できない。 「全Organizationが法人番号を持つ」ことはCQのSPARQLテストで担保する""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    organizationKindCode: Optional[str] = Field(default=None, title="法人の種別", description="""法人番号公表サイトの法人種別コード""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    prefectureName: Optional[str] = Field(default=None, title="都道府県", description="""所在地の都道府県名""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    cityName: Optional[str] = Field(default=None, title="市区町村", description="""所在地の市区町村名""", json_schema_extra = { "linkml_meta": {'domain_of': ['Organization']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })

    @field_validator('houjinBangou')
    def pattern_houjinBangou(cls, v):
        pattern=re.compile(r"^[0-9]{13}$")
        if isinstance(v, list):
            for element in v:
                if isinstance(element, str) and not pattern.match(element):
                    err_msg = f"Invalid houjinBangou format: {element}"
                    raise ValueError(err_msg)
        elif isinstance(v, str) and not pattern.match(v):
            err_msg = f"Invalid houjinBangou format: {v}"
            raise ValueError(err_msg)
        return v


class Law(Work):
    """
    法令。版(LawRevision)とは独立に、法令IDで同一性を持つ
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/law',
         'slot_usage': {'lawId': {'identifier': True, 'name': 'lawId'}},
         'title': '法令'})

    lawId: str = Field(default=..., title="法令ID", description="""e-Gov法令APIが付与する法令ID。法令の正準識別子。法令番号(lawNum)や 題名(lawTitle)は改正で変わり得るため、同一性の根拠にはしない""", json_schema_extra = { "linkml_meta": {'domain_of': ['Law', 'LawRevision']} })
    lawNum: Optional[str] = Field(default=None, title="法令番号", description="""法令番号(例: 「令和七年厚生労働省令第十号」)。年号・法令種別・府省名等を 含む文字列で、法令番号からの府省導出(経路1)の入力になる""", json_schema_extra = { "linkml_meta": {'domain_of': ['Law']} })
    lawNumType: Optional[str] = Field(default=None, title="法令の種別", description="""e-Gov法令APIが返す法令種別ラベル(Act/CabinetOrder/MinisterialOrdinance等)。 実データには例外がある(実測済み)ため、法令種別の判定は lawNum の文字列を正とし、 このスロットはAPIの生値をそのまま保持する""", json_schema_extra = { "linkml_meta": {'domain_of': ['Law']} })
    lawTitle: Optional[str] = Field(default=None, title="題名", description="""法令の題名(現行の正式名称)。題名改正で変わり得るため同一性の根拠にはしない(lawIdを使う)""", json_schema_extra = { "linkml_meta": {'domain_of': ['Law']} })
    abbrev: Optional[list[str]] = Field(default=None, title="略称", description="""法令の略称。e-Gov法令APIでは0件以上の複数件があり得る""", json_schema_extra = { "linkml_meta": {'domain_of': ['Law']} })
    promulgationDate: Optional[date] = Field(default=None, title="公布日", description="""公布日""", json_schema_extra = { "linkml_meta": {'domain_of': ['Law']} })
    repealStatus: Optional[str] = Field(default=None, title="廃止状態", description="""廃止状態(e-Gov法令APIの repeal_status に対応する分類文字列。現行・廃止等)""", json_schema_extra = { "linkml_meta": {'domain_of': ['Law']} })
    jurisdiction: Optional[list[str]] = Field(default=None, title="所管府省", description="""この法令を所管する府省等。法令番号からの解析(経路1)等で解決できた場合のみ設定する。 共管(複数府省の並記。例:「総理府・大蔵省令」)は府省ごとに複数のエッジを張る (設計書§7.2)。解決できない場合はこのスロットを設定せず、 core:UnresolvedReference を別に立てて unresolved_reason(OLD_MINISTRY/NO_CANDIDATE/ AMBIGUOUS)で理由を分類する(このスロット自体は未解決を表さない)""", json_schema_extra = { "linkml_meta": {'domain_of': ['Law']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class LawRevision(Event):
    """
    改正イベント。どの法令の・いつ施行の版かを表す(CQ8の器)
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/law', 'title': '法令の改正版'})

    lawId: Optional[str] = Field(default=None, title="法令ID", description="""e-Gov法令APIが付与する法令ID。法令の正準識別子。法令番号(lawNum)や 題名(lawTitle)は改正で変わり得るため、同一性の根拠にはしない""", json_schema_extra = { "linkml_meta": {'domain_of': ['Law', 'LawRevision']} })
    amendmentLawNum: Optional[str] = Field(default=None, title="改正法令番号", description="""この改正を行った法令の番号(改正法令番号)""", json_schema_extra = { "linkml_meta": {'domain_of': ['LawRevision']} })
    amendmentEnforcementDate: Optional[date] = Field(default=None, title="施行日", description="""この改正版の施行日。CQ8(指定時点における版の取得)の基準になる""", json_schema_extra = { "linkml_meta": {'domain_of': ['LawRevision']} })
    revisionStatus: Optional[str] = Field(default=None, title="改正時点の状態", description="""この改正版(LawRevision)時点での状態を表す文字列(e-Gov法令API由来)""", json_schema_extra = { "linkml_meta": {'domain_of': ['LawRevision']} })
    occurred_on: Optional[date] = Field(default=None, description="""この出来事が起きた日""", json_schema_extra = { "linkml_meta": {'domain_of': ['Event']} })
    involves_agent: Optional[str] = Field(default=None, title="関与した主体", description="""この出来事に関与した主体""", json_schema_extra = { "linkml_meta": {'domain_of': ['Event']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class BudgetProject(Work):
    """
    行政事業レビュー(RS)の予算事業。projectIdとfiscalYearの組で同一性を持つ (URIも両方を材料にする。上記projectIdのdocstring参照)
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/budget', 'title': '予算事業'})

    projectId: str = Field(default=..., title="事業ID", description="""行政事業レビュー(RS)の予算事業ID。**単独では一意でない** — 同じ projectIdが複数の予算年度に渡って存在するため(RSは1シートに直近5年度分の 予算履歴を束ねて持つ)、BudgetProjectの実際の同一性は (projectId, fiscalYear)の組で決まる(URIも両方を材料にする。 `uris.budget_uri`)。そのため law.yaml の lawId と違い、このスロットには `identifier: true` を付けない — 付けると「projectIdだけでインスタンスが 一意に決まる」という誤った制約をスキーマに刻んでしまう。同じ複合的な 同一性を持つ law.yaml の LawRevision(lawId + amendmentEnforcementDate + amendmentLawNum)も identifier を持たない、という既存の前例に揃える (Task 7 報告書の逸脱台帳を参照。ブリーフ本文は project_id(identifier)と 書いているが、この点だけ意図的に外した)""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject']} })
    projectName: Optional[str] = Field(default=None, title="事業名", description="""予算事業名(RSのレビューシートに記載された事業名)""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject']} })
    fiscalYear: int = Field(default=..., title="レビューシート年度", description="""この記述が対応する事業年度(RSのレビューシート自体の年度)。 budgetAmountは同じ年度の当初予算(合計)を指す (budget_summaryの「予算年度」列がこの値と一致する集計行)。RSは 1シートに直近5年度分の予算履歴を束ねて持つが、Task 7はレビューシート 自体の年度分のみを1つのBudgetProjectとしてモデル化する(過去4年度分の 履歴は対象外。Task 7報告書の逸脱台帳を参照)""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject',
                       'Expenditure',
                       'ExpenditureBlock',
                       'IndirectCost',
                       'AnnualBudget']} })
    ministry: Optional[str] = Field(default=None, title="所管府省庁", description="""所管府省庁。RSの政策所管府省庁欄(rs_columns.RS_COLのministry_name。 列5を採用する根拠はrs_columns.pyの照合記録)の名称で、Task 5の府省参照表と 突合する。突合できない場合はこのスロットを設定せず、 core:UnresolvedReference を別に立てる""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject']} })
    budgetAmount: Optional[int] = Field(default=None, title="予算額", description="""当初予算(合計)。単位は円(RSのCSVヘッダに単位表記は無いが、実データの 最大値(約30.04兆円)から円であると確認済み。rs_columns.py照合記録 「検証8」参照)。'0'(ゼロ予算)は有効な値であり欠損ではない (rs_columns.find_budget_aggregate_row のdocstring参照)""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject']} })
    basisLaw: Optional[list[str]] = Field(default=None, title="根拠法令", description="""この予算事業の根拠法令。RSの政策・施策・法令等ファイルが持つ法令IDでの 直結を主とし(e-Govスナップショットに存在することを検査し、解決できた 場合のみ設定する)、法令IDが欠落した引用は法令名・略称の完全一致で フォールバックする(曖昧照合はしない)。解決できない引用はこのスロットを 設定せず、core:UnresolvedReference を別に立てる。1つの法令を複数の 条項で引用しても、このスロットには法令単位で1エッジのみ張る (rs_columns.py照合記録「検証4」参照)""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class Expenditure(MonetaryItem):
    """
    予算事業からの1件の支出(支出先1件分)。金額(amount_jpy)はMonetaryItemから 継承する(core.yamlに既存の「金額(円)」スロットがあるため、budget独自の amountスロットは追加しない。Task 7報告書の逸脱台帳を参照)。支出先の 表示名(束ね行なら「その他」等の集約ラベル)はEntityから継承する core:label(skos:prefLabel)に持たせる(recipientLabel等の専用スロットは 追加しない。理由は同上)。センチネル法人番号の行の表示名は`payeeLabel` が別に持つ(上記recipientのdocstring・B18参照)
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/budget',
         'slot_usage': {'fiscalYear': {'description': 'このExpenditureが属するBudgetProjectと同じRSレビューシートの年度 '
                                                      '(URIの構成要素でもある。`uris.expenditure_uri`)。**支出の実際の '
                                                      '支払年度ではない** — '
                                                      'task-7-review.md指摘7の実測: RS '
                                                      '2025シートの '
                                                      '支出先ファイルは実はFY2024の執行実績であり(事業ごとのΣ[23]と '
                                                      'budget_summaryのFY2024執行額[19]の比較で、中央比1.0000・完全一致 '
                                                      '32.3%を確認)、支出先ファイル自身の事業年度列は193,912行すべて '
                                                      "'2025'固定でFY2024/2025を区別する列を持たない。したがって "
                                                      '`budgetAmount`(FY2025当初予算)と`Σ '
                                                      'amount_jpy`(FY2024執行)を '
                                                      '同じBudgetProjectの下で単純に比較すると、年度の異なる2つの値を '
                                                      '比べることになる(URIのキーとリテラルの意味を分けるモデル変更は '
                                                      'Task '
                                                      '7の範囲外。controllerの裁定を仰いだ懸念として報告書に記載)',
                                       'name': 'fiscalYear'},
                        'project': {'name': 'project', 'required': True}},
         'title': '支出'})

    project: str = Field(default=..., title="予算事業", description="""この支出が属する予算事業""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure',
                       'ExpenditureBlock',
                       'IndirectCost',
                       'AnnualBudget']} })
    recipient: Optional[str] = Field(default=None, title="支払先", description="""この支出の支払先。法人番号による直結を主とし、無い場合は名称正規化の 一意一致でフォールバックする。このスロットを設定しない場合が3つある: (1)「その他」等への束ね行(RSのその他支出先フラグ、またはその他支出先名。 rs_columns.py照合記録「検証7」参照) — 黙って支出自体を落とすわけではなく core:label に表示名を残す。(2) RSが「法人番号を持たない支払先」(個人・ 職員等)に使うセンチネル法人番号(`9999999999999`。法人番号の検査数字は 満たすが実在しない。task-7-review.md指摘1・B18裁定)— この場合も core:UnresolvedReferenceは立てない(照合すべき実体がそもそも存在しない ので「未解決」と呼ぶと嘘になる)代わりに`payeeLabel`に表示名を残す。 (3) 解決を試みて失敗した場合(束ね行・センチネルのいずれでもないのに 一致しない)は core:UnresolvedReference を別に立てる""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure']} })
    fiscalYear: int = Field(default=..., title="レビューシート年度", description="""このExpenditureが属するBudgetProjectと同じRSレビューシートの年度 (URIの構成要素でもある。`uris.expenditure_uri`)。**支出の実際の 支払年度ではない** — task-7-review.md指摘7の実測: RS 2025シートの 支出先ファイルは実はFY2024の執行実績であり(事業ごとのΣ[23]と budget_summaryのFY2024執行額[19]の比較で、中央比1.0000・完全一致 32.3%を確認)、支出先ファイル自身の事業年度列は193,912行すべて '2025'固定でFY2024/2025を区別する列を持たない。したがって `budgetAmount`(FY2025当初予算)と`Σ amount_jpy`(FY2024執行)を 同じBudgetProjectの下で単純に比較すると、年度の異なる2つの値を 比べることになる(URIのキーとリテラルの意味を分けるモデル変更は Task 7の範囲外。controllerの裁定を仰いだ懸念として報告書に記載)""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject',
                       'Expenditure',
                       'ExpenditureBlock',
                       'IndirectCost',
                       'AnnualBudget']} })
    payeeLabel: Optional[str] = Field(default=None, title="支払先の表示名", description="""支払先の表示名(RS上の名称。「個人Ａ」等)。`recipient`がセンチネル 法人番号(B18)により未設定になったExpenditureだけが持つ — 束ね行は core:label(skos:prefLabel)で表示名を既に持つため重複させず、 解決に失敗した行(NO_CANDIDATE/AMBIGUOUS)はcore:unresolved_textが 同じ役割を果たすため、このスロットは「照合対象ではないと分かっている」 行専用にする(task-7-review.md指摘1)""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure']} })
    role: Optional[str] = Field(default=None, title="役割", description="""RSの[16]事業を行う上での役割の文言をそのまま保存する(verbatim。 解釈しない — LangStringではなく識別子的なコード値に近い扱いとして plainなstringにする。B20裁定)。「一次支出先」「間接補助事業者」 「再委託」等の値が実データに現れ、事業内の支出額を段を区別せず単純合計 すると通過金を二重に数える(task-7-review.md指摘8)。この段を集計から どう扱うか(モデル化するか、一次支出先のみを対象にするか)はTask 9の 裁定事項であり、Task 7はデータを保存するだけにとどめる""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure', 'ExpenditureBlock']} })
    recipientMatchCategory: RecipientMatchCategoryEnum = Field(default=..., title="支払先の照合区分", description="""支払先の照合がどう分類されたかを、パイプライン自身の判定 (`rs.resolve_recipient`/`rs.build_projects`が既に下した決定)から そのまま書く。**すべてのExpenditureが必ず1つを持つ**(推論し直さない — D-2裁定)。CQ6(cq06-unresolved-recipients-per-project.rq)は以前、 `recipient`/`payeeLabel`/core:UnresolvedReferenceの有無から3重の OPTIONALで**この分類を推論していた**。73,919件に対して149.875秒 かかり(主語側が未束縛の`?u core:unresolvedFor ?e`逆引きが主因で 索引が効きにくい)、**かつ「不在から推論する」構造そのものがB42の 欠陥の原因だった**(sentinelという名前がグラフ上区別できない2種類 〔センチネル法人番号・実在しない法人番号〕の合算であることを、 推論だけでは見分けられなかった)。このスロットを明示することで、 cq06は単一の結合になり、読み手も「何が無いか」から推論せずに済む。 旧クエリ(OPTIONAL推論)と新クエリ(このスロットを直接読む)が同じ 結果を返すことは、ビルド時に`jgkg.pipeline`が突き合わせる (`queries/cq/legacy-cq06-optional-inference.rq`参照)""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure']} })
    inBlock: Optional[str] = Field(default=None, title="属する支出先ブロック", description="""この支出(支出先1件分)が、どの支出先ブロック=資金の流れのどの段に 属するか。**これが無いと、支出を段の区別なく合計してしまう** (裁定B96で29.9兆円の重複として実測した誤りそのもの)。 `role`は従来Expenditure側にも伝播させているが(B20)、役割は一次データ上 ブロック行にしか現れない属性であり、本来の持ち主はブロック側である""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure']} })
    amount_jpy: Optional[int] = Field(default=None, title="金額(円)", description="""金額(円)""", json_schema_extra = { "linkml_meta": {'domain_of': ['MonetaryItem']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class ExpenditureBlock(MonetaryItem):
    """
    資金の流れの1つの段。同じ役割を担う支出先をRSがまとめた単位で、 一次データの呼称は「支出先ブロック」(裁定B97)。 同一性は(fiscalYear, projectId, blockId)の組で決まる。
    **このクラスがナレッジグラフに必要な理由**: 支出(Expenditure)は 支出先1件分の金額を持つが、**同じお金が流れの段ごとに何度も記録される**。 実測(2026-09-11): 児童手当等交付金では1,401,293,745,413円が 「国→市町村(1,741先)」と「市町村→児童手当受給者(7,789,939人)」の 2ブロックに同額で現れる。段を区別せず合計すると全体で **29.9兆円**を二重に数える。このクラスと`paidByGovernment`があれば、 入口だけを合計して重複を除いた額を出せる。
    ブロックの合計支出額はMonetaryItemから継承する`amount_jpy`に持たせる (Expenditureと同じ扱い。budget独自のamountスロットは追加しない)。
    **危険: `amount_jpy`が3つの粒度に載る。** このクラスの追加により、 同じ述語がExpenditure(支出先1件分)・ExpenditureBlock(段の合計)・ IndirectCost(国自身の支出)の3種類の主語に付く。 `SELECT (SUM(?a)) WHERE { ?x core:amount_jpy ?a }` のような **型で絞らない合計は、以前より悪い答えを返す**(ブロックと支出を 両方数えるため約2倍になる)。国が支払った額を出す正しいクエリは `queries/cq/cq12-government-paid-total.rq` である。
    **不変条件(実測2026-09-11、19,125ブロック全件で完全一致・差0円)**: ブロックの`amount_jpy`は、そのブロックに属するExpenditureの `amount_jpy`の総和に等しい。一次データの列17(ブロックの合計支出額)と 列23(支出先の合計支出額)の関係そのものであり、**取り込みが ブロックへの割り当てを誤っていれば崩れる**ので、ビルド時の検査に使える。 ブロック名(「市町村」「児童手当受給者」等)はEntityから継承する `core:label`(skos:prefLabel)に持たせる。実測: 5-1と5-2の両方に現れる 18,988ブロックすべてで、2つのファイルのブロック名が**一致する** (食い違い0件)。
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/budget',
         'slot_usage': {'fiscalYear': {'description': 'このブロックが属するBudgetProjectと同じRSレビューシートの年度 '
                                                      '(URIの構成要素でもある)。**支出の実際の支払年度ではない** '
                                                      '— Expenditureの同名スロットと同じ事情(RS '
                                                      '2025シートの支出先情報は '
                                                      '実はFY2024の執行実績である。budget.yamlのExpenditure.fiscalYear '
                                                      'のdocstring参照)',
                                       'name': 'fiscalYear'},
                        'project': {'name': 'project', 'required': True}},
         'title': '支出先ブロック'})

    blockId: str = Field(default=..., title="支出先ブロック番号", description="""RSの支出先ブロック番号(\"A\"/\"B\"/…/\"AA\"…)。**単独では一意でない** — 事業ごとに振り直されるため、ExpenditureBlockの同一性は (fiscalYear, projectId, blockId)の組で決まる(URIも3つを材料にする。 `uris.expenditure_block_uri`)。そのためprojectIdと同じ理由で `identifier: true`は付けない。実測(2026-09-11): 19,125ブロックすべてで (事業, ブロック番号)に対しブロック名とブロック合計支出額が一意に決まる""", json_schema_extra = { "linkml_meta": {'domain_of': ['ExpenditureBlock']} })
    project: str = Field(default=..., title="予算事業", description="""この支出が属する予算事業""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure',
                       'ExpenditureBlock',
                       'IndirectCost',
                       'AnnualBudget']} })
    fiscalYear: int = Field(default=..., title="レビューシート年度", description="""このブロックが属するBudgetProjectと同じRSレビューシートの年度 (URIの構成要素でもある)。**支出の実際の支払年度ではない** — Expenditureの同名スロットと同じ事情(RS 2025シートの支出先情報は 実はFY2024の執行実績である。budget.yamlのExpenditure.fiscalYear のdocstring参照)""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject',
                       'Expenditure',
                       'ExpenditureBlock',
                       'IndirectCost',
                       'AnnualBudget']} })
    role: Optional[str] = Field(default=None, title="役割", description="""RSの[16]事業を行う上での役割の文言をそのまま保存する(verbatim。 解釈しない — LangStringではなく識別子的なコード値に近い扱いとして plainなstringにする。B20裁定)。「一次支出先」「間接補助事業者」 「再委託」等の値が実データに現れ、事業内の支出額を段を区別せず単純合計 すると通過金を二重に数える(task-7-review.md指摘8)。この段を集計から どう扱うか(モデル化するか、一次支出先のみを対象にするか)はTask 9の 裁定事項であり、Task 7はデータを保存するだけにとどめる""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure', 'ExpenditureBlock']} })
    payeeCount: Optional[int] = Field(default=None, title="支出先の数", description="""このブロックに含まれる支出先の数(RSの[15]支出先の数)。**法人の数とは 限らない** — 個人が対象のブロックでは人数が入る(実測: 児童手当等交付金の 「児童手当受給者」ブロックは7,789,939)。RSの表示名をそのまま使う""", json_schema_extra = { "linkml_meta": {'domain_of': ['ExpenditureBlock']} })
    paidByGovernment: Optional[bool] = Field(default=None, title="国自身が支払った", description="""このブロックへ、担当組織(国)が自ら支払ったか(RSの[15]担当組織からの支出)。 **資金の流れの入口を機械的に判定する唯一の手がかりであり、裁定B97の核心 である。** 支出額を段の区別なく全部足すと29.9兆円の重複が出る(実測)が、 このスロットが真のブロックだけを合計すれば重複を除いた額になる。 実測(2026-09-11): この印が付く行は22列ファイルの23,381行中、 支出元ブロックが**必ず空**(例外0件)であり、「国が起点である」という 読み方と矛盾しない。ただし`fundedBy`と排他ではない — **国からの支払いと他ブロックからの流入が混在するブロックが9件ある** (実測)。したがって「入口の合計」はそれらのブロックの全額を含み、 その分だけ過大になりうる(9/13,172ブロック)""", json_schema_extra = { "linkml_meta": {'domain_of': ['ExpenditureBlock']} })
    fundedBy: Optional[list[str]] = Field(default=None, title="資金の出どころ", description="""このブロックの資金が、同じ事業内のどのブロックから流れてきたか (RSの[13]支出元の支出先ブロック → [16]支出先の支出先ブロック の辺を、 **受け取る側から見た向き**で持つ)。1ブロックが自分の出どころと 入口フラグの両方を自分の上に持つため、「このお金はどこから来たか」が 1つの主語だけで読める。実測の多重度は1が7,099・最大9。 **国が起点の場合はこのスロットを持たず`paidByGovernment`が真になる。** 借入金や回収金のように「国の支出ではないが事業に流れ込む資金」は 出どころ側のブロックとして現れ、入口フラグを持たない (実測: 独立行政法人国際協力機構有償資金協力部門への出資の 「財政融資資金借入金」ブロック)""", json_schema_extra = { "linkml_meta": {'domain_of': ['ExpenditureBlock']} })
    flowNote: Optional[list[str]] = Field(default=None, title="資金の流れの補足情報", description="""RSの[18]資金の流れの補足情報をそのまま保存する(verbatim。解釈しない。 `role`とは別物である — 実測例: 同じブロックで役割が「システム開発・設計」、 補足情報が「再委託」)。**辺ではなくブロック側に持たせる** — 一次データでは(支出元, 支出先)の対に対して付くが、それを保つには 辺の実体化が必要になり、自由記述1つのために**7,300本の辺**を クラスにすることになる(実測2026-09-11: 辺の行7,494・重複を除いた (事業,支出元,支出先)が7,300・出どころを持つブロックが7,180。 **以前ここに書いていた「7,180本の辺」は辺ではなくブロックの数で、 単位を誤っていた** —— 実装者の指摘で訂正)。**実測: 同じブロックに異なる補足情報が複数付くのは 4,481ブロック中14件だけ**なので、multivaluedな集合として持ち、 「どの出どころに対応する補足か」は保持しない(意図的な逸脱)""", json_schema_extra = { "linkml_meta": {'domain_of': ['ExpenditureBlock']} })
    amount_jpy: Optional[int] = Field(default=None, title="金額(円)", description="""金額(円)""", json_schema_extra = { "linkml_meta": {'domain_of': ['MonetaryItem']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class IndirectCost(MonetaryItem):
    """
    支出先を介さず国が自ら支払う間接経費(RSの[19][20][21])。一次データの 呼称をそのまま使う。**支出先の表(5-1)には現れないため、 ExpenditureとExpenditureBlockだけでは取りこぼす** — 実測 (2026-09-11): 2,432件・32,896,230,966円。「国が支払った額」を出すとき、 入口ブロックの合計にこれを加える必要がある(裁定B97)。
    金額はMonetaryItemから継承する`amount_jpy`、項目名(「講師謝金」 「委員等旅費」等)はEntityから継承する`core:label`に持たせる。 同一性は(fiscalYear, projectId, 項目名)で決まる — 実測: 2,432行すべてでこの組が一意(重複0件。空白を正規化しても一意)。 **項目名をURIに使うため長くなる**が、実測で許容範囲: パーセント エンコード後の項目名は中央値36文字・最大495文字で、URI全体の最大は 556文字(一般的な上限2,000文字の27.8%)。連番にすればURIは短くなるが、 RS側の行順が変わるとIDが動く —— 項目名は一意で意味を持つ自然キーなので そちらを採る(`unresolved_*_uri`が名称をエンコードするのと同じ立場)。
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/budget',
         'slot_usage': {'project': {'name': 'project', 'required': True}},
         'title': '国自らが支出する間接経費'})

    project: str = Field(default=..., title="予算事業", description="""この支出が属する予算事業""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure',
                       'ExpenditureBlock',
                       'IndirectCost',
                       'AnnualBudget']} })
    fiscalYear: int = Field(default=..., title="レビューシート年度", description="""この記述が対応する事業年度(RSのレビューシート自体の年度)。 budgetAmountは同じ年度の当初予算(合計)を指す (budget_summaryの「予算年度」列がこの値と一致する集計行)。RSは 1シートに直近5年度分の予算履歴を束ねて持つが、Task 7はレビューシート 自体の年度分のみを1つのBudgetProjectとしてモデル化する(過去4年度分の 履歴は対象外。Task 7報告書の逸脱台帳を参照)""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject',
                       'Expenditure',
                       'ExpenditureBlock',
                       'IndirectCost',
                       'AnnualBudget']} })
    amount_jpy: Optional[int] = Field(default=None, title="金額(円)", description="""金額(円)""", json_schema_extra = { "linkml_meta": {'domain_of': ['MonetaryItem']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class AnnualBudget(MonetaryItem):
    """
    1つの予算事業の、1つの会計年度についての予算と執行の記録(裁定B99)。 同一性は(fiscalYear, projectId, budgetFiscalYear)の組で決まる —— 「どのレビューシートが、どの事業の、どの年度について言っているか」。
    **このクラスが必要な理由**: BudgetProjectは`budgetAmount`(レビュー シート年度の当初予算)しか持たず、**「増えた・減った」に答えられない**。 ところがRSのbudget_summaryは**直近5年度分(2021〜2025)の予算履歴を 既に持っていた**(実測2026-09-11)。裁定B96の追記で「経年比較には 2024年度の配布ファイルが必要」と書いたのは誤りで、**取得は不要だった**。
    **`amount_jpy`(MonetaryItemから継承)は使わない。** このクラスは 名前の付いた金額を8つ持つので、そのうち1つを汎用スロットに載せると `SUM(?amount_jpy)`の意味がまた変わる(`ExpenditureBlock`のdocstringに 書いた「3粒度に載る」危険をこれ以上広げない)。**軸はMonetaryItemの ままにする** —— 金額についての記録であり、出来事でも主体でもない。
    **恒等式(実測: 5年度すべてで差0円)**:

        initialBudget + supplementaryBudget
          + carriedOverFromPreviousYear + reserveFund
        = totalBudgetAvailable

    ビルド時に検査する。この恒等式が、2021年度の「当初予算107.1兆円に 対し執行額128.1兆円」という一見異常な並びを説明する(実際の分母は 150.2兆円、執行率85.3%)。
    **金額は負値を取りうる。非負を仮定してはいけない(実測2026-09-11。 集計行23,036件を検査)**:
    | スロット | 負値の件数 | 最小 | |---|---:|---:| | `supplementaryBudget` | 589 | -24,609,169,000円(事業648 FY2021) | | `reserveFund` | 825 | **-518,000,000,000円**(事業2617 FY2021) | | `carriedOverFromPreviousYear` | 1 | -3,197,015,000円(事業3788 FY2023) | | `carriedOverToNextYear` | 1 | -3,197,015,000円(事業3788 FY2022) | | `initialBudget` / `totalBudgetAvailable` / `executedAmount` / `nextYearRequest` | **0** | — |
    減額補正・予備費の配分替えが負の値として現れる。**`minimum_value: 0` やSHACLの非負制約を後から足すと、実データの1,416件が弾かれる。** 集計・UI・棒グラフの描画も負値で壊れうる(棒の長さを負にできない)。 恒等式(下記)は負値を含んだまま差0円で成立する。
    **翌年度要求額(RSの[22])もモデル化する(`nextYearRequest`)。** controllerは当初これを「集計行23,036件すべてで空」と記録していたが、 **それは誤りだった** —— 実際は23,036件すべてが非空で、 `'45013000.0'` のような小数表記を取る(このファイルで唯一の形)。 controllerの測定スクリプトが`.isdigit()`で判定していたため、 **値のある列を「空」と誤認していた**(実装者の指摘で訂正)。 空なのは明細行側の列41「翌年度要求額」の方である。
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/budget',
         'slot_usage': {'fiscalYear': {'description': 'この記録が載っている**レビューシート自体の年度**。 '
                                                      '対象の会計年度は`budgetFiscalYear`が持つ。2025年のシートは '
                                                      '2021〜2025について語るので、この2つは一致しないのが普通である',
                                       'name': 'fiscalYear'},
                        'project': {'name': 'project', 'required': True}},
         'title': '年度ごとの予算と執行'})

    project: str = Field(default=..., title="予算事業", description="""この支出が属する予算事業""", json_schema_extra = { "linkml_meta": {'domain_of': ['Expenditure',
                       'ExpenditureBlock',
                       'IndirectCost',
                       'AnnualBudget']} })
    fiscalYear: int = Field(default=..., title="レビューシート年度", description="""この記録が載っている**レビューシート自体の年度**。 対象の会計年度は`budgetFiscalYear`が持つ。2025年のシートは 2021〜2025について語るので、この2つは一致しないのが普通である""", json_schema_extra = { "linkml_meta": {'domain_of': ['BudgetProject',
                       'Expenditure',
                       'ExpenditureBlock',
                       'IndirectCost',
                       'AnnualBudget']} })
    budgetFiscalYear: int = Field(default=..., title="予算年度", description="""この予算・執行の記録が対象とする会計年度(RSの[13]予算年度)。 **`fiscalYear`(レビューシート自体の年度)とは別物である** —— 2025年度のレビューシートは**直近5年度分(2021〜2025)の予算履歴を 束ねて持っている**(実測2026-09-11: budget_summary 47,100行の 予算年度の分布は 2021:7,180 / 2022:7,683 / 2023:9,915 / 2024:10,614 / 2025:11,708行)。この2つを同じスロットにすると 「いつのシートが、いつの年度について何と言っているか」が消える。""", json_schema_extra = { "linkml_meta": {'domain_of': ['AnnualBudget']} })
    initialBudget: Optional[int] = Field(default=None, title="当初予算", description="""その予算年度の当初予算(合計)。RSの[14]当初予算（合計）。
**`budgetAmount`とは意図的に別のスロットにしている(裁定B99)。** 両者は同じ列を出典とするが粒度が違う —— `budgetAmount`は BudgetProjectが持つ「レビューシート年度の予算額」(5,794件)で、 こちらはAnnualBudgetが持つ「各予算年度の当初予算」(23,036件)。 **同じスロット名にすると`SUM(?budgetAmount)`が粒度をまたいで 二重に数える**(`ExpenditureBlock`で`amount_jpy`が3粒度に載った のと同じ危険。`ExpenditureBlock`のdocstring参照)。 表示名も「予算額」と「当初予算」で区別する(RS自身が列14を 「当初予算（合計）」と呼ぶ)。
**不変条件(実測)**: BudgetProjectの`budgetAmount`は、同じ事業の レビューシート年度のAnnualBudgetの`initialBudget`に等しい (どちらも`find_budget_aggregate_row`が選ぶ同じ行の同じ列から来る)。 ビルド時に検査する。""", json_schema_extra = { "linkml_meta": {'domain_of': ['AnnualBudget']} })
    supplementaryBudget: Optional[int] = Field(default=None, title="補正予算", description="""その予算年度の補正予算(合計)。RSの[15]補正予算（合計）""", json_schema_extra = { "linkml_meta": {'domain_of': ['AnnualBudget']} })
    carriedOverFromPreviousYear: Optional[int] = Field(default=None, title="前年度からの繰越し", description="""前年度から繰り越された額(合計)。RSの[16]前年度からの繰越し（合計）""", json_schema_extra = { "linkml_meta": {'domain_of': ['AnnualBudget']} })
    reserveFund: Optional[int] = Field(default=None, title="予備費等", description="""予備費等(合計)。RSの[17]予備費等（合計）""", json_schema_extra = { "linkml_meta": {'domain_of': ['AnnualBudget']} })
    totalBudgetAvailable: Optional[int] = Field(default=None, title="歳出予算現額", description="""その年度に実際に使える額の合計(歳出予算現額)。RSの[18]計（歳出予算現額合計）。
**執行額を比べるべき分母はこれであり、当初予算ではない(裁定B99)。** 実測(2026-09-11、5年度すべて)で次の恒等式が**差0円で成立する**:

    当初予算 + 補正予算 + 前年度からの繰越し + 予備費等 = 歳出予算現額

この列が無いと、2021年度の「当初予算107.1兆円に対し執行額128.1兆円」 という一見異常な並びを説明できない —— 実際の分母は歳出予算現額 150.2兆円で、執行率は85.3%である。**裁定B96が「予算額と支出額を 並べるな」と言ったのは正しかったが、正しい分母がこの列にあった。**""", json_schema_extra = { "linkml_meta": {'domain_of': ['AnnualBudget']} })
    executedAmount: Optional[int] = Field(default=None, title="執行額", description="""その年度に実際に執行された額(合計)。RSの[19]執行額（合計）。
**この列は資金の流れ(ExpenditureBlock)の計算に一切使っていないため、 独立した検証のオラクルになる(裁定B98)。** 実測: FY2024の執行額 128,407,860,724,145円に対し、CQ12(入口ブロック+間接経費)が98.83%、 構造からの推論を含めると100.086%で一致した。裁定B20が挙げた 「比が正確に2.0/3.0になる245事業」のうち243事業が比1.0に直った。
**レビューシート年度(2025)の執行額は0である**(まだ執行されていない。 実測: 5,794事業すべて)。欠損ではなく「その時点でまだ無い」。""", json_schema_extra = { "linkml_meta": {'domain_of': ['AnnualBudget']} })
    carriedOverToNextYear: Optional[int] = Field(default=None, title="翌年度への繰越し", description="""翌年度へ繰り越した額(合計)。RSの[21]翌年度への繰越し(合計）。 ある年度の`carriedOverToNextYear`は、次の年度の `carriedOverFromPreviousYear`と対応するはずだが、**事業単位では 一致を仮定しない**(事業の分割・統合・終了があるため)。""", json_schema_extra = { "linkml_meta": {'domain_of': ['AnnualBudget']} })
    nextYearRequest: Optional[int] = Field(default=None, title="翌年度要求額", description="""翌年度について要求した額(合計)。RSの[22]翌年度要求額（合計）。 **この列だけが小数表記を取る**(`'45013000.0'`)。値そのものは 全件が整数(実測: 23,036件すべてで小数部0)なので`integer`で持つ。 `transform.rs.normalize_amount`が末尾の`.0`を落とす実装になっており (Task 7の時点でこの形が記録されていた)、取り込み側の対応は済んでいる。
**これが答えられるようにする問い**: 「いくら要求して、いくら付いたか」。 年度Yの`nextYearRequest`は年度Y+1の`initialBudget`と対応する。 実測(両年度に存在する事業に限る):
| | 要求 | 実際に付いた当初予算 | 比 | |---|---:|---:|---:| | 2021→2022 | 111.3兆 | 107.8兆 | 96.9% | | 2022→2023 | 112.3兆 | 111.5兆 | 99.2% | | 2023→2024 | 122.1兆 | 120.8兆 | 98.9% | | 2024→2025 | 123.5兆 | 122.8兆 | 99.4% |
**事業単位では一致を仮定しない**(完全一致は年度あたり1,243〜2,307件で、 両年度にある事業の3〜4割)。事業の分割・統合・査定があるため。""", json_schema_extra = { "linkml_meta": {'domain_of': ['AnnualBudget']} })
    amount_jpy: Optional[int] = Field(default=None, title="金額(円)", description="""金額(円)""", json_schema_extra = { "linkml_meta": {'domain_of': ['MonetaryItem']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class ReviewDetail(Work):
    """
    年度別事業の公開API詳細原本。担当者UUIDは人の永続的同一性とはみなさない。
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/review', 'title': '行政事業レビューの詳細'})

    reviewProject: str = Field(default=..., title="対象事業", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewSupplement']} })
    apiUuid: str = Field(default=..., title="原資料のUUID", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail',
                       'ReviewActivity',
                       'ReviewResponsibility',
                       'ReviewSupplement']} })
    sourceUrl: str = Field(default=..., title="原本の取得URL", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewSupplement']} })
    retrievedAt: datetime  = Field(default=..., title="原本の取得日時", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewSupplement']} })
    sourceSha256: Optional[str] = Field(default=None, title="原本のSHA-256", description="""取得した一次資料のバイト列のSHA-256。レイクのスナップショットと一致し、 KGから入力バイト列まで遡れる(レビューI1)。値はレイクのメタデータから取る""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewSupplement']} })
    sourcePointer: str = Field(default=..., title="原本内のJSON Pointer", description="""RFC 6901のJSON Pointer。空文字は原本全体を指す。""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail',
                       'ReviewActivity',
                       'ReviewResponsibility',
                       'ReviewSupplement']} })
    detailJson: str = Field(default=..., title="原本の構造化記述", description="""原本JSONの値を保持する。名称や関係を推測して補完しない。""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewResponsibility', 'ReviewSupplement']} })
    purpose: Optional[str] = Field(default=None, title="事業の目的", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail']} })
    task: Optional[str] = Field(default=None, title="解決すべき課題", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail']} })
    overview: Optional[str] = Field(default=None, title="事業の概要", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail']} })
    activity: Optional[list[str]] = Field(default=None, title="記載された活動", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail']} })
    responsibility: Optional[list[str]] = Field(default=None, title="記載された担当", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class ReviewActivity(Event):
    """
    シートの年度に記載された活動。開催日や参加を推測せず、具体的な発生日は未設定とする。
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/review',
         'title': 'レビューシートに記載された活動'})

    reviewDetail: str = Field(default=..., title="記載元のレビュー詳細", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewActivity', 'ReviewResponsibility']} })
    apiUuid: str = Field(default=..., title="原資料のUUID", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail',
                       'ReviewActivity',
                       'ReviewResponsibility',
                       'ReviewSupplement']} })
    sourcePointer: str = Field(default=..., title="原本内のJSON Pointer", description="""RFC 6901のJSON Pointer。空文字は原本全体を指す。""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail',
                       'ReviewActivity',
                       'ReviewResponsibility',
                       'ReviewSupplement']} })
    activityContent: str = Field(default=..., title="活動内容", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewActivity']} })
    occurred_on: Optional[date] = Field(default=None, description="""この出来事が起きた日""", json_schema_extra = { "linkml_meta": {'domain_of': ['Event']} })
    involves_agent: Optional[str] = Field(default=None, title="関与した主体", description="""この出来事に関与した主体""", json_schema_extra = { "linkml_meta": {'domain_of': ['Event']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class ReviewResponsibility(Work):
    """
    シート別の担当者記述。氏名だけによる人物の名寄せを行わない。
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/review',
         'title': 'レビューシートの担当記述'})

    reviewDetail: str = Field(default=..., title="記載元のレビュー詳細", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewActivity', 'ReviewResponsibility']} })
    apiUuid: str = Field(default=..., title="原資料のUUID", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail',
                       'ReviewActivity',
                       'ReviewResponsibility',
                       'ReviewSupplement']} })
    sourcePointer: str = Field(default=..., title="原本内のJSON Pointer", description="""RFC 6901のJSON Pointer。空文字は原本全体を指す。""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail',
                       'ReviewActivity',
                       'ReviewResponsibility',
                       'ReviewSupplement']} })
    personName: str = Field(default=..., title="担当者氏名", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewResponsibility']} })
    responsibilityRole: str = Field(default=..., title="原資料の担当区分", description="""APIのpeople_in_charge・business_managers等のフィールド名。役職名を合成しない。""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewResponsibility']} })
    detailJson: str = Field(default=..., title="原本の構造化記述", description="""原本JSONの値を保持する。名称や関係を推測して補完しない。""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewResponsibility', 'ReviewSupplement']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


class ReviewSupplement(Work):
    """
    事業別の追加API原本。抽出した関係の根拠位置は成果物のtrace.jsonlでも記録する。
    """
    linkml_meta: ClassVar[LinkMLMeta] = LinkMLMeta({'from_schema': 'https://jgkg.norr-tech.com/def/review',
         'title': '行政事業レビューの追加情報'})

    reviewProject: str = Field(default=..., title="対象事業", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewSupplement']} })
    apiUuid: str = Field(default=..., title="原資料のUUID", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail',
                       'ReviewActivity',
                       'ReviewResponsibility',
                       'ReviewSupplement']} })
    sourceUrl: str = Field(default=..., title="原本の取得URL", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewSupplement']} })
    retrievedAt: datetime  = Field(default=..., title="原本の取得日時", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewSupplement']} })
    sourceSha256: Optional[str] = Field(default=None, title="原本のSHA-256", description="""取得した一次資料のバイト列のSHA-256。レイクのスナップショットと一致し、 KGから入力バイト列まで遡れる(レビューI1)。値はレイクのメタデータから取る""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewSupplement']} })
    sourcePointer: str = Field(default=..., title="原本内のJSON Pointer", description="""RFC 6901のJSON Pointer。空文字は原本全体を指す。""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail',
                       'ReviewActivity',
                       'ReviewResponsibility',
                       'ReviewSupplement']} })
    detailJson: str = Field(default=..., title="原本の構造化記述", description="""原本JSONの値を保持する。名称や関係を推測して補完しない。""", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewDetail', 'ReviewResponsibility', 'ReviewSupplement']} })
    resourceName: str = Field(default=..., title="追加APIの収集単位", json_schema_extra = { "linkml_meta": {'domain_of': ['ReviewSupplement']} })
    id: str = Field(default=..., description="""このリソースのURI""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity']} })
    label: Optional[str] = Field(default=None, description="""人間が読む名称""", json_schema_extra = { "linkml_meta": {'domain_of': ['Entity'], 'slot_uri': 'skos:prefLabel'} })


# Model rebuild
# see https://pydantic-docs.helpmanual.io/usage/models/#rebuilding-a-model
Entity.model_rebuild()
Agent.model_rebuild()
Work.model_rebuild()
Place.model_rebuild()
Event.model_rebuild()
MonetaryItem.model_rebuild()
Concept.model_rebuild()
UnresolvedReference.model_rebuild()
Organization.model_rebuild()
GovernmentOrgan.model_rebuild()
Ministry.model_rebuild()
AbolishedGovernmentOrgan.model_rebuild()
Law.model_rebuild()
LawRevision.model_rebuild()
BudgetProject.model_rebuild()
Expenditure.model_rebuild()
ExpenditureBlock.model_rebuild()
IndirectCost.model_rebuild()
AnnualBudget.model_rebuild()
ReviewDetail.model_rebuild()
ReviewActivity.model_rebuild()
ReviewResponsibility.model_rebuild()
ReviewSupplement.model_rebuild()
