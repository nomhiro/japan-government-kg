// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import type { EntityDetailResponse } from "../../api/client";
import { Inspector, type InspectorProps } from "./Inspector";

afterEach(cleanup);

const NODE = { id: "x", idPath: "budget/2025/1/1", type: "Expenditure", label: "架空の支出", degree: 1, hasMore: false } as unknown as InspectorProps["node"];
const DETAIL = {
  id: "x", id_path: "budget/2025/1/1", type: "Expenditure", label: "架空の支出",
  attributes: { recipientMatchCategory: [{ value: "resolved", graph: "g" }] },
  relationships: {}, graphs: {}, incoming_totals: [], relationships_limit: 50, relationships_truncated: false,
} as unknown as EntityDetailResponse;

function show(extra: Partial<InspectorProps> = {}): void {
  render(
    <Inspector
      node={NODE} isCenter detail={{ status: "ready", data: DETAIL }} expandedTypes={new Set()}
      onExpandType={() => {}} onRecenter={() => {}} onOpenDetail={() => {}} onClose={() => {}} {...extra}
    />,
  );
}

it("決まった値は、語彙の日本語の名前で出す(裁定B143)", () => {
  show();
  expect(screen.getByText("法人番号で特定できた")).toBeTruthy();
  expect(screen.queryByText("resolved")).toBeNull();
});

it("選んだ点を、経路の始点にも終点にもできる", async () => {
  const use = vi.fn();
  show({ onUseAsPathEnd: use });
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "経路の始点にする" }));
  await user.click(screen.getByRole("button", { name: "経路の終点にする" }));
  expect(use.mock.calls).toEqual([["from", "budget/2025/1/1"], ["to", "budget/2025/1/1"]]);
});
