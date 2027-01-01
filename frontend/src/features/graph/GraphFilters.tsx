import { useEffect, useRef, useState } from "react";
import { predicateLabel, typeLabel } from "../../labels";
import type { GraphParams } from "../../router";
import { Icon } from "../map/MapParts";
import { displayLabel, type GraphModel } from "./graph-model";

/** 図の中から探す・型と関係で絞る。下の操作の列から開く。 */
export function GraphFilters({ model, params, onChange }: {
  model: GraphModel;
  params: GraphParams;
  onChange: (next: GraphParams) => void;
}) {
  const [find, setFind] = useState("");
  const pop = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    // 窓を閉じるために押した所に点があっても、図は動かさない。
    let onlyClosing = false;
    const closeOutside = (e: PointerEvent) => {
      const target = e.target as Element;
      onlyClosing = Boolean(pop.current?.open) && !pop.current!.contains(target);
      if (!onlyClosing) return;
      pop.current!.open = false;
      onlyClosing = target.closest(".jg-graph-node") !== null;
    };
    const swallow = (e: MouseEvent) => {
      if (onlyClosing) e.stopPropagation();
      onlyClosing = false;
    };
    // 図は押された知らせを途中で使い切ることがあるので、先に受け取る。
    document.addEventListener("pointerdown", closeOutside, true);
    document.addEventListener("click", swallow, true);
    return () => {
      document.removeEventListener("pointerdown", closeOutside, true);
      document.removeEventListener("click", swallow, true);
    };
  }, []);
  const types = [...new Set(model.nodes.map((n) => n.type))].sort();
  const predicates = [...new Set(model.edges.map((e) => e.predicate))].sort();
  const matches = find.trim() ? model.nodes.filter((n) => displayLabel(n).toLocaleLowerCase().includes(find.trim().toLocaleLowerCase())) : [];
  const active = Boolean(params.types?.length || params.predicates?.length);
  const toggle = (key: "types" | "predicates", value: string) => {
    const current = params[key] ?? [];
    onChange({ ...params, [key]: current.includes(value) ? current.filter((s) => s !== value) : [...current, value] });
  };
  return (
    <details className="jg-pop" ref={pop}>
      <summary className="jg-dock__btn" data-active={active}>
        <Icon d="M4 7h16M7 12h10M10 17h4" size={18} />
        <span className="jg-dock__text">{active ? "絞り込み中" : "探す・絞り込む"}</span>
      </summary>
      <div className="jg-pop__body jg-graph-filters">
        <div className="jg-graph-find">
          <label>
            図の中から探す
            <input type="search" value={find} onChange={(e) => setFind(e.target.value)} placeholder="名前・年度" />
          </label>
          {find.trim() ? (
            <div className="jg-graph-find__results">
              <p className="jg-xs jg-muted">{matches.length}件一致。選ぶと絞り込みを外して、図の中で示します。</p>
              {matches.map((n) => <button type="button" key={n.id} onClick={() => onChange({ ...params, selected: n.idPath, types: [], predicates: [] })}>{displayLabel(n)}<small>{typeLabel(n.type)}</small></button>)}
            </div>
          ) : null}
        </div>
        <fieldset><legend>型</legend>{types.map((t) => (
          <label key={t}><input type="checkbox" checked={params.types?.includes(t) ?? false} onChange={() => toggle("types", t)} />{typeLabel(t)}（{model.nodes.filter((n) => n.type === t).length}）</label>
        ))}</fieldset>
        <fieldset><legend>関係</legend>{predicates.map((p) => (
          <label key={p}><input type="checkbox" checked={params.predicates?.includes(p) ?? false} onChange={() => toggle("predicates", p)} />{predicateLabel(p)}（{model.edges.filter((e) => e.predicate === p).length}）</label>
        ))}</fieldset>
        <p className="jg-xs jg-muted">選んだ型・関係だけを残します。起点は残ります。対象は取得済みの範囲です。</p>
        {active ? <button className="jg-btn jg-btn--sm" type="button" onClick={() => onChange({ ...params, types: [], predicates: [] })}>絞り込みを外す</button> : null}
      </div>
    </details>
  );
}
