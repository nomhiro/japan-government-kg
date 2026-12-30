// トップの地図(裁定B136)。府省が陸、テーマに名前が一致した事業・法令が場所。
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type JSX, type ReactNode } from "react";
import { typeLabel, predicateLabel } from "../../labels";
import { displayName } from "../../lib/display-name";
import { axisColorVarForType } from "../../lib/ontology-view";
import { cameraAt, cameraToFit, isInOpenArea, viewBoxOf, zoomBucket, type Insets, type Size } from "../map/camera";
import { mapInsets, useStacked, WIDE_MIN } from "../map/insets";
import { estimateTextWidth, labelAnchor, placeLabels, shortenDistinct, type LabelRequest } from "../map/labels";
import { MapCard, ZoomControls, type MapCardDetail } from "../map/MapParts";
import { useMapCamera } from "../map/useMapCamera";
import { atlasBounds, coastPath, NAME_INSIDE_R, type AtlasLayout, type Land, type Place } from "./layout-atlas";
import "./atlas.css";

const PLACE_R = 6.5;
const PLACE_LABEL_SIZE = 12;
/** これより拡大したら、場所の名前が陸からはみ出してもよいことにする。 */
const NAMES_LEAVE_LAND_K = 1.6;
/** 府省の名前が読める、いちばん引いた倍率。広い画面では全体が入ることを先にする。 */
const READABLE_K = { wide: 0.42, narrow: 0.56 };

/** 右の端の点の名前が切れないように、カードの反対側も少し空ける。 */
function atlasInsets(size: Size, stacked: boolean): Insets {
  const insets = mapInsets(size, "full", true, stacked);
  return size.w < WIDE_MIN ? insets : { ...insets, right: insets.right + 56 };
}
const SQUARE_TYPES: ReadonlySet<string> = new Set(["Law"]);

function isKeyboardFocus(el: Element): boolean {
  try {
    return el.matches(":focus-visible");
  } catch {
    return false;
  }
}

/** 陸の名前の大きさ(画面のpx)。大きい陸ほど大きく書く。 */
function landNameSize(screenR: number): number {
  return screenR >= 92 ? 20 : screenR >= 60 ? 16 : screenR >= 34 ? 13.5 : 12;
}

export interface AtlasMapProps {
  readonly lands: readonly Land[];
  readonly layout: AtlasLayout;
  /** 島の広さの元になった集計の年度。 */
  readonly year: number | null;
  readonly detail: MapCardDetail | null;
  readonly selectedIdPath?: string;
  readonly onSelect: (idPath: string | undefined) => void;
  readonly chips: ReactNode;
  readonly card: ReactNode;
  readonly footnote: ReactNode;
}

export function AtlasMap({ lands, layout, year, detail, selectedIdPath, onSelect, chips, card, footnote }: AtlasMapProps): JSX.Element {
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const bounds = useMemo(() => atlasBounds(lands), [lands]);
  const stacked = useStacked();
  const home = useCallback((size: Size) => cameraToFit(bounds, size, atlasInsets(size, stacked), 1.6), [bounds, stacked]);
  // 狭い画面では全体を入れると島の名前が読めない。真ん中を読める大きさで見せる。
  const start = useCallback((size: Size) => {
    const all = home(size);
    const readable = size.w < WIDE_MIN ? READABLE_K.narrow : READABLE_K.wide;
    return all.k >= readable ? all : cameraAt({ x: bounds.x + bounds.w / 2, y: bounds.y + bounds.h / 2 }, readable, size, mapInsets(size, "full", true, stacked));
  }, [home, bounds, stacked]);
  const map = useMapCamera({ home: start, wheel: stacked ? "modifier" : "zoom", minK: 0.2, maxK: 8 });
  const { size, camera, flyTo, zoomBy, wasDrag } = map;
  const insets = mapInsets(size, "full", true, stacked);
  const viewBox = viewBoxOf(camera, size);
  const bucket = zoomBucket(camera.k);

  const placeById = useMemo(() => new Map(layout.places.map((p) => [p.hit.id, p])), [layout.places]);
  const landById = useMemo(() => new Map(lands.map((l) => [l.id, l])), [lands]);
  const selectedLand = lands.find((l) => l.idPath === selectedIdPath);
  const selectedPlace = layout.places.find((p) => p.hit.id_path === selectedIdPath);
  const coasts = useMemo(() => new Map(lands.map((l) => [l.id, coastPath(l.id, l.r)])), [lands]);
  const focusId = hoveredId ?? selectedPlace?.hit.id ?? null;

  // 選んだ物へ寄る。陸は全体が見える大きさに、場所は名前が読める大きさにする。
  const fly = useRef<() => void>(() => {});
  fly.current = () => {
    if (selectedLand) {
      const pad = Math.max(40, selectedLand.r * 0.35);
      const d = (selectedLand.r + pad) * 2;
      flyTo(cameraToFit({ x: selectedLand.x - d / 2, y: selectedLand.y - d / 2, w: d, h: d }, size, insets, 2.6));
    } else if (selectedPlace && !isInOpenArea(selectedPlace, camera, size, insets)) {
      flyTo(cameraAt(selectedPlace, Math.max(camera.k, 1.4), size, insets));
    }
  };
  // 器を測る前に寄る先を決めると、ずれた所へ寄ったまま直らない。
  useEffect(() => { if (map.measured) fly.current(); }, [map.measured, selectedLand?.id, selectedPlace?.hit.id]);

  // キーボードで移った先が画面の外やカードの下なら、見える所へ動かす。
  const reveal = useRef<(el: Element, p: { x: number; y: number }) => void>(() => {});
  reveal.current = (el, p) => {
    if (isKeyboardFocus(el) && !isInOpenArea(p, camera, size, insets)) flyTo(cameraAt(p, camera.k, size, insets));
  };

  // --- 名前 -----------------------------------------------------------------
  const labels = useMemo(() => {
    const landRequests: LabelRequest[] = lands.map((l) => {
      const r = l.r * bucket;
      const fontSize = landNameSize(r);
      const inside = l.r >= NAME_INSIDE_R && estimateTextWidth(l.name, fontSize) < r * 1.75;
      return {
        id: l.id, text: l.name, x: l.x, y: l.y, fontSize,
        // 中に書く名前は、中心を原点にして「下」に置いたのと同じ箱になる。
        r: inside ? -fontSize * 0.9 : r + 1,
        priority: 10_000 + l.projectCount,
        sides: inside ? ["below"] : ["below", "above", "right", "left"],
        overDots: true,
      };
    });
    const overview = bucket < NAMES_LEAVE_LAND_K;
    const names = shortenDistinct(layout.places.map((p) => displayName(p.hit)), overview ? 12 : 24);
    const shores = lands.map((l) => ({ x: l.x, y: l.y, r: l.r * bucket }));
    const placeRequests: LabelRequest[] = layout.places.map((p, i) => {
      const land = p.landId && overview ? landById.get(p.landId) : undefined;
      return {
        id: p.hit.id, text: names[i]!, x: p.x, y: p.y, r: PLACE_R + 1,
        fontSize: PLACE_LABEL_SIZE, priority: p.landIds.length,
        sides: ["right", "left", "below", "above"],
        // 全体を見ている間は、名前を陸の中に収める(隣の府省にかぶせない)。
        within: land ? { x: land.x, y: land.y, r: land.r * bucket * 0.98 } : undefined,
        // 海の物の名前を島に載せると、その府省の物に見える。
        avoid: overview && !p.landId ? shores : undefined,
      };
    });
    const requests = [...landRequests, ...placeRequests];
    return { byId: new Map(requests.map((r) => [r.id, r])), placed: placeLabels(requests, placeRequests, bucket) };
  }, [lands, landById, layout.places, bucket]);
  const hiddenNames = layout.places.filter((p) => !labels.placed.has(p.hit.id)).length;
  const hiddenLandNames = lands.filter((l) => !labels.placed.has(l.id)).length;

  const linked = useMemo(() => {
    const ids = new Set<string>();
    if (focusId) for (const e of layout.edges) if (e.placeId === focusId || e.otherId === focusId) { ids.add(e.placeId); ids.add(e.otherId); }
    return ids;
  }, [focusId, layout.edges]);

  const scene = useMemo(() => {
    const name = (id: string) => {
      const request = labels.byId.get(id);
      const at = labels.placed.get(id);
      if (!request) return null;
      const side = at?.side ?? (id === hoveredId || id === selectedPlace?.hit.id ? "right" : null);
      if (!side) return null;
      const a = labelAnchor(side, request.r, request.fontSize);
      return (
        <g className="jg-graph-fixed" style={{ transform: "scale(var(--inv))" }}>
          <text x={a.x} y={a.y} textAnchor={a.textAnchor} style={{ fontSize: request.fontSize }}>{request.text}</text>
        </g>
      );
    };
    /** 線の端。陸なら中心ではなく岸で止める(府省名に線を重ねない)。 */
    const shore = (p: { x: number; y: number }, otherId: string): { x: number; y: number } | undefined => {
      const land = landById.get(otherId);
      if (!land) return placeById.get(otherId);
      const d = Math.hypot(p.x - land.x, p.y - land.y) || 1;
      return { x: land.x + ((p.x - land.x) / d) * land.r, y: land.y + ((p.y - land.y) / d) * land.r };
    };
    const links = (active: boolean) => (
      <g className={`jg-atlas-links${active ? " is-active" : ""}`} aria-hidden="true">
        {layout.edges.map((e) => {
          const p = placeById.get(e.placeId);
          const o = p && shore(p, e.otherId);
          // 陸の中にある物とその陸の線は、中にあること自体が示している。
          if (!p || !o || p.landId === e.otherId) return null;
          const focused = focusId !== null && (e.placeId === focusId || e.otherId === focusId);
          if (focused !== active) return null;
          // 陸の中どうしの線は、注目しているときだけ引く(線で地図を埋めない)。
          if (!active && p.landId !== null) return null;
          return <line key={e.key} x1={p.x} y1={p.y} x2={o.x} y2={o.y} />;
        })}
      </g>
    );
    return (
      <>
        {/* 岸のまわりの浅瀬。海図のように、深いほど濃くする。 */}
        <g aria-hidden="true">
          {[0, 1].map((i) => lands.map((l) => (
            <path key={`${l.id}-${i}`} className={`jg-atlas-shoal jg-atlas-shoal--${i}`} transform={`translate(${l.x},${l.y})`} d={coasts.get(l.id)} />
          )))}
        </g>
        {/* ふだんの線は島の下を通す。注目した線だけを上に引き直す。 */}
        {links(false)}
        <g>
          {lands.map((l) => (
            <g
              key={l.id}
              transform={`translate(${l.x},${l.y})`}
              className={`jg-atlas-land${l.idPath === selectedIdPath ? " is-selected" : ""}${linked.has(l.id) ? " is-linked" : ""}`}
              role="button"
              tabIndex={0}
              aria-pressed={l.idPath === selectedIdPath}
              aria-label={`${l.name}。記録された事業 ${l.projectCount.toLocaleString("ja-JP")}件`}
              onClick={() => { if (!wasDrag()) onSelect(l.idPath === selectedIdPath ? undefined : l.idPath); }}
              onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(l.idPath === selectedIdPath ? undefined : l.idPath); } }}
              onFocus={(e) => reveal.current(e.currentTarget, l)}
            >
              <path d={coasts.get(l.id)} className="jg-atlas-land__shape" />
            </g>
          ))}
        </g>
        {links(true)}
        <g aria-hidden="true" className="jg-atlas-landnames">
          {lands.map((l) => <g key={l.id} transform={`translate(${l.x},${l.y})`}>{name(l.id)}</g>)}
        </g>
        <g>
          {layout.places.map((p) => {
            const id = p.hit.id;
            const selected = p.hit.id_path === selectedIdPath;
            return (
              <g
                key={id}
                transform={`translate(${p.x},${p.y})`}
                className={`jg-atlas-place${selected ? " is-selected" : ""}${id === hoveredId ? " is-hovered" : ""}${focusId && !linked.has(id) && id !== focusId ? " is-quiet" : ""}`}
                role="button"
                tabIndex={0}
                aria-pressed={selected}
                aria-label={`${typeLabel(p.hit.type)}: ${displayName(p.hit)}`}
                style={{ "--c": axisColorVarForType(p.hit.type) } as CSSProperties}
                onClick={() => { if (!wasDrag()) onSelect(selected ? undefined : p.hit.id_path); }}
                onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(selected ? undefined : p.hit.id_path); } }}
                onMouseEnter={() => setHoveredId(id)}
                onMouseLeave={() => setHoveredId(null)}
                onFocus={(e) => { setHoveredId(id); reveal.current(e.currentTarget, p); }}
                onBlur={() => setHoveredId(null)}
              >
                <title>{displayName(p.hit)}</title>
                <g className="jg-graph-fixed" style={{ transform: "scale(calc(var(--inv) * var(--dot)))" }}>
                  <circle className="jg-atlas-place__hit" r={15} />
                  <circle className="jg-atlas-place__halo" r={PLACE_R + 6} />
                  {SQUARE_TYPES.has(p.hit.type)
                    ? <rect className="jg-atlas-place__dot" x={-5.6} y={-5.6} width={11.2} height={11.2} rx={3} />
                    : <circle className="jg-atlas-place__dot" r={PLACE_R} />}
                </g>
                {name(id)}
              </g>
            );
          })}
        </g>
      </>
    );
  }, [lands, landById, coasts, layout, placeById, labels, selectedIdPath, selectedPlace, hoveredId, focusId, linked, onSelect, wasDrag]);

  // 狭い画面では図の上に置く場所が無いので、カードの終わりに出す(消さない)。
  const narrow = size.w < WIDE_MIN;
  const key = (
    <>
      <ul aria-label="地図の見方">
        <li><span className="jg-atlas-key__land" aria-hidden="true" />島は府省。広さは{year !== null ? `${year}年度に` : ""}記録された事業の件数</li>
        <li><span className="jg-atlas-key__project" aria-hidden="true" />{typeLabel("BudgetProject")}</li>
        <li><span className="jg-atlas-key__law" aria-hidden="true" />{typeLabel("Law")}</li>
      </ul>
      <p>
        {footnote}
        {hiddenLandNames > 0 ? ` 名前を出していない府省が${hiddenLandNames}件あります。拡大すると出ます。` : ""}
        {hiddenNames > 0 ? ` 名前を出していない点が${hiddenNames}件あります。拡大すると出ます。` : ""}
      </p>
    </>
  );

  return (
    <div className="jg-graph-view jg-graph-view--full jg-atlas-view" data-card="true"
      onKeyDown={(e) => { if (e.key === "Escape" && selectedIdPath) onSelect(undefined); }}>
      <div className="jg-graph-view__top">{chips}</div>
      <MapCard detail={detail}>
        {card}
        {narrow ? <div className="jg-atlas-key">{key}</div> : null}
      </MapCard>
      <ZoomControls onZoomIn={() => zoomBy(1.5)} onZoomOut={() => zoomBy(1 / 1.5)} onFit={() => flyTo(home(size))} />
      {narrow ? null : <div className="jg-atlas-key jg-atlas-key--float jg-glass">{key}</div>}
      {/* 図は最後に置く。先に置くと、島と点を全部通らないとカードに着かない。 */}
      <svg
        ref={map.ref}
        viewBox={`${viewBox.x} ${viewBox.y} ${viewBox.w} ${viewBox.h}`}
        className={`jg-graph-svg jg-atlas${map.dragging ? " is-dragging" : ""}`}
        style={{ "--inv": 1 / camera.k, "--dot": Math.min(1, Math.max(0.55, camera.k)) } as CSSProperties}
        role="group"
        tabIndex={0}
        aria-label="府省と、テーマに名前が一致した事業・法令の地図。矢印キーで移動、＋と−で拡大縮小"
        {...map.handlers}
        onClick={(e) => { if (!wasDrag() && e.target === e.currentTarget) onSelect(undefined); }}
      >
        {scene}
      </svg>
    </div>
  );
}

/** 選んだ場所の、地図の中でのつながり(カードに出す)。 */
export function linksOf(place: Place, layout: AtlasLayout, lands: readonly Land[]): readonly {
  readonly key: string; readonly predicate: string; readonly name: string; readonly idPath: string; readonly graph: string;
}[] {
  const landById = new Map(lands.map((l) => [l.id, l]));
  const placeById = new Map(layout.places.map((p) => [p.hit.id, p]));
  return layout.edges
    .filter((e) => e.placeId === place.hit.id || e.otherId === place.hit.id)
    .map((e) => {
      const other = e.placeId === place.hit.id ? e.otherId : e.placeId;
      const land = landById.get(other);
      const p = placeById.get(other);
      return {
        key: e.key,
        predicate: predicateLabel(e.edge.predicate),
        name: land?.name ?? (p ? displayName(p.hit) : ""),
        idPath: land?.idPath ?? p?.hit.id_path ?? "",
        graph: e.edge.graph,
      };
    })
    .filter((l) => l.idPath !== "");
}
