// 経路の両端を、図の点や詳細ページから1つずつ選べるようにする(裁定B143)。
import type { Route } from "../../router";

export type PathEnd = "from" | "to";
export type PathEnds = Readonly<Partial<Record<PathEnd, string>>>;

// 経路の画面で最後に見ていた両端。図へ戻ってもう片方を選ぶ間だけ要るので、
// 保存はしない(読み直したら忘れてよい)。
let last: PathEnds = {};

export function rememberPathEnds(ends: PathEnds): void {
  last = ends;
}

/**
 * 片方の端を決めた経路の画面。
 *
 * もう片方だけが決まっていれば、それと組にする。両方決まっているときは
 * 前に見終えた経路なので、新しく始める。
 */
export function pathRouteWith(end: PathEnd, idPath: string): Route {
  const other: PathEnd = end === "from" ? "to" : "from";
  const kept = last[end] === undefined && last[other] !== idPath ? last[other] : undefined;
  return { name: "path", [end]: idPath, [other]: kept };
}
