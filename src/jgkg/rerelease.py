"""公開済みの版の `kg.nq` から、支払先の名前を外した版を作り直す(裁定B128)。

原本が公式サイトから無くなっていて、パイプラインで一から作り直せない版がある。
名前を外す規則を変えたときと、本人の求めで名前を外すとき
(`JGKG_WITHHELD_NAMES_FILE`)に使う。`scripts/build.sh
--from-release <ディレクトリ>` から、パイプラインの代わりに呼ばれる。

**検証は省かない。** 元の `kg.nq` を manifest のsha256と照合し、書き換えた後の内容を
SHACLと参照整合で検査してから渡す。
"""
import argparse
import json
from pathlib import Path

from rdflib import Dataset, URIRef

from jgkg import build, payee_names, validate
from jgkg.config import get_settings
from jgkg.pipeline import REPORT_NAME, SHAPES_DIR

#: 支払先の法人だけを持つ大きなグラフ。1件ずつの形は元の版で検証済みで、ここでは
#: 書き換えないので、番号の集合だけを参照整合に使う。
_LARGE_GRAPHS = ("/graph/houjin-bangou-payees/", "/graph/houjin-bangou-all/")


def _check(nquads: Path) -> list[str]:
    """書き換えた後のファイルの問題。空なら合格。"""
    problems: list[str] = []
    organizations: set[str] = set()
    small: list[str] = []
    seen: set[int] = set()
    with nquads.open(encoding="utf-8", newline="\n") as f:
        for line in f:
            if not line.strip():
                continue
            if any(g in line.rsplit(" ", 2)[-2] for g in _LARGE_GRAPHS):
                organizations.add(line.split(" ", 1)[0].strip("<>"))
                continue
            small.append(line)
            key = hash(line)
            if key in seen:
                problems.append("同じ行が2つある")
            seen.add(key)
    ds = Dataset(default_union=True)
    ds.parse(data="".join(small), format="nquads")
    for result in validate.validate_dataset(ds, SHAPES_DIR):
        if not result.conforms:
            problems.append(f"SHACL違反 {result.violation_count}件: {result.graph_uri}")
    organization = URIRef(f"{get_settings().base_uri}/def/org#Organization")
    violations = validate.check_reference_integrity(
        ds, SHAPES_DIR, externally_typed={organization: lambda node: str(node) in organizations}
    )
    if violations:
        problems.append(f"参照整合の違反 {len(violations)}件")
    if exposed := payee_names.count_exposed(nquads):
        problems.append(f"外すべき名前が{exposed}行に残っている")
    return problems


def rerelease(source: Path, out: Path) -> None:
    """`source`(公開済みの版のディレクトリ)から `out` に `kg.nq` と報告を書く。"""
    manifest = build.read_manifest(source / build.MANIFEST_NAME)
    actual = build.file_sha256(source / "kg.nq")
    if actual != manifest.nquads_sha256:
        raise ValueError(f"{source / 'kg.nq'} がmanifestと一致しない(sha256={actual})")
    if source.resolve() == out.resolve():
        raise ValueError("元の版と同じ場所には書けない(作り直せない版を壊すため)")
    out.mkdir(parents=True, exist_ok=True)
    print(f"支払先の名前を外した件数: {payee_names.withhold(source / 'kg.nq', out / 'kg.nq')}")
    if problems := _check(out / "kg.nq"):
        raise ValueError("作り直した版が検査に通らない: " + "、".join(problems))
    (out / REPORT_NAME).write_text(
        json.dumps(
            {
                "release": out.name,
                "source_release": manifest.release,
                "sources": manifest.sources,
                "graphs": manifest.graphs,
                "quarantined_sources": manifest.quarantined_sources,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-release", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    rerelease(args.from_release, args.out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
