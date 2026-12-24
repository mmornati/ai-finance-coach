import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderApp } from "@/test/utils";
import { CashflowCard, monthTransactionsUrl, ThisMonth } from "./Dashboard";
import userEvent from "@testing-library/user-event";
import { resetCsrfForTests } from "@/lib/api";

const month = {
  month: "2026-10", partial: true, as_of: "2026-10-08", total_spent: "900.00", household_monthly_avg: "2000.00", household_avg_months: 6,
  categories: [], groups: [], coverage: { rule: "", months: [], n_months: 0, accounts: [], skipped_months: [], partial_current_month: null, notes: [] },
  run_so_far: "700.00", usual_to_date: "500.00", day: 8,
  deferred: [{ account: "Card A", pending_total: "123.00", n: 4, from: "2026-10-02", to: "2026-10-07", next_debit: "2026-10-28", balance: "1000.00", left_after: "877.00", balance_date: "2026-10-08" }],
};
let body: Record<string, unknown>;
beforeEach(() => {
  resetCsrfForTests();
  body = month;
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
  expect(monthTransactionsUrl("2026-02")).toBe("/transactions?date_from=2026-02-01&date_to=2026-02-28&date_basis=booking");
  expect(monthTransactionsUrl("2024-02")).toBe("/transactions?date_from=2024-02-01&date_to=2024-02-29&date_basis=booking");
  expect(monthTransactionsUrl("2025-12")).toBe("/transactions?date_from=2025-12-01&date_to=2025-12-31&date_basis=booking");
});

const nb = (s: string | null) => (s ?? "").replace(/[\u00a0\u202f]/g, " ");

describe("dashboard month card", () => {
  it("shows spent, usual at this day, the gap in words and one block per deferred card", async () => {
    renderApp(<ThisMonth />);
    expect(await screen.findByText("Usual by day 8")).toBeInTheDocument();
    expect(nb(screen.getByText(/more than a usual month by this date/).textContent)).toBe("200 € more than a usual month by this date");
    const card = screen.getByText("Deferred-debit cards").parentElement!.parentElement!;
    expect(screen.getAllByText("Deferred-debit cards")).toHaveLength(1);
    expect(nb(card.textContent)).toMatch(/123,00 € of purchases \(2 oct\.? to 7 oct\.?\) will be debited on 28 oct/i);
    expect(nb(card.textContent)).toContain("877,00 €");
    expect(card.textContent).toContain("Purchases from the last day or two may be missing");
  });

  it("shows no deferred block and no day for a month that is not the current one", async () => {
    body = { ...month, day: null };
    renderApp(<ThisMonth />);
    await screen.findByText("Spent");
    expect(screen.queryByText("Deferred-debit cards")).not.toBeInTheDocument();
    expect(screen.queryByText(/Usual by day/)).not.toBeInTheDocument();
  });

  it("words a gap below usual, a zero gap, a missing next debit date and a missing balance", async () => {
    const card = { ...month.deferred[0], next_debit: null, balance: null, left_after: null };
    body = { ...month, run_so_far: "300.00", deferred: [card] };
    const { unmount } = renderApp(<ThisMonth />);
    expect(nb((await screen.findByText(/less than a usual month/)).textContent)).toBe("200 € less than a usual month by this date");
    expect(nb(screen.getByText(/of purchases/).textContent)).toMatch(/will be debited on the next statement date/);
    expect(screen.queryByText("Balance today")).not.toBeInTheDocument();
    unmount();
    body = { ...month, run_so_far: "500.00" };
    renderApp(<ThisMonth />);
    expect(await screen.findByText("Same as a usual month by this date")).toBeInTheDocument();
    expect(screen.queryByText(/0 € less/)).not.toBeInTheDocument();
  });

  it("keeps the 'marker shows a usual month by this date' hint for the current month only", async () => {
    const { unmount } = renderApp(<ThisMonth />);
    expect(await screen.findByText(/the marker shows a usual month/)).toBeInTheDocument();
    unmount();
    body = { ...month, day: null, usual_to_date: null, deferred: [] };
    renderApp(<ThisMonth />);
    await screen.findByText(/A usual month is/);
    expect(screen.queryByText(/the marker shows/)).not.toBeInTheDocument();
  });
});
