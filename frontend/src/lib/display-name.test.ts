import { describe, expect, it } from "vitest";
import { budgetProjectKey, displayNameWithYear, newestSheetOnly } from "./display-name";

const hit = (id_path: string, label = "架空の事業") => ({ id_path, label });

describe("予算事業のレビューシート年度(裁定B137)", () => {
  it("事業そのものだけを年度の付く記録として読む(下にぶら下がる記録は対象外)", () => {
    expect(budgetProjectKey("budget/2026/123")).toEqual({ year: 2026, projectId: "123" });
    expect(budgetProjectKey("budget/2026/123/0")).toBeNull();
    expect(budgetProjectKey("org/2000012020001")).toBeNull();
  });

  it("同じ名前の2つの年度を、名前の後ろの年度で見分けられる", () => {
    expect(displayNameWithYear(hit("budget/2025/123"))).toBe("架空の事業（2025年度）");
    expect(displayNameWithYear(hit("budget/2026/123"))).toBe("架空の事業（2026年度）");
    expect(displayNameWithYear(hit("org/2000012020001", "総務省"))).toBe("総務省");
  });

  it("同じ事業は新しい年度だけを残し、片方の年度にしか無い事業は落とさない", () => {
    const hits = [hit("budget/2025/1"), hit("org/9"), hit("budget/2026/1"), hit("budget/2025/2")];
    expect(newestSheetOnly(hits).map((h) => h.id_path)).toEqual(["org/9", "budget/2026/1", "budget/2025/2"]);
  });
});
