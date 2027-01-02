// 共通の枠(裁定B105・B106・B136): 告知(静的HTML)→ ヘッダ(名前・検索欄・
// ページの切り替え・表示の切り替え)→ 本文 → フッタ。
//
// 図の画面(トップ・検索・探索)では、ヘッダを図の上に浮かべ、フッタは図の隅の
// 1行にする。読む画面では、ヘッダを上に留め、フッタを文書の終わりに置く。
// 検索欄は全画面で同じ1つ。
import { useEffect, useLayoutEffect, useRef, useState, type JSX, type ReactNode } from "react";
import { LegalLinks, REPO_URL } from "../../components/LegalLinks";
import { navigate, navigationCount, routeToHash, type Route } from "../../router";
import { titleForRoute, useDocumentTitle } from "../document-title";
import { Omnibox } from "./Omnibox";
import { ThemeToggle } from "./ThemeToggle";
// 土台のCSS(tokens → base)は main.tsx が読み込む。ここはシェル自身の分だけ。
import "./shell.css";

interface NavItem {
  readonly label: string;
  readonly route: Route;
  readonly isActive: (route: Route) => boolean;
}

const NAV: readonly NavItem[] = [
  { label: "全体を見る", route: { name: "top" }, isActive: (r) => r.name === "top" || r.name === "budget" },
  {
    label: "つながりを辿る",
    route: { name: "explore" },
    isActive: (r) => r.name === "search" || r.name === "entity" || r.name === "explore",
  },
  { label: "経路", route: { name: "path" }, isActive: (r) => r.name === "path" },
  { label: "聞く", route: { name: "chat" }, isActive: (r) => r.name === "chat" },
  { label: "データとAPI", route: { name: "data" }, isActive: (r) => r.name === "data" },
];

const RELEASES_URL = "https://github.com/nomhiro/japan-government-kg/releases";

/** 図が画面いっぱいになる画面。 */
export function isMapRoute(route: Route): boolean {
  return route.name === "top" || route.name === "search" || route.name === "explore";
}

export function AppShell({ route, children }: { route: Route; children: ReactNode }): JSX.Element {
  const mainRef = useRef<HTMLElement>(null);
  const [navOpen, setNavOpen] = useState(false);

  // タブ・履歴・ブックマークで画面を区別できるようにする
  // (`entity` だけは EntityPage が表示名を使って書く。document-title.ts 参照)。
  useDocumentTitle(titleForRoute(route));

  const onMap = isMapRoute(route);
  useLayoutEffect(() => {
    document.documentElement.setAttribute("data-screen", onMap ? "map" : "document");
    return () => document.documentElement.removeAttribute("data-screen");
  }, [onMap]);

  // ルートが変わったら本文の先頭へ戻す。旧実装は前の画面のスクロール位置が
  // 残り、遷移したのに同じ場所を見ているように見えることがあった。
  // `route` はハッシュが変わるたびに作り直される。図の状態(選択・中心)だけが
  // 変わったときに先頭へ送ると、詳細ページで点を押すたびに図が画面から逃げる。
  const place = `${routeToHash(route)} ${navigationCount()}`;
  useEffect(() => { window.scrollTo({ top: 0, behavior: "auto" }); }, [place]);
  useEffect(() => { setNavOpen(false); }, [route]);

  return (
    <div className={`jg-shell${onMap ? " jg-shell--map" : ""}`}>
      {/* スキップは <a href="#main"> にしない —— ハッシュルータが "#main" を
          未知のハッシュとして解釈して404画面へ飛んでしまう。 */}
      <button type="button" className="jg-skip" onClick={() => mainRef.current?.focus()}>
        本文へ移動
      </button>

      <header className="jg-header">
        <div className="jg-header__inner">
          <div className="jg-island jg-island--search">
          <a
            className="jg-brand"
            href={routeToHash({ name: "top" })}
            onClick={(e) => {
              e.preventDefault();
              navigate({ name: "top" });
            }}
          >
            <span className="jg-brand__mark" aria-hidden="true">
              <svg width="26" height="26" viewBox="0 0 26 26" fill="none">
                {/* 6軸を6つの点として置いた印。装飾ではなく、この製品が
                    「型付きのつながり」であることを示す。 */}
                <circle cx="13" cy="13" r="3.4" fill="var(--axis-work)" />
                <circle cx="13" cy="3.6" r="2.2" fill="var(--axis-agent)" />
                <circle cx="21.1" cy="8.3" r="2.2" fill="var(--axis-event)" />
                <circle cx="21.1" cy="17.7" r="2.2" fill="var(--axis-money)" />
                <circle cx="13" cy="22.4" r="2.2" fill="var(--axis-place)" />
                <circle cx="4.9" cy="17.7" r="2.2" fill="var(--axis-concept)" />
                <circle cx="4.9" cy="8.3" r="2.2" fill="var(--axis-agent)" opacity="0.55" />
                <g stroke="var(--rule-strong)" strokeWidth="1">
                  <path d="M13 13 13 3.6M13 13 21.1 8.3M13 13 21.1 17.7M13 13 13 22.4M13 13 4.9 17.7M13 13 4.9 8.3" />
                </g>
              </svg>
            </span>
            <span className="jg-brand__text">
              <span className="jg-brand__name">日本政府ナレッジグラフ</span>
              <span className="jg-brand__sub">非公式・第三者による構造化データ</span>
            </span>
          </a>

          <Omnibox query={route.name === "search" ? route.q : ""} />
          <button
            type="button"
            className="jg-navtoggle"
            aria-expanded={navOpen}
            aria-controls="jg-nav"
            onClick={() => setNavOpen((v) => !v)}
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
              <path d="M4 7h16M4 12h16M4 17h16" />
            </svg>
            <span className="jg-sr">メニュー</span>
          </button>
          </div>

          <div className={`jg-island jg-island--nav${navOpen ? " is-open" : ""}`}>
          <nav
            id="jg-nav"
            className="jg-nav"
            aria-label="主要なページ"
          >
            {NAV.map((item) => {
              const href = routeToHash(item.route);
              const active = item.isActive(route);
              return (
                <a
                  key={item.label}
                  href={href}
                  aria-current={active ? "page" : undefined}
                  onClick={(e) => {
                    e.preventDefault();
                    // もうその場所にいると、画面は変わらず、下の effect も動かない。
                    setNavOpen(false);
                    navigate(item.route);
                  }}
                >
                  {item.label}
                </a>
              );
            })}
          </nav>

          <ThemeToggle />
          </div>
        </div>
      </header>

      <main id="main" className="jg-main" tabIndex={-1} ref={mainRef}>
        {children}
      </main>

      {onMap ? (
        <footer className="jg-attribution">
          <LegalLinks />
        </footer>
      ) : (
      <footer className="jg-footer">
        <div className="jg-footer__inner">
          <div className="jg-stack jg-stack--2">
            <h2 className="jg-h3">このデータについて</h2>
            <p className="jg-sm jg-ink2">
              日本国政府が公開するデータを第三者が構造化したナレッジグラフです。政府による公式なデータセットではありません。
              判断の根拠には一次資料をご確認ください。
            </p>
            <p className="jg-xs jg-muted">
              一次資料は、e-Gov法令検索、法人番号公表サイト、行政事業レビュー(RS)などです。
            </p>
            <p className="jg-xs jg-muted">
              ライセンス: 公共データ利用規約(第1.0版)(PDL1.0)。編集・加工を行ったこと及びその主体の記載が必要です。
            </p>
          </div>
          <div className="jg-stack jg-stack--2">
            <h2 className="jg-h3">データとAPI</h2>
            <a className="jg-sm" href={routeToHash({ name: "data" })} onClick={(e) => { e.preventDefault(); navigate({ name: "data" }); }}>
              データとAPIの使い方
            </a>
            <a className="jg-sm" href="/def/">
              語彙(オントロジー)の一覧
            </a>
            <a className="jg-sm" href={RELEASES_URL} target="_blank" rel="noopener noreferrer">
              KG本体のダウンロード(GitHub Releases)
            </a>
            <a className="jg-sm" href={REPO_URL} target="_blank" rel="noopener noreferrer">
              ソースコード(GitHub)
            </a>
            <a className="jg-sm" href={routeToHash({ name: "privacy" })} onClick={(e) => { e.preventDefault(); navigate({ name: "privacy" }); }}>
              個人情報の扱い
            </a>
          </div>
        </div>
      </footer>
      )}
    </div>
  );
}
