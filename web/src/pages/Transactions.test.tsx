import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderApp } from "@/test/utils";
import Transactions, { ByCategory, TxTable } from "./Transactions";
import { resetCsrfForTests } from "@/lib/api";
import type { TxItem } from "@/api/types";

const tx = (o: Partial<TxItem>): TxItem => ({
  tx_key: "a:ref:1", date: "2026-10-03", amount: "-29.54", category: "shopping.marketplace", source: "llm", tags: [], event: null, entity: "Whatnot",
  merchant: "Whatnot", description: "CARTE WHATNOT", account: "a", account_label: "Main", owner: "joint", purpose: "main", type: "card", split: false,
  overridden: false, transfer_linked: false, ...o,
});

describe("TxTable", () => {
  it("groups by day, signs and colours amounts, flags tags and transfers", async () => {
    const open = vi.fn();
    renderApp(<TxTable onOpen={open} items={[tx({}), tx({ tx_key: "b", amount: "1500.00", entity: "Employer", category: "income.salary", date: "2026-10-03" }), tx({ tx_key: "c", date: "2026-10-02", tags: ["one_off"], transfer_linked: true, category: "transfer.internal" })]} />);
    expect(screen.getAllByText(/oct/i).length).toBeGreaterThanOrEqual(2); // one header per day, not per row
    const rows = screen.getAllByRole("button");
    expect(rows).toHaveLength(3);
    expect(within(rows[0]).getByText(/29,54/).className).toMatch(/text-neg/);
    expect(within(rows[1]).getByText(/\+1\s?500,00/).className).toMatch(/text-pos/);
    expect(within(rows[2]).getByText("one_off")).toBeInTheDocument();
    expect(within(rows[2]).getByText("transfer")).toBeInTheDocument();
    await userEvent.click(rows[0]);
    expect(open).toHaveBeenCalledWith("a:ref:1");
  });
});

describe("TxTable deferred cards", () => {
  it("shows a to-be-debited badge for a pending purchase and the debit date of a booked one", () => {
    renderApp(<TxTable onOpen={vi.fn()} items={[
      tx({ tx_key: "p", entity: "Shop P", date: "2026-10-05", purchase_date: "2026-10-05", booked_date: null, pending: true }),
      tx({ tx_key: "b", entity: "Shop B", date: "2026-09-20", purchase_date: "2026-09-20", booked_date: "2026-10-02", pending: false }),
      tx({ tx_key: "s", entity: "Shop S", date: "2026-10-01", purchase_date: "2026-10-01", booked_date: "2026-10-01", pending: false }),
    ]} />);
    const rows = screen.getAllByRole("button");
    expect(within(rows[0]).getByText("to be debited")).toBeInTheDocument();
    expect(within(rows[1]).queryByText("to be debited")).not.toBeInTheDocument();
    expect(within(rows[1]).getByText(/debited on 2 oct/i)).toBeInTheDocument();
    expect(within(rows[2]).queryByText(/debited on/i)).not.toBeInTheDocument();    // debited the day it was bought: nothing to add
    expect(screen.getByText(/20 sept/i)).toBeInTheDocument();    // the day header is the purchase date
  });
});

describe("Transactions page", () => {
  let urls: string[];
  let pendingCount = 0;
  beforeEach(() => {
    resetCsrfForTests();
    urls = [];
    pendingCount = 0;
    vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} unobserve() {} });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      urls.push(url);
      const body = url.includes("/transactions")
        ? { items: [tx({})], totals: { count: 1, sum: "-29.54", income: "0.00", outflow: "-29.54", spending: "12.00", by_category: [{ category: "shopping.marketplace", count: 1, sum: "-29.54" }], pending_count: pendingCount, pending_sum: "-12.50" }, limit: 60, offset: 0, total: 1, next_offset: null }
        : url.includes("/meta/filters") ? { accounts: [], owners: [], members: [], purposes: [], tags: [], sources: [], events: [], groups: [], today: "2026-10-04" }
        : url.includes("/meta/taxonomy") ? { groups: [] } : {};
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("says how much of the totals is not debited yet, and nothing when all is booked", async () => {
    const { unmount } = renderApp(<Transactions />, "/transactions");
    await screen.findByText("Whatnot");
    expect(screen.queryByText(/not debited yet/)).not.toBeInTheDocument();
    unmount();
    pendingCount = 2;
    renderApp(<Transactions />, "/transactions");
    expect(await screen.findByText(/Includes 2 purchases not debited yet \(-12,50.€\), left out of the CSV export/)).toBeInTheDocument();
  });

  it("opened from a cash-flow month, asks for booking dates, says so and switches back", async () => {
    renderApp(<Transactions />, "/transactions?date_from=2026-09-01&date_to=2026-09-30&date_basis=booking");
    expect(await screen.findByText(/By booking date, as the cash flow counts them/)).toBeInTheDocument();
    const last = () => new URL(urls.filter((u) => u.startsWith("/api/v1/transactions?")).at(-1)!, "http://x").searchParams;
    expect(last().get("date_basis")).toBe("booking");
    await userEvent.click(screen.getByRole("button", { name: "Show by purchase date" }));
    await waitFor(() => expect(last().get("date_basis")).toBeNull());
    expect(last().get("date_from")).toBe("2026-09-01");
  });

  it("shows the totals of the filtered set and passes the filters from the URL to the API", async () => {
    renderApp(<Transactions />, "/transactions?category=food.groceries&date_from=2026-01-01&tag=one_off");
    await screen.findByText("Whatnot");
    expect(screen.getByText("Matching").parentElement).toHaveTextContent("1");
    expect(screen.getByText("Spent").parentElement).toHaveTextContent(/12,00/);
    const call = urls.find((u) => u.startsWith("/api/v1/transactions?"))!;
    const p = new URL(call, "http://x").searchParams;
    expect(p.get("category")).toBe("food.groceries");
    expect(p.get("date_from")).toBe("2026-01-01");
    expect(p.get("tag")).toBe("one_off");
    expect(p.get("limit")).toBe("60");
    expect(screen.getByRole("button", { name: /export csv/i })).toBeEnabled();
  });

  it("hides internal transfers unless the URL asks for them", async () => {
    const sent = () => new URL(urls.filter((u) => u.startsWith("/api/v1/transactions?")).at(-1)!, "http://x").searchParams.get("exclude_transfers");
    const first = renderApp(<Transactions />, "/transactions");
    await screen.findByText("Whatnot");
    expect(sent()).toBe("true");
    first.unmount();
    urls.length = 0;
    renderApp(<Transactions />, "/transactions?exclude_transfers=false");
    await screen.findByText("Whatnot");
    expect(sent()).toBe("false");
  });

  it("searches after a pause and sends the text", async () => {
    renderApp(<Transactions />, "/transactions");
    await screen.findByText("Whatnot");
    await userEvent.type(screen.getByRole("searchbox", { name: /search transactions/i }), "what");
    await waitFor(() => expect(urls.some((u) => u.includes("q=what"))).toBe(true), { timeout: 2000 });
  });
});

describe("ByCategory", () => {
  it("ranks spending first, puts money in apart, and filters the list on a click", async () => {
    const pick = vi.fn();
    renderApp(<ByCategory onPick={pick} rows={[
      { category: "food.groceries", count: 12, sum: "-420.50" },
      { category: "housing.energy", count: 2, sum: "-80.00" },
      { category: "income.salary", count: 1, sum: "3200.00" },
    ]} />);
    const spend = screen.getByRole("list", { name: "Spending" });
    const rows = within(spend).getAllByRole("button");
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText(/420,50/)).toBeInTheDocument();
    expect(within(rows[0]).getByText(/12/)).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Money in" })).getByText(/3\s?200,00/)).toBeInTheDocument();
    await userEvent.click(rows[1]);
    expect(pick).toHaveBeenCalledWith("housing.energy");
  });
});
