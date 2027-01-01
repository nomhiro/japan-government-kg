// つながりの図(裁定B106・B136)。公開部品——`GraphViewProps`だけが外との境界で、
// レイアウトの計算(`layout-*.ts`)・モデルの合成(`graph-model.ts`)・視点の操作
// (`../map/`)は内部に隠す。
//
// **SVGで描く。** ノード数はAPIの上限で最大500と小さく、SVGなら実テキストなので
// 選択・検索・読み上げができ、hover/click が通常のDOMイベントになる——canvasの
// pickingバッファに乗らずクリックが発火しない欠陥の型が構造的に消える(裁定B93)。
//
// **図が画面の主役で、操作と詳細は図の上に浮かべる(裁定B136)。** 以前は操作・
// 絞り込み・説明を図の上に積んでいて、1440×900でも図が画面の下半分にしか
// 見えなかった。
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { entityDetail, neighborhood, type EntityDetailResponse } from "../../api/client";
import { ENTITY_RELATIONSHIPS_LIMIT, NEIGHBORHOOD_DEPTH } from "../../api/limits";
import { useApiQuery } from "../../api/useApiQuery";
import { Empty, ErrorBox, Loading, SourceNote } from "../../components/ui";
import { neighborhoodStatusText, type NeighborhoodStatus } from "../../format";
import { predicateLabel, typeLabel } from "../../labels";
import { ASIDE_LANE, axisColorVar } from "../../lib/ontology-view";
import { navigate, type GraphLayout } from "../../router";
import { GraphTable } from "./GraphTable";
import { AxisChips, GraphDock } from "./GraphToolbar";
import { GraphFilters } from "./GraphFilters";
import { cameraAt, cameraToFit, cameraToFitWidth, isInOpenArea, viewBoxOf, zoomBucket, type Size } from "../map/camera";
import { mapInsets, useStacked, WIDE_MIN, zoomButtonsBox } from "../map/insets";
import { labelAnchor, placeLabels, shortenDistinct, type LabelRequest, type LabelSide } from "../map/labels";
import { CloseButton, Icon, MapCard, ZoomControls } from "../map/MapParts";
import { useMapCamera } from "../map/useMapCamera";
import { filterGraph } from "./graph-filter";
import {
  buildGraphModel,
  displayLabel,
  mergeRawGraphs,
  rawGraphFromNeighborhood,
  relationshipGroupToRawGraph,
  truncateForWidth,
  type GraphModel,
  type RawGraph,
} from "./graph-model";
import "./graph.css";
import { Inspector } from "./Inspector";
import { CARD_H, CARD_W, GAP_Y, HEADER_H, MARGIN_TOP } from "./layout-lanes";
import { layoutGraph } from "./layout-graph";
import { layoutOrganic } from "./layout-organic";
import { layoutLanes } from "./layout-lanes";
import type { GraphLayoutResult, GraphViewProps, PlacedNode } from "./types";

const LABEL_MAX_CHARS = 12;
/** 点の名前の最大文字数。全文は選んだときのカードと title が持つ。 */
const DOT_LABEL_MAX_CHARS = 16;
/** 狭い画面では、長い名前は端からはみ出すか、隣を隠す。 */
const DOT_LABEL_MAX_CHARS_NARROW = 9;
const DOT_LABEL_SIZE = 12;
const HUB_LABEL_SIZE = 14;
/** この本数以上つながる点を「拠点」として、名前を大きく先に置く。 */
const HUB_MIN_DEGREE = 4;
/** 点の配置を最初に見せるときの倍率の上限。 */
const DOT_FIT_MAX_K = 1.5;
const EMPTY_LAYOUT: GraphLayoutResult = { nodes: [], edges: [], lanes: [], width: 0, height: 0 };
const EMPTY_IDS: ReadonlySet<string> = new Set<string>();
const VIEWBOX_PAD = 24;
/** 角の丸い四角で描く型。事業と同じ「何を」の軸なので、色では見分けられない。 */
const SQUARE_TYPES: ReadonlySet<string> = new Set(["Law", "LawRevision"]);

/** 拡大したとき、点は図ほどには大きくしない(名前を置く場所を空ける)。 */
function dotScale(k: number): number {
  return k > 1 ? k ** -0.6 : 1;
}

/** 利用者がその場で開いた物(「図に足す」と「+N件」)。 */
interface Opened {
  readonly lanes: ReadonlySet<string>;
  readonly types: Readonly<Record<string, ReadonlySet<string>>>;
}
const NOTHING_OPENED: Opened = { lanes: new Set(), types: {} };

/** 次の図が届くまで見せておく図。 */
interface Figure {
  readonly source: object;
  readonly model: GraphModel;
  readonly visibleModel: GraphModel;
  readonly layout: GraphLayout;
  readonly layoutResult: GraphLayoutResult;
  readonly graphs: EntityDetailResponse["graphs"];
  readonly filterKey: string;
  /** 取得元が言った打ち切り。図を残す間も、告知を落とさない(裁定B82)。 */
  readonly nodesTruncated: boolean;
  readonly edgesTruncated: boolean;
}

function isSamePlace(at: { readonly x: number; readonly y: number } | null, e: { readonly clientX: number; readonly clientY: number }): boolean {
  return at !== null && at.x === e.clientX && at.y === e.clientY;
}

function isKeyboardFocus(el: Element): boolean {
  try {
    return el.matches(":focus-visible");
  } catch {
    return false;
  }
}

export function GraphView(props: GraphViewProps): JSX.Element {
  const { center, waiting, params, onParamsChange, onRecenter, onUseAsPathEnd, supplied, showDepth = true, frame = "inline", panel, back } = props;

  // --- 展開・折り畳みの状態(このコンポーネントだけが持つ。URLには載せない) ---
  // 中心ごとに持つ。点を1つ見て戻るたびに、足した物を足し直させない。
  const [opened, setOpened] = useState<Readonly<Record<string, Opened>>>({});
  const openedKey = supplied ? "" : center?.id_path ?? "";
  const { lanes: expandedLanes, types: expandedTypes } = opened[openedKey] ?? NOTHING_OPENED;
  const open = useCallback((change: (prev: Opened) => Opened) => {
    setOpened((prev) => ({ ...prev, [openedKey]: change(prev[openedKey] ?? NOTHING_OPENED) }));
  }, [openedKey]);
  const [detailsCache, setDetailsCache] = useState<Readonly<Record<string, EntityDetailResponse>>>({});
  const [showTable, setShowTable] = useState(false);
  const [pointedId, setHoveredId] = useState<string | null>(null);
  const [hoveredEdgeKey, setHoveredEdgeKey] = useState<string | null>(null);
  const [selectedEdgeKey, setSelectedEdgeKey] = useState<string | null>(null);

  // 視点の操作は下で作るが、対象が変わったときの初期化はここでまとめて行う。
  const resetCameraRef = useRef<() => void>(() => {});
  const resetCamera = useCallback(() => resetCameraRef.current(), []);

  useEffect(() => { setOpened(({ "": _, ...rest }) => rest); }, [supplied?.raw]);
  useEffect(() => {
    setShowTable(false);
    setHoveredId(null);
    setHoveredEdgeKey(null);
    setSelectedEdgeKey(null);
  }, [center?.id_path, supplied?.raw]);

  // --- データ取得 -----------------------------------------------------------
  // **外からグラフを与えられたら取りに行かない**(裁定B109)。
  // `key` が null のとき `useApiQuery` は `{status:"ready", data: undefined}`
  // を返す——読み込み中・エラー・「近傍が見つからない」のどの分岐にも
  // 入らないので、下の描画はそのまま供給されたモデルを使う。
  const nbhdKey = supplied || !center ? null : `${center.id_path}|${params.depth}`;
  const nbhdQuery = useApiQuery(nbhdKey, () => neighborhood(center!.id_path, { depth: params.depth }));
  const hasSubject = Boolean(supplied || center);

  // **次の図が届くまで、いまの図を消さない**(裁定B142)。点を押すたびに図が
  // 消えて「取得中」だけになると、どこから来たか分からなくなる。残すのは、
  // 次の中心がいまの図に出ているときだけ——無関係な対象へ移るときに残すと、
  // 別の対象の図を見せることになる。
  const figureRef = useRef<Figure | null>(null);
  const held = nbhdQuery.status === "loading" && !supplied && figureRef.current?.model.nodes.some((n) => n.idPath === center?.id_path)
    ? figureRef.current
    : null;

  const selectedIdPath = params.selected ?? null;
  useEffect(() => { setSelectedEdgeKey(null); }, [selectedIdPath]);
  const detailQuery = useApiQuery(selectedIdPath, () => {
    const idPath = selectedIdPath;
    if (idPath === null) throw new Error("unreachable: key===nullのときfetcherは呼ばれない");
    return entityDetail(idPath, ENTITY_RELATIONSHIPS_LIMIT.max);
  });

  useEffect(() => {
    if (detailQuery.status === "ready" && detailQuery.data) {
      const d = detailQuery.data;
      setDetailsCache((prev) => (prev[d.id] === d ? prev : { ...prev, [d.id]: d }));
    }
  }, [detailQuery.status, detailQuery.data]);

  // --- モデルの合成(近傍応答 + 展開で足した分) -------------------------------
  const hasMoreOverrides = useMemo(() => {
    const m = new Map<string, boolean>();
    for (const d of Object.values(detailsCache)) m.set(d.id, d.relationships_truncated);
    return m;
  }, [detailsCache]);

  const additions: RawGraph[] = useMemo(() => {
    const out: RawGraph[] = [];
    for (const [id, types] of Object.entries(expandedTypes)) {
      const d = detailsCache[id];
      if (!d) continue;
      for (const t of types) {
        const group = d.relationships[t];
        if (group) out.push(relationshipGroupToRawGraph(id, group));
      }
    }
    return out;
  }, [expandedTypes, detailsCache]);

  const model: GraphModel | null = useMemo(() => {
    if (supplied) {
      return buildGraphModel({
        raw: mergeRawGraphs([supplied.raw, ...additions]),
        centerId: supplied.centerId,
        fanoutTruncatedIds: supplied.fanoutTruncatedIds,
        hasMoreOverrides,
      });
    }
    const nbhd = nbhdQuery.data;
    if (!nbhd) return held?.model ?? null;
    const merged = mergeRawGraphs([rawGraphFromNeighborhood(nbhd), ...additions]);
    return buildGraphModel({
      raw: merged,
      centerId: nbhd.center.id,
      fanoutTruncatedIds: new Set(nbhd.fanout_truncated_nodes),
      hasMoreOverrides,
    });
  }, [supplied, nbhdQuery.data, additions, hasMoreOverrides, held]);

  // URLから読むたびに新しい配列になるので、中身で比べる。
  const filterKey = held?.filterKey ?? `${(params.types ?? []).join(",")}|${(params.predicates ?? []).join(",")}`;
  const visibleModel = useMemo(() => held?.visibleModel ?? (model ? filterGraph(model, params) : null), [model, filterKey, held]);
  const graphs: EntityDetailResponse["graphs"] = useMemo(() => Object.assign({}, held?.graphs, nbhdQuery.data?.graphs, supplied?.graphs,
    ...Object.values(detailsCache).map((d) => d.graphs)), [held, nbhdQuery.data, supplied?.graphs, detailsCache]);
  const selectedEdge = visibleModel?.edges.find((e) => e.key === selectedEdgeKey);
  const modelNodeById = useMemo(() => new Map(model?.nodes.map((n) => [n.id, n])), [model]);

  const adjacency = useMemo(() => {
    const m = new Map<string, Set<string>>();
    if (!model) return m;
    for (const e of model.edges) {
      if (!m.has(e.source)) m.set(e.source, new Set());
      if (!m.has(e.target)) m.set(e.target, new Set());
      m.get(e.source)?.add(e.target);
      m.get(e.target)?.add(e.source);
    }
    return m;
  }, [model]);

  // --- レイアウト -------------------------------------------------------------
  // 強調するノード。与えられていなければ空(中心だけが強調される)。
  const emphasizedIds: ReadonlySet<string> = supplied?.emphasizedIds ?? EMPTY_IDS;
  // **強調の意味は呼び出し方で違う。** 単一中心の近傍では「中心」だが、
  // 合算グラフ(検索結果)では19件が全部「中心」になってしまい嘘になる。
  const emphasisTag = supplied?.emphasizedIds ? "一致" : "中心";

  const layoutResult: GraphLayoutResult = useMemo(() => {
    if (!visibleModel) return EMPTY_LAYOUT;
    if (held?.layout === params.layout) return held.layoutResult;
    if (params.layout === "organic") return layoutOrganic(visibleModel);
    return params.layout === "graph"
      ? layoutGraph(visibleModel)
      // 強調するノード(検索のヒット)を折り畳みで隠さない(裁定B109)。
      : layoutLanes(visibleModel, { expandedLanes, priorityIds: new Set([...emphasizedIds, ...visibleModel.nodes.filter((n) => n.idPath === params.selected).map((n) => n.id)]) });
  }, [visibleModel, params.layout, expandedLanes, emphasizedIds, params.selected, held]);

  /** いま見せている図の出どころ。これが変わったら、図が入れ替わったことになる。 */
  const source: object | null = supplied?.raw ?? nbhdQuery.data ?? held?.source ?? null;
  const nodesTruncated = (supplied ?? held)?.nodesTruncated ?? nbhdQuery.data?.nodes_truncated ?? false;
  const edgesTruncated = (supplied ?? held)?.edgesTruncated ?? nbhdQuery.data?.edges_truncated ?? false;
  if (!held || held.layout !== params.layout) {
    figureRef.current = source && model && visibleModel && !supplied
      ? { source, model, visibleModel, layout: params.layout, layoutResult, graphs, filterKey, nodesTruncated, edgesTruncated }
      : null;
  }

  const nodeById = useMemo(() => new Map(layoutResult.nodes.map((n) => [n.id, n])), [layoutResult.nodes]);
  const isDots = params.layout === "organic";
  // 点を押すと図のほうが動き、ポインタの下に別の点が来る。ブラウザはそれも
  // 「入った」「動いた」と知らせる。**利用者が動かすまでは、指したことにしない**
  // ——見たい図が、無関係な点の強調で薄くなる。位置が前と同じなら、動いていない。
  const pointer = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  const trackPointer = useCallback((e: { clientX: number; clientY: number }) => {
    const moved = !isSamePlace(pointer.current, e);
    pointer.current = { x: e.clientX, y: e.clientY, moved };
  }, []);
  // 図が入れ替わると、指していた点が「離れた」と言わずに消えることがある。
  // 無い点を指したままにすると、図全体が薄いままになる。
  const hoveredId = pointedId !== null && nodeById.has(pointedId) ? pointedId : null;

  // --- 視点 ---------------------------------------------------------------------
  const shownNode = layoutResult.nodes.find((n) => n.idPath === params.selected);
  // 実際にカードを描くときだけ真にする(選んだ物が図に無ければ、カードは出ない)。
  const hasCard = Boolean(panel) || Boolean(shownNode) || Boolean(selectedEdge);
  const hasPanel = Boolean(panel);
  const stacked = useStacked() && frame === "full";
  const bounds = useMemo(
    () => ({
      x: -VIEWBOX_PAD,
      y: -VIEWBOX_PAD,
      w: layoutResult.width + VIEWBOX_PAD * 2,
      h: layoutResult.height + VIEWBOX_PAD * 2,
    }),
    [layoutResult.width, layoutResult.height],
  );
  // 点は全体を収める(俯瞰のための配置)。カードは文字が読めることを先にして、
  // 幅だけを合わせる(全体は「全体をフィット」で見られる)。
  const home = useCallback(
    (size: Size) => {
      // 選んだときに出るカードの分は見ない。見ると、選んだだけで図が横へ跳ぶ。
      const insets = mapInsets(size, frame, hasPanel, stacked);
      return isDots ? cameraToFit(bounds, size, insets, DOT_FIT_MAX_K) : cameraToFitWidth(bounds, size, insets);
    },
    [bounds, frame, hasPanel, stacked, isDots],
  );
  const map = useMapCamera({ home, wheel: frame === "full" && !stacked ? "zoom" : "modifier" });
  const { size, camera, flyTo, jumpTo, zoomBy, wasDrag } = map;
  resetCameraRef.current = map.reset;
  const insets = mapInsets(size, frame, hasCard, stacked);
  const viewBox = viewBoxOf(camera, size);
  const narrow = size.w < WIDE_MIN && frame === "full";
  const bucket = zoomBucket(camera.k);

  // 図が入れ替わったら、**押した点を画面の同じ場所に置いたまま**新しい図を描き、
  // そこから全体が見える視点へ寄る。目で追っていた点を見失わせない(裁定B142)。
  const shownBefore = useRef<{ nodes: typeof nodeById; camera: typeof camera } | null>(null);
  const flying = useRef(false);
  useLayoutEffect(() => {
    setHoveredId(null);
    setHoveredEdgeKey(null);
    const before = shownBefore.current;
    const now = model && !supplied ? nodeById.get(model.centerId) : undefined;
    const was = now && before?.nodes.get(now.id);
    if (!before || !now || !was) {
      resetCamera();
      return;
    }
    const to = { x: now.x + now.w / 2, y: now.y + now.h / 2 };
    const { k } = before.camera;
    jumpTo({
      cx: to.x + before.camera.cx - (was.x + was.w / 2),
      cy: to.y + before.camera.cy - (was.y + was.h / 2),
      k,
    });
    const whole = home(size);
    // 見えていてほしいのは選んだ点。図の中から探した点は、中心とは限らない。
    const look = shownNode ? { x: shownNode.x + shownNode.w / 2, y: shownNode.y + shownNode.h / 2 } : to;
    flyTo(isInOpenArea(look, whole, size, insets) ? null : cameraAt(look, whole.k, size, insets));
    flying.current = true;
    // 図が入れ替わったときだけ動かす。ほかは、その時点の値を読むだけである。
  }, [source]);
  useLayoutEffect(() => {
    shownBefore.current = source && !supplied ? { nodes: nodeById, camera } : null;
  });

  useEffect(() => { if (!flying.current) resetCamera(); }, [params.layout, filterKey, resetCamera]);
  // 選んだ点が画面の外やカードの下にあるときだけ寄る。見えている点を選んで
  // 図が動くと、どこを見ていたか分からなくなる。
  const showPoint = useCallback((point: { x: number; y: number }) => {
    if (!isInOpenArea(point, camera, size, insets)) flyTo(cameraAt(point, camera.k, size, insets));
  }, [camera, size, insets, flyTo]);
  const showPointRef = useRef(showPoint);
  showPointRef.current = showPoint;
  const shownX = shownNode && shownNode.x + shownNode.w / 2;
  const shownY = shownNode && shownNode.y + shownNode.h / 2;
  // 選択・並べ方・その点の位置が変わったときだけ寄る。詳細が届くなどで配列が
  // 作り直されるたびに寄ると、利用者が動かした視点を引き戻す。
  useEffect(() => {
    // 入れ替わった直後は、上で決めた視点へ動いている途中である。
    if (flying.current) {
      flying.current = false;
      return;
    }
    if (map.measured && shownX !== undefined && shownY !== undefined) showPointRef.current({ x: shownX, y: shownY });
  }, [map.measured, params.selected, params.layout, shownX, shownY, source]);

  // --- 点の名前 -------------------------------------------------------------------
  const labelRequests: readonly LabelRequest[] = useMemo(() => {
    if (!isDots) return [];
    const scale = bucket * dotScale(bucket);
    const names = shortenDistinct(layoutResult.nodes.map(displayLabel), narrow ? DOT_LABEL_MAX_CHARS_NARROW : DOT_LABEL_MAX_CHARS);
    return layoutResult.nodes.map((n, i) => {
      const cx = n.x + n.w / 2;
      const cy = n.y + n.h / 2;
      const hub = n.degree >= HUB_MIN_DEGREE;
      // つながる相手の反対側に名前を置く(線の上に文字を重ねない)。
      let pull = 0;
      for (const id of adjacency.get(n.id) ?? []) {
        const o = nodeById.get(id);
        if (o) pull += Math.sign(o.x + o.w / 2 - cx);
      }
      const sides: readonly LabelSide[] = hub
        ? ["below", "above", "right", "left"]
        : pull > 0
          ? ["left", "below", "above", "right"]
          : ["right", "below", "above", "left"];
      return {
        id: n.id,
        text: names[i]!,
        x: cx,
        y: cy,
        r: (n.w / 2) * scale,
        fontSize: hub ? HUB_LABEL_SIZE : DOT_LABEL_SIZE,
        must: !supplied && n.id === model?.centerId,
        priority: (n.id === model?.centerId ? 1000 : 0) + (emphasizedIds.has(n.id) ? 100 : 0) + n.degree,
        sides,
      };
    });
  }, [isDots, layoutResult.nodes, adjacency, nodeById, emphasizedIds, model?.centerId, supplied, bucket, narrow]);
  const labelById = useMemo(() => new Map(labelRequests.map((r) => [r.id, r])), [labelRequests]);
  // 全体が見える倍率では、画面の端で切れる名前を置かない。拡大したら端は
  // 動かせるので、どこにでも置く。
  const visible = useMemo(() => {
    const whole = home(size);
    if (bucket !== zoomBucket(whole.k)) return undefined;
    const view = viewBoxOf(whole, size);
    const covered = narrow && !stacked ? zoomButtonsBox(size, hasPanel) : undefined;
    return {
      // 端までの距離は、刻みに丸めた倍率では1割近くずれる。
      k: whole.k,
      left: view.x,
      right: view.x + view.w,
      covered: covered && { x: view.x + covered.x / whole.k, y: view.y + covered.y / whole.k, w: covered.w / whole.k, h: covered.h / whole.k },
    };
  }, [home, size, bucket, narrow, stacked, hasPanel]);
  const placedLabels = useMemo(() => placeLabels(labelRequests, labelRequests, visible?.k ?? bucket, visible), [labelRequests, bucket, visible]);
  const hiddenLabelCount = labelRequests.length - placedLabels.size;

  // --- 状態行(グラフ自身から数える。裁定B93) ---------------------------------
  const status: NeighborhoodStatus = useMemo(
    () => ({
      nodeCount: model?.nodes.length ?? 0,
      edgeCount: model?.edges.length ?? 0,
      // 打ち切りは**取得元が言ったことをそのまま運ぶ**。合算グラフでは
      // 呼び出し側が集約して渡す(`SuppliedGraph` のdocstring参照)。
      nodesTruncated,
      edgesTruncated,
      fanoutTruncatedCount: model?.nodes.filter((n) => n.hasMore).length ?? 0,
    }),
    [model, nodesTruncated, edgesTruncated],
  );

  // --- 選択 --------------------------------------------------------------------
  const selectedNode: PlacedNode | null = useMemo(() => {
    if (!params.selected) return null;
    return layoutResult.nodes.find((n) => n.idPath === params.selected) ?? null;
  }, [layoutResult.nodes, params.selected]);
  // 合算した図の `centerId` は並べ始めの点で、中心ではない(`SuppliedGraph`)。
  const isCenterNode = useCallback(
    (n: PlacedNode) => !supplied && (n.idPath === center?.id_path || (!held && n.id === model?.centerId)),
    [supplied, center?.id_path, held, model?.centerId],
  );
  const isCenterSelected = !!selectedNode && isCenterNode(selectedNode);
  const selectedExpandedTypes = selectedNode ? expandedTypes[selectedNode.id] ?? new Set<string>() : new Set<string>();

  const setSelected = useCallback(
    (idPath: string | undefined) => {
      onParamsChange({ ...params, selected: idPath });
      setSelectedEdgeKey(null);
    },
    [onParamsChange, params],
  );

  // 次の図を待つ間に別の点を押したら、戻る先は「待っていた中心」である。
  const centerNode = model && (model.nodes.find((n) => n.idPath === center?.id_path) ?? modelNodeById.get(model.centerId));
  const centerName = centerNode ? displayLabel(centerNode) : "";
  const recenter = useCallback((idPath: string) => onRecenter(idPath, centerName), [onRecenter, centerName]);

  // **点を押したら、その点を中心にした図へ移る**(裁定B142)。いまの中心を
  // 押したときは移る先が無いので、詳細の開け閉めだけをする。
  const handleNodeClick = useCallback(
    (n: PlacedNode) => {
      if (isCenterNode(n)) setSelected(n.idPath === params.selected ? undefined : n.idPath);
      else recenter(n.idPath);
    },
    [isCenterNode, setSelected, recenter, params.selected],
  );

  const handleExpandType = useCallback(
    (typeKey: string) => {
      if (!selectedNode) return;
      const id = selectedNode.id;
      open((prev) => ({ ...prev, types: { ...prev.types, [id]: new Set([...(prev.types[id] ?? []), typeKey]) } }));
    },
    [selectedNode, open],
  );

  const handleExpandLane = useCallback((laneKey: string) => {
    open((prev) => ({ ...prev, lanes: new Set([...prev.lanes, laneKey]) }));
  }, [open]);

  const handleOpenDetail = useCallback((idPath: string) => {
    navigate({ name: "entity", idPath });
  }, []);

  // --- ツールバーの操作 ---------------------------------------------------------
  const handleDepthChange = useCallback(
    (depth: number) => onParamsChange({ ...params, depth }),
    [onParamsChange, params],
  );
  const handleLayoutChange = useCallback(
    (layout: GraphLayout) => onParamsChange({ ...params, layout }),
    [onParamsChange, params],
  );
  const handleAxesChange = useCallback(
    (axes: readonly string[]) => onParamsChange({ ...params, axes }),
    [onParamsChange, params],
  );

  const handleSvgClick = useCallback(
    (e: { target: EventTarget | null; currentTarget: EventTarget | null }) => {
      if (e.target === e.currentTarget || (e.target as Element).classList?.contains("jg-graph-svg-bg")) setSelected(undefined);
    },
    [setSelected],
  );

  const handleNodeKeyDown = useCallback(
    (e: ReactKeyboardEvent<SVGGElement>, n: PlacedNode) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        handleNodeClick(n);
      }
    },
    [handleNodeClick],
  );

  const axisFilterActive = params.axes.length > 0;

  // --- 描く ---------------------------------------------------------------------
  // **視点が動くだけの描き直しでは作り直さない。** ドラッグのたびに数百個の
  // 要素を作り直すと引っかかる。倍率に合わせる分は CSS の変数で動かす。
  const scene = useMemo(() => {
    if (!model) return null;
    return (
      <>
        {params.layout === "lanes"
          ? layoutResult.lanes.map((band) => (
              <text key={band.key} className="jg-graph-lane-title" x={band.x + band.w / 2} y={16} textAnchor="middle">
                {band.title}({band.count}件)
              </text>
            ))
          : null}

        {params.layout === "lanes"
          ? layoutResult.lanes.map((band) => {
              const shownCount = layoutResult.nodes.filter((n) => n.laneKey === band.key).length;
              if (shownCount >= band.count) return null;
              const y = MARGIN_TOP + HEADER_H + shownCount * (CARD_H + GAP_Y);
              const remaining = band.count - shownCount;
              return (
                <g
                  key={`${band.key}-more`}
                  transform={`translate(${band.x},${y})`}
                  className="jg-graph-node jg-graph-node--more"
                  role="button"
                  tabIndex={0}
                  aria-label={`${band.title}の残り${remaining}件を表示する`}
                  onClick={() => { if (!wasDrag()) handleExpandLane(band.key); }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      handleExpandLane(band.key);
                    }
                  }}
                >
                  <rect width={CARD_W} height={CARD_H} rx={10} />
                  <text x={CARD_W / 2} y={22} textAnchor="middle">
                    +{remaining}件
                  </text>
                </g>
              );
            })
          : null}

        {(() => {
          if (params.layout !== "lanes") return null;
          const asideNodes = layoutResult.nodes.filter((n) => n.laneKey === ASIDE_LANE.key);
          if (asideNodes.length === 0) return null;
          const top = Math.min(...asideNodes.map((n) => n.y));
          return (
            <g>
              <line className="jg-graph-aside-divider" x1={0} y1={top - 20} x2={layoutResult.width} y2={top - 20} />
              <text className="jg-graph-lane-title" x={12} y={top - 6}>
                その他
              </text>
            </g>
          );
        })()}

        <g className="jg-graph-edges">
          {layoutResult.edges.map((e) => {
            const s = nodeById.get(e.source);
            const t = nodeById.get(e.target);
            if (!s || !t) return null;
            const touchesHovered = hoveredId ? e.source === hoveredId || e.target === hoveredId : false;
            // 中心はほとんどの線に触れるので、名前を全部出すと点の名前を覆う。
            const touchesSelected = !isCenterSelected && (e.source === selectedNode?.id || e.target === selectedNode?.id);
            const active = e.key === hoveredEdgeKey || touchesHovered || selectedEdgeKey === e.key;
            const dim = hoveredId ? !touchesHovered : false;
            const midX = (s.x + s.w / 2 + t.x + t.w / 2) / 2;
            const midY = (s.y + s.h / 2 + t.y + t.h / 2) / 2;
            // 点どうしは中心から中心へ引き、点の下に敷く(拡大で点だけ小さく
            // しても隙間が空かない)。向きの矢印は、見ている線にだけ付ける。
            const straight = isDots && !e.d.includes("Q");
            const d = straight ? `M ${s.x + s.w / 2} ${s.y + s.h / 2} L ${t.x + t.w / 2} ${t.y + t.h / 2}` : e.d;
            return (
              <g key={e.key} className={`jg-graph-edge${dim ? " is-dim" : ""}${active || touchesSelected ? " is-active" : ""}`} role="button" tabIndex={0}
                aria-label={`${displayLabel(s)} → ${predicateLabel(e.predicate)} → ${displayLabel(t)}`}
                aria-pressed={selectedEdgeKey === e.key}
                onClick={() => { if (!wasDrag()) setSelectedEdgeKey((k) => k === e.key ? null : e.key); }}
                onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setSelectedEdgeKey((k) => k === e.key ? null : e.key); } }}
                onFocus={(event) => { setHoveredEdgeKey(e.key); if (isKeyboardFocus(event.currentTarget)) showPointRef.current({ x: midX, y: midY }); }} onBlur={() => setHoveredEdgeKey(null)}
                onMouseEnter={(event) => { if (!isSamePlace(pointer.current, event)) setHoveredEdgeKey(e.key); }}
                onMouseMove={() => { if (pointer.current?.moved) setHoveredEdgeKey(e.key); }} onMouseLeave={() => setHoveredEdgeKey(null)}>
                <path d={d} className="jg-graph-edge__hit" />
                <path d={d} className="jg-graph-edge__path" />
                {!isDots || active ? <path d={e.d} className="jg-graph-edge__arrow" markerEnd="url(#jg-arrow)" /> : null}
                {active || touchesSelected ? (
                  <g className="jg-graph-fixed" style={{ transform: `translate(${midX}px, ${midY}px) scale(var(--inv))` }}>
                    <text className="jg-graph-edge__label" textAnchor="middle" y={4}>
                      {predicateLabel(e.predicate)}
                    </text>
                  </g>
                ) : null}
              </g>
            );
          })}
        </g>

        <g className="jg-graph-nodes">
          {layoutResult.nodes.map((n) => {
            const isEmphasized = n.id === model.centerId || emphasizedIds.has(n.id);
            const isSelected = n.idPath === params.selected;
            const isHovered = n.id === hoveredId;
            const isNeighborOfHover = hoveredId ? adjacency.get(hoveredId)?.has(n.id) ?? false : false;
            const passesAxisFilter = !axisFilterActive || (n.axis !== undefined && params.axes.includes(n.axis));
            const dim = hoveredId ? !(isHovered || isNeighborOfHover) : !passesAxisFilter;
            const isDot = n.shape === "dot";
            const full = displayLabel(n);
            const r = n.w / 2;
            const label = labelById.get(n.id);
            const placed = placedLabels.get(n.id);
            const side = placed?.side ?? (isHovered || isSelected ? label?.sides?.[0] ?? "right" : null);
            const anchor = label && side ? labelAnchor(side, label.r, label.fontSize) : null;
            return (
              <g
                key={n.id}
                transform={isDot ? `translate(${n.x + r},${n.y + r})` : `translate(${n.x},${n.y})`}
                className={[
                  "jg-graph-node",
                  isEmphasized ? "is-center" : "",
                  // 検索の図では、見つかった物を塗り、つながる相手を白抜きにする。
                  supplied?.emphasizedIds && !isEmphasized ? "is-context" : "",
                  isSelected ? "is-selected" : "",
                  isHovered ? "is-hovered" : "",
                  dim ? "is-dim" : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
                role="button"
                tabIndex={0}
                aria-pressed={isSelected}
                aria-label={`${typeLabel(n.type)}: ${full}`}
                onClick={() => { if (!wasDrag()) handleNodeClick(n); }}
                onKeyDown={(e) => handleNodeKeyDown(e, n)}
                onMouseEnter={(e) => { if (!isSamePlace(pointer.current, e)) setHoveredId(n.id); }}
                onMouseMove={() => { if (pointer.current?.moved) setHoveredId(n.id); }}
                onFocus={(e) => { setHoveredId(n.id); if (isKeyboardFocus(e.currentTarget)) showPointRef.current({ x: n.x + n.w / 2, y: n.y + n.h / 2 }); }}
                onBlur={() => setHoveredId(null)}
                onMouseLeave={() => setHoveredId((h) => (h === n.id ? null : h))}
              >
                <title>{full}</title>
                {isDot ? (
                  <>
                    <g className="jg-graph-shape" style={{ "--c": axisColorVar(n.axis) } as CSSProperties}>
                      <circle className="jg-graph-node__halo" r={r + 7} />
                      {n.hasMore ? <circle className="jg-graph-node__more-ring" r={r + 4} /> : null}
                      {SQUARE_TYPES.has(n.type) ? (
                        <rect className="jg-graph-node__dot" x={-r * 0.86} y={-r * 0.86} width={r * 1.72} height={r * 1.72} rx={r * 0.38} />
                      ) : (
                        <circle className="jg-graph-node__dot" r={r} />
                      )}
                    </g>
                    {anchor && label ? (
                      <g className="jg-graph-fixed" style={{ transform: "scale(var(--inv))" }}>
                        <text
                          className="jg-graph-node__dot-label"
                          x={anchor.x}
                          y={anchor.y}
                          textAnchor={anchor.textAnchor}
                          style={{ fontSize: label.fontSize }}
                          data-hub={label.fontSize === HUB_LABEL_SIZE}
                          data-must={label.must}
                        >
                          {label.text}
                        </text>
                      </g>
                    ) : null}
                  </>
                ) : (
                  <>
                    <rect className="jg-graph-node__card" width={n.w} height={n.h} rx={10} />
                    <circle className="jg-graph-node__mark" cx={14} cy={n.h / 2} r={4.5} style={{ fill: axisColorVar(n.axis) }} />
                    <text className="jg-graph-node__label" x={26} y={16}>
                      {truncateForWidth(full, LABEL_MAX_CHARS).text}
                    </text>
                    <text className="jg-graph-node__type" x={26} y={29}>
                      {typeLabel(n.type)}
                    </text>
                    {n.hasMore ? (
                      <text className="jg-graph-node__more" x={n.w - 10} y={16} textAnchor="end">
                        ⋯
                      </text>
                    ) : null}
                  </>
                )}
                {isEmphasized && !isDot ? (
                  <text className="jg-graph-node__center-tag" x={n.w} y={-6} textAnchor="end">
                    {emphasisTag}
                  </text>
                ) : null}
              </g>
            );
          })}
        </g>
      </>
    );
  }, [
    model, params.layout, params.selected, params.axes, layoutResult, nodeById, adjacency, emphasizedIds, emphasisTag,
    supplied?.emphasizedIds, hoveredId, hoveredEdgeKey, selectedEdgeKey, selectedNode, isCenterSelected, axisFilterActive, isDots,
    labelById, placedLabels, handleExpandLane, handleNodeClick, handleNodeKeyDown, wasDrag,
  ]);

  const presentAxes = model ? [...new Set(model.nodes.map((n) => n.axis).filter((a): a is string => !!a))] : [];
  const note = [
    status.fanoutTruncatedCount > 0
      ? isDots ? "続きがあるのは、点線の輪が付いた点です。" : "続きがあるのは、「⋯」の印が付いた記録です。"
      : "",
    model && visibleModel && visibleModel !== model
      ? `絞り込み後: ${visibleModel.nodes.length}点・${visibleModel.edges.length}関係（起点を含む）。`
      : "",
    hiddenLabelCount > 0 ? `名前を出していない点が${hiddenLabelCount}件あります。拡大すると出ます。` : "",
  ].filter(Boolean).join(" ");
  // 狭い画面では操作の列に文を置く高さが無いので、カードの中へ移す。
  // **消さない**——省いた物があることは、どの大きさの画面でも言う(裁定B82)。
  const notesInCard = size.w < WIDE_MIN && hasCard;
  const notes = (
    <div className="jg-dock__notes">
      <p role="status">{neighborhoodStatusText(status)}</p>
      {note ? <p>{note}</p> : null}
    </div>
  );
  const svgStyle = { "--inv": 1 / camera.k, "--dot": dotScale(camera.k) } as CSSProperties;

  const edgeCard = selectedEdge ? (
    <aside className="jg-graph-inspector" aria-label="関係の出典">
      <div className="jg-graph-inspector__head">
        <h2 className="jg-graph-inspector__title">{predicateLabel(selectedEdge.predicate)}</h2>
        <CloseButton label="関係の出典を閉じる" onClick={() => setSelectedEdgeKey(null)} />
      </div>
      <p>
        {displayLabel(modelNodeById.get(selectedEdge.source)!)} の{predicateLabel(selectedEdge.predicate)}は、
        {displayLabel(modelNodeById.get(selectedEdge.target)!)} です。
      </p>
      <SourceNote graphs={graphs[selectedEdge.graph] ? graphs : { [selectedEdge.graph]: { graph: selectedEdge.graph, available: false, source: "", fetched_on: "", license: "" } }} onlyGraphs={[selectedEdge.graph]} />
      <p className="jg-xs jg-muted jg-graph-uri">記録グラフ: {selectedEdge.graph}</p>
    </aside>
  ) : null;
  const nodeCard = selectedNode && !edgeCard ? (
    <Inspector
      node={selectedNode}
      isCenter={isCenterSelected}
      detail={detailQuery}
      expandedTypes={selectedExpandedTypes}
      onExpandType={handleExpandType}
      onRecenter={recenter}
      onOpenDetail={handleOpenDetail}
      onUseAsPathEnd={onUseAsPathEnd}
      onClose={() => setSelected(undefined)}
    />
  ) : null;
  const detailCard = edgeCard ?? nodeCard;
  const detailInfo = selectedEdge
    ? { key: selectedEdge.key, label: predicateLabel(selectedEdge.predicate) }
    : selectedNode ? { key: selectedNode.id, label: displayLabel(selectedNode) } : null;

  // 最初の図まで戻ると「戻る」は消える。押した人のフォーカスを図へ移す。
  // 戻る先がいまの図に無いと、図も一度消える。次の図が現れるまで待つ。
  const root = useRef<HTMLDivElement>(null);
  const backFocused = useRef(false);
  const hasBack = back !== undefined;
  useLayoutEffect(() => {
    if (hasBack || !backFocused.current) return;
    const svg = root.current?.querySelector<SVGSVGElement>(".jg-graph-svg");
    if (!svg) return;
    backFocused.current = false;
    if (document.activeElement === document.body) svg.focus({ preventScroll: true });
  });

  // 開いている物を、上にある順に1つずつ閉じる。
  const handleEscape = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Escape") return;
    const open = e.currentTarget.querySelector<HTMLDetailsElement>(".jg-pop[open]");
    if (open) {
      open.open = false;
      open.querySelector("summary")?.focus();
    } else if (showTable) setShowTable(false);
    else if (selectedEdgeKey !== null) setSelectedEdgeKey(null);
    else if (params.selected) setSelected(undefined);
  };

  return (
    <div ref={root} className={`jg-graph-view jg-graph-view--${frame}`} data-card={hasCard} onKeyDown={handleEscape}>
      {hasSubject ? (
        <div className="jg-graph-view__top">
          {back ? (
            <button type="button" className="jg-mapchip jg-graph-back" onClick={back.onBack}
              onFocus={() => { backFocused.current = true; }} onBlur={() => { backFocused.current = false; }}>
              <Icon d="M15 5l-7 7 7 7" size={18} />
              <span className="jg-graph-back__name">{back.label}</span>に戻る
            </button>
          ) : null}
          <AxisChips axes={params.axes} presentAxes={presentAxes} onAxesChange={handleAxesChange} />
        </div>
      ) : null}

      {!hasSubject && waiting ? <div className="jg-graph-view__message"><Loading label={waiting} /></div> : null}
      {nbhdQuery.status === "loading" ? <div className={`jg-graph-view__message${held ? " jg-graph-view__message--over" : ""}`}><Loading label="つながりを取得中" /></div> : null}
      {nbhdQuery.status === "error" ? <div className="jg-graph-view__message"><ErrorBox>{nbhdQuery.error.message}</ErrorBox></div> : null}
      {nbhdQuery.status === "ready" && nbhdQuery.data === null ? <div className="jg-graph-view__message"><Empty>つながりが見つかりませんでした。</Empty></div> : null}

      {panel || detailCard ? (
        <MapCard detail={detailInfo}>
          {detailCard}
          {/* 選んだ点を閉じたら、読んでいた一覧の場所に戻れるように残しておく。 */}
          {panel ? <div hidden={detailCard !== null}>{panel}</div> : null}
          {notesInCard && hasSubject ? notes : null}
        </MapCard>
      ) : null}

      {hasSubject ? (
        <>
      <ZoomControls onZoomIn={() => zoomBy(1.4)} onZoomOut={() => zoomBy(1 / 1.4)}
        onFit={() => flyTo(cameraToFit(bounds, size, insets, isDots ? DOT_FIT_MAX_K : 1))} />

      <GraphDock
        depth={params.depth}
        depthMin={NEIGHBORHOOD_DEPTH.min}
        depthMax={NEIGHBORHOOD_DEPTH.max}
        onDepthChange={handleDepthChange}
        showDepth={showDepth}
        layout={params.layout}
        onLayoutChange={handleLayoutChange}
        showTable={showTable}
        onToggleTable={() => setShowTable((s) => !s)}
        notes={notesInCard ? null : notes}
        filters={model ? <GraphFilters model={model} params={params} onChange={onParamsChange} /> : null}
      />

        </>
      ) : null}

      {showTable && model ? (
        <div className="jg-graph-sheet">
          <div className="jg-graph-sheet__head">
            <h2 className="jg-h3">すべての関係</h2>
            <CloseButton label="表を閉じる" onClick={() => setShowTable(false)} />
          </div>
          <GraphTable model={model} graphs={graphs} />
        </div>
      ) : null}

      {/* 図は最後に置く。線と点が数百あり、先に置くと Tab で全部を通らないと
          カードや操作に着かない(見た目の重なりは z-index が決める)。 */}
      {model ? (
        <svg
          ref={map.ref}
          viewBox={`${viewBox.x} ${viewBox.y} ${viewBox.w} ${viewBox.h}`}
          className={`jg-graph-svg${map.dragging ? " is-dragging" : ""}`}
          style={svgStyle}
          role="group"
          tabIndex={0}
          aria-label="つながりの図。点を押すと、その点を中心にした図に切り替わります。矢印キーで移動、＋と−で拡大縮小"
          aria-busy={held !== null}
          {...map.handlers}
          onMouseMoveCapture={trackPointer}
          // ダブルクリックの2回目は、図が動いたあとで別の物に当たる。どこに
          // 当たっても、1回目で開いた詳細を閉じたり替えたりしない。
          onClickCapture={(e) => { trackPointer(e); if (e.detail > 1) e.stopPropagation(); }}
          onClick={(e) => { if (!wasDrag()) handleSvgClick(e); }}
        >
          <defs>
            <marker id="jg-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
              <path d="M0,1 L9,5 L0,9 z" className="jg-graph-arrow" />
            </marker>
          </defs>
          <rect
            className="jg-graph-svg-bg"
            x={viewBox.x - 1000}
            y={viewBox.y - 1000}
            width={viewBox.w + 2000}
            height={viewBox.h + 2000}
            fill="transparent"
          />
          {scene}
        </svg>
      ) : null}
    </div>
  );
}
