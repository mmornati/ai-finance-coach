import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderApp } from "@/test/utils";
import { CashflowCard, monthTransactionsUrl } from "./Dashboard";
import userEvent from "@testing-library/user-event";
import { resetCsrfForTests } from "@/lib/api";

let body: Record<string, unknown>;
beforeEach(() => {
  resetCsrfForTests();
  body = {};
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } })));
});
afterEach(() => vi.unstubAllGlobals());

describe("dashboard cash-flow card", () => {
  it("asks for 6 months by default and for everything since the first data with All", async () => {
    body = { household: { months: [] }, coverage: { notes: [], notes_msg: [] } };
    renderApp(<CashflowCard />);
    const asked = () => (fetch as unknown as ReturnType<typeof vi.fn>).mock.calls.map((c) => String(c[0])).filter((u) => u.includes("/analytics/cashflow"));
    await vi.waitFor(() => expect(asked().at(-1)).toMatch(/months=6\b/));
    await userEvent.click(screen.getByRole("button", { name: "All" }));
    await vi.waitFor(() => expect(asked().at(-1)).toMatch(/months=600\b/));
  });
});

it("a cash-flow month opens the transactions of that whole month", () => {
  expect(monthTransactionsUrl("2026-02")).toBe("/transactions?date_from=2026-02-01&date_to=2026-02-28");
  expect(monthTransactionsUrl("2024-02")).toBe("/transactions?date_from=2024-02-01&date_to=2024-02-29");
  expect(monthTransactionsUrl("2025-12")).toBe("/transactions?date_from=2025-12-01&date_to=2025-12-31");
});
