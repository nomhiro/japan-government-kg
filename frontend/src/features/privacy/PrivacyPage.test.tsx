// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../../app/App";
import { AppShell } from "../../app/shell/AppShell";
import { parseHash, routeToHash } from "../../router";

afterEach(() => {
  cleanup();
  window.location.hash = "";
});

describe("個人情報の扱い(#/privacy)", () => {
  it("使う目的・公開しないもの・問い合わせ先を出す", () => {
    window.location.hash = "#/privacy";
    render(<App />);
    expect(screen.getByRole("heading", { name: "集めている資料と、個人情報の扱い" })).toBeTruthy();
    // 政治資金収支報告書を保存する前提の約束(裁定B134)。消すなら、先に保存をやめる。
    expect(screen.getByText(/組織の資料、政治資金収支報告書\)を集め/)).toBeTruthy();
    expect(screen.getByText(/政府の活動と政治資金の記録を作って公開すること/)).toBeTruthy();
    expect(screen.getByText(/寄附をした個人の情報は公開しません/)).toBeTruthy();
    for (const name of ["使う目的", "含まれることがある個人情報", "公開しないもの", "保存のしかた", "お問い合わせ"]) {
      expect(screen.getByRole("heading", { name })).toBeTruthy();
    }
    expect(screen.getByRole("link", { name: "info@norr-tech.com" }).getAttribute("href")).toBe(
      "mailto:info@norr-tech.com",
    );
  });

  it("どの画面のフッターからも1回で行ける", () => {
    render(
      <AppShell route={{ name: "chat" }}>
        <p />
      </AppShell>,
    );
    const link = screen.getByRole("link", { name: "個人情報の扱い" });
    expect(link.closest("footer")).not.toBeNull();
    expect(link.getAttribute("href")).toBe("#/privacy");
  });

  it("ハッシュと往復する", () => {
    expect(parseHash("#/privacy")).toEqual({ name: "privacy" });
    expect(routeToHash({ name: "privacy" })).toBe("#/privacy");
  });
});
