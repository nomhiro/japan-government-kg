// グラフの操作(裁定B106・B136)。図の上に浮かべる。
// **押せるものだけを置く**(押しても何も起きない飾りのUIを作らない)——
// すべて`onXxx`で親(`GraphView`)に伝え、実際の状態はそちら側が持つ。
import type { JSX, ReactNode } from "react";
import { typeLabel } from "../../labels";
import { AXIS_ORDER, axisColorVarForType } from "../../lib/ontology-view";
import type { GraphLayout } from "../../router";
import { Icon } from "../map/MapParts";

/** 色の凡例と強調の切り替えを兼ねる。図にある軸だけを並べる。 */
export function AxisChips({
  axes,
  presentAxes,
  onAxesChange,
}: {
  readonly axes: readonly string[];
  readonly presentAxes: readonly string[];
  readonly onAxesChange: (axes: readonly string[]) => void;
}): JSX.Element | null {
  const shown = AXIS_ORDER.filter((axis) => presentAxes.includes(axis) || axes.includes(axis));
  if (shown.length === 0) return null;
  return (
    <div className="jg-mapchips" role="group" aria-label="軸で強調">
      {shown.map((axis) => {
        const active = axes.includes(axis);
        return (
          <button
            key={axis}
            type="button"
            className="jg-mapchip"
            aria-pressed={active}
            onClick={() => onAxesChange(active ? axes.filter((a) => a !== axis) : [...axes, axis])}
          >
            <span className="jg-mapchip__dot" aria-hidden="true" style={{ background: axisColorVarForType(axis) }} />
            {typeLabel(axis)}
          </button>
        );
      })}
      {axes.length > 0 ? (
        <button type="button" className="jg-mapchip" onClick={() => onAxesChange([])}>
          強調をやめる
        </button>
      ) : null}
    </div>
  );
}

/** `more` は、狭い画面では省く。 */
const LAYOUTS: readonly { readonly key: GraphLayout; readonly label: string; readonly more?: string }[] = [
  { key: "organic", label: "点と線" },
  { key: "graph", label: "構造" },
  { key: "lanes", label: "流れ", more: "(レーン)" },
];

export interface GraphDockProps {
  readonly depth: number;
  readonly depthMin: number;
  readonly depthMax: number;
  readonly onDepthChange: (depth: number) => void;
  /** 深さの切り替えを出すか(既定true)。合算グラフでは深さに意味が無い。 */
  readonly showDepth?: boolean;
  readonly layout: GraphLayout;
  readonly onLayoutChange: (layout: GraphLayout) => void;
  readonly showTable: boolean;
  readonly onToggleTable: () => void;
  /** 絞り込みの開閉部。 */
  readonly filters?: ReactNode;
  /** 件数と、図に出ていない物があるときの断り。 */
  readonly notes?: ReactNode;
}

export function GraphDock(props: GraphDockProps): JSX.Element {
  const { depth, depthMin, depthMax, showDepth = true, layout } = props;
  const depths = Array.from({ length: depthMax - depthMin + 1 }, (_, i) => depthMin + i);
  return (
    <div className="jg-dock">
      <div className="jg-dock__row">
        <div className="jg-seg" role="group" aria-label="並べ方">
          {LAYOUTS.map((l) => (
            <button key={l.key} type="button" aria-pressed={layout === l.key} onClick={() => props.onLayoutChange(l.key)}>
              {l.label}{l.more ? <span className="jg-dock__more">{l.more}</span> : null}
            </button>
          ))}
        </div>
        {showDepth ? (
          <div className="jg-seg" role="group" aria-label="深さ">
            {depths.map((d) => (
              <button key={d} type="button" aria-pressed={d === depth} onClick={() => props.onDepthChange(d)}>
                深さ{d}
              </button>
            ))}
          </div>
        ) : null}
        {props.filters}
        <button type="button" className="jg-dock__btn" aria-pressed={props.showTable} onClick={props.onToggleTable}>
          <Icon d="M4 6h16M4 12h16M4 18h16" size={18} />
          <span className="jg-dock__text">すべての関係を表で</span>
        </button>
      </div>
      {props.notes}
    </div>
  );
}
