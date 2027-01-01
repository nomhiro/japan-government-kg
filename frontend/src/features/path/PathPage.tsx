// 経路画面(#/path?from=&to=)。旧画面(views/path.ts)の置き換え。
//
// **旧画面の欠陥**: 事業ページのボタンからしか到達できず、結果が素のテキスト
// だった。URL共有で開いたときも`id_path`をそのまま「選択中: …」に出していて
// 読めなかった。ここでは`EntityPicker`(型バッジ+名前のカード)を使い、
// URLの`from`/`to`は`/entity`から表示名を引いて出す。
import { useEffect, useRef, useState, type JSX } from "react";
import type { PathResponse } from "../../api/client";
import { apiUnavailableReason, entityDetail, findPath } from "../../api/client";
import { PATH_FANOUT_LIMIT, PATH_MAX_DEPTH, PATH_VISIT_BUDGET } from "../../api/limits";
import { orNullOn404, useApiQuery, type QueryState } from "../../api/useApiQuery";
import { Band, ErrorBox, Loading, Section, SourceNote, TypeBadge } from "../../components/ui";
import { describePathResult } from "../../format";
import { predicateLabel } from "../../labels";
import { navigate } from "../../router";
import { EntityPicker, type EntityPickerValue } from "../search/EntityPicker";
import { rememberPathEnds, type PathEnd } from "./path-ends";
import "./path.css";
import { displayNameWithYear } from "../../lib/display-name";

const ENDS: readonly { readonly end: PathEnd; readonly label: string }[] = [
  { end: "from", label: "始点" },
  { end: "to", label: "終点" },
];

/** `id_path`を`/entity`から解決して`EntityPickerValue`に写す(URL共有で開いたときの表示名解決)。 */
function useResolvedEntity(idPath: string | undefined): QueryState<EntityPickerValue | null> {
  return useApiQuery(idPath ?? null, async (): Promise<EntityPickerValue | null> => {
    if (!idPath) return null;
    const detail = await orNullOn404(entityDetail(idPath));
    if (!detail) return null;
    return { idPath: detail.id_path, type: detail.type, label: detail.label };
  });
}

export function PathPage({ from, to }: { from?: string; to?: string }): JSX.Element {
  const fromResolved = useResolvedEntity(from);
  const toResolved = useResolvedEntity(to);

  // **選んだ両端の正本はURL。** 画面の中に別の値を持つと、「変更」で消した
  // ことを表せず、URLの古い値が残り続ける(裁定B143)。ここで覚えるのは、
  // 一覧で選んだ物の名前だけ(もう一度引くのを待たずに出す)。
  const [picked, setPicked] = useState<Readonly<Record<string, EntityPickerValue>>>({});
  const [attempt, setAttempt] = useState(0);
  const area = useRef<HTMLDivElement>(null);
  const acted = useRef(false);

  // `.data` が `undefined` なのは「まだ引いていない」、`null` は「見つからない」。
  const valueOf = (idPath: string | undefined, resolved: QueryState<EntityPickerValue | null>) =>
    idPath ? (picked[idPath] ?? resolved.data ?? null) : null;
  const start = valueOf(from, fromResolved);
  const goal = valueOf(to, toResolved);

  useEffect(() => {
    rememberPathEnds({ from, to });
    // 押したボタンは消えるので、次に使う所へキーボードの居場所を移す。
    if (!acted.current) return;
    acted.current = false;
    (area.current?.querySelector<HTMLElement>("input") ?? area.current?.querySelector<HTMLElement>(".jg-path-result"))?.focus();
  }, [from, to]);

  function choose(end: PathEnd, value: EntityPickerValue | null): void {
    if (value) setPicked((prev) => ({ ...prev, [value.idPath]: value }));
    acted.current = true;
    navigate({ name: "path", from, to, [end]: value?.idPath });
  }

  // 両方そろったら、押さなくても探す。
  const pathState = useApiQuery(from && to ? `${from}::${to}::${attempt}` : null, () =>
    findPath(from!, to!, {
      max_depth: PATH_MAX_DEPTH.default,
      visit_budget: PATH_VISIT_BUDGET.default,
      fanout_limit: PATH_FANOUT_LIMIT.default,
    }),
  );

  const unavailable = apiUnavailableReason();
  if (unavailable) {
    return (
      <Band reading>
        <Section page title="経路">
          <ErrorBox>経路探索は準備中です。{unavailable}</ErrorBox>
        </Section>
      </Band>
    );
  }

  return (
    <Band reading>
      <Section
        page
        title="経路を探す"
        note={
          <span>
            2つの記録のあいだを、つながりを伝って結びます。たとえば、ある法令とある法人です。
            {PATH_MAX_DEPTH.default}つ先まで、最大{PATH_VISIT_BUDGET.default}件を調べます。1件から先へ辿るつながりは
            {PATH_FANOUT_LIMIT.default}件までです。
          </span>
        }
      >
        <div ref={area}>
          <div className="jg-path-form">
            {ENDS.map(({ end, label }) => {
              const idPath = end === "from" ? from : to;
              const resolved = end === "from" ? fromResolved : toResolved;
              const selected = end === "from" ? start : goal;
              if (idPath && !selected && resolved.status === "loading") return <Loading key={end} label={`${label}を読み込み中`} />;
              return (
                <EntityPicker
                  key={end}
                  label={label}
                  placeholder="法令・府省・法人・予算事業などを検索"
                  selected={selected}
                  onChange={(value) => choose(end, value)}
                  notFoundHint={
                    idPath && !selected && resolved.status === "ready"
                      ? `URLで指定された${label}が見つかりませんでした。検索してください。`
                      : undefined
                  }
                />
              );
            })}
          </div>

          <div className="jg-path-result" tabIndex={-1}>
            {!from || !to ? (
              <p className="jg-sm jg-muted">始点と終点がそろうと、自動で探します。</p>
            ) : pathState.status === "error" ? (
              <>
                <ErrorBox>探索に失敗しました: {pathState.error.message}</ErrorBox>
                <button type="button" className="jg-btn" onClick={() => setAttempt((n) => n + 1)}>もう一度探す</button>
              </>
            ) : pathState.status !== "ready" || pathState.data === undefined ? (
              <Loading label="探索中" />
            ) : pathState.data === null ? (
              <ErrorBox>始点または終点のエンティティが見つかりませんでした。</ErrorBox>
            ) : (
              <PathResultView res={pathState.data} />
            )}
          </div>
        </div>
      </Section>
    </Band>
  );
}

function PathResultView({ res }: { res: PathResponse }): JSX.Element {
  const description = describePathResult(res);

  if (description.kind === "found") {
    return (
      <div className="jg-stack jg-stack--3">
        <p className="jg-sm jg-muted">
          {res.nodes.length}件の記録を通る経路が見つかりました（{res.visited}件を調べ、{res.searched_depth}つ先まで進みました）
          {res.undirected ? "。つながりの向きを問わずに辿っています。" : ""}
        </p>
        <div className="jg-path-chain" aria-label="見つかった経路">
          {res.nodes.map((node, i) => {
            const edge = res.edges[i];
            return (
              <div className="jg-path-chain__item" key={node.id}>
                <div className="jg-path-node">
                  <TypeBadge type={node.type} size="sm" />
                  <a href={`#/entity/${node.id_path}`}>{displayNameWithYear(node)}</a>
                </div>
                {edge ? (
                  <div className="jg-path-hop">
                    <span className="jg-path-hop__arrow" aria-hidden="true">
                      {edge.source === node.id ? "→" : "←"}
                    </span>
                    <span className="jg-path-hop__predicate">{predicateLabel(edge.predicate)}</span>
                    <SourceNote graphs={res.graphs} onlyGraphs={[edge.graph]} />
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  if (description.kind === "not-found-exhaustive") {
    return (
      <ErrorBox>
        {res.max_depth}つ先までの範囲に、経路は存在しません。この範囲はすべて調べました。
      </ErrorBox>
    );
  }

  return (
    <div className="jg-stack jg-stack--2">
      <p>調べた範囲では見つかりませんでした。「存在しない」とは言えません。</p>
      {description.reasons.length > 0 ? (
        <ul className="jg-sm jg-muted jg-path-reasons">
          {description.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
