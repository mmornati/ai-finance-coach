import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderApp } from "@/test/utils";
import Categories from "./Categories";
import { resetCsrfForTests } from "@/lib/api";

const row = (category: string, avg: string, extra = {}) => ({ category, group: category.split(".")[0], monthly_avg: avg, monthly_avg_with_one_offs: avg, n_months: 6, low_confidence: false, lumpy: false, this_month: "0.00", last_month: "0.00", accounts: [], ...extra });
const overview = {
  as_of: "2026-10-04",
  categories: [row("housing.mortgage", "2000.00"), row("housing.energy", "100.00"), row("food.groceries", "500.00", { this_month: "300.00", usual_to_date: "100.00", pending: "40.00" }), row("housing.energy2", "50.00", { this_month: "20.00", usual_to_date: "19.00", pending: "0.00" })],
  // the group figures are the analytics': deliberately NOT the sum of the leaves (2100 / 500), as in the real data
  groups: [
    { group: "housing", monthly_avg: "2050.50", n_months: 5, low_confidence: false, this_month: "0.00", last_month: "0.00" },
    { group: "food", monthly_avg: "480.00", n_months: 6, low_confidence: false, this_month: "0.00", last_month: "0.00" },
  ],
  day: 8, unavailable: [], household_monthly_avg: "2530.50", household_months: ["2026-05", "2026-06"], coverage: { rule: "", months: [], n_months: 0, accounts: [], skipped_months: [], partial_current_month: null, notes: [] },
};

beforeEach(() => {
  resetCsrfForTests();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.startsWith("/api/v1/categories")) {
      return new Response(JSON.stringify(overview), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.startsWith("/api/v1/meta/taxonomy/categories")) {
      const isDryRun = url.includes("dry_run=true");
      return new Response(JSON.stringify({
        dry_run: isDryRun,
        changed: true,
        diff: "--- taxonomy.yaml\n+++ taxonomy.yaml\n@@ -1,3 +1,4 @@\n+  housing.garden: Garden and lawn maintenance\n",
        change_id: null,
        warnings: [],
        category: "housing.garden",
        description: "Garden and lawn maintenance",
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return new Response(JSON.stringify({}), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const nb = (s: string | null) => (s ?? "").replace(/[  ]/g, " ");

describe("categories page shows the analytics' group figures, never its own sums", () => {
  it("displays each group's usual month from the API, and the household figure as given", async () => {
    renderApp(<Categories />);
    const housing = (await screen.findByRole("link", { name: "Housing" })).closest("section")!;
    expect(nb(housing.textContent)).toContain("2 051 €");            // 2050.50 from the API, not 2 100 (the sum of the leaves)
    expect(nb(housing.textContent)).not.toContain("2 100");
    expect(nb(screen.getByText(/A usual month, whole household/).parentElement!.textContent)).toContain("2 530,50 €");
  });

  it("filtering rows hides rows only: a group's figure does not change with the text filter", async () => {
    renderApp(<Categories />);
    await screen.findByRole("link", { name: "Housing" });
    await userEvent.type(screen.getByRole("searchbox", { name: /filter categories/i }), "energy");
    const housing = screen.getByRole("link", { name: "Housing" }).closest("section")!;
    expect(within(housing).queryByText("Mortgage")).not.toBeInTheDocument();
    expect(within(housing).getByText("Electricity and gas")).toBeInTheDocument();          // the id matches too
    expect(nb(housing.textContent)).toContain("2 051 €");
    expect(screen.queryByRole("link", { name: "Food" })).not.toBeInTheDocument();      // a group with no matching row disappears
  });

  it("opens add category dialog and previews changes via dry_run", async () => {
    renderApp(<Categories />);
    await screen.findByRole("link", { name: "Housing" });
    const addBtn = screen.getByRole("button", { name: /add category/i });
    await userEvent.click(addBtn);

    // Dialog is visible
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /add a category/i })).toBeInTheDocument();

    // Fill leaf and description (group is already defaulting to existing group "housing")
    const leafInput = screen.getByLabelText(/category code/i);
    await userEvent.type(leafInput, "garden");
    const descInput = screen.getByLabelText(/description/i);
    await userEvent.type(descInput, "Garden and lawn maintenance");

    // Diff view should appear with the dry_run preview
    expect(await screen.findByText(/garden and lawn maintenance/i)).toBeInTheDocument();

    // Click submit
    const dialog = screen.getByRole("dialog");
    const submitBtn = within(dialog).getByRole("button", { name: /^add category$/i });
    expect(submitBtn).toBeEnabled();
    await userEvent.click(submitBtn);

    // Dialog closes
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows the usual spending at this day (red when well above) and the part still to be debited", async () => {
    renderApp(<Categories />);
    const food = (await screen.findByRole("link", { name: "Food" })).closest("section")!;
    const usual = within(food).getByText(/usually .* by day 8/i);
    expect(nb(usual.textContent)).toBe("usually 100 € by day 8");
    expect(usual.className).toMatch(/text-neg/);
    expect(nb(within(food).getByText(/not yet debited/).textContent)).toBe("40 € not yet debited");
    const housing = screen.getByRole("link", { name: "Housing" }).closest("section")!;
    const near = within(housing).getByText(/usually 19.* by day 8/i);
    expect(near.className).not.toMatch(/text-neg/);          // 20 against 19 is within 10 % and 5 €
    expect(within(housing).queryByText(/not yet debited/)).not.toBeInTheDocument();
  });

  it("goes red only when more than 10 % AND more than 5 EUR above the usual amount", async () => {
    const cases = [["big.over", "112.00", "100.00"], ["big.within10", "108.00", "100.00"], ["small.over", "26.00", "20.00"], ["small.within5", "24.00", "20.00"]];
    const o = { ...overview, categories: cases.map(([c, now, usual]) => row(c, "100.00", { this_month: now, usual_to_date: usual })), groups: ["big", "small"].map((g) => ({ ...overview.groups[0], group: g })) };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(url.startsWith("/api/v1/categories") ? o : {}), { status: 200, headers: { "Content-Type": "application/json" } })));
    renderApp(<Categories />);
    await screen.findAllByText(/usually .* by day 8/i);
    const red = (usual: string) => screen.getAllByText(/usually .* by day 8/i).filter((e) => nb(e.textContent) === `usually ${usual} € by day 8`).map((e) => /text-neg/.test(e.className));
    expect(red("100")).toEqual([true, false]);   // 112 red; 108 is >5 EUR but under 10 %
    expect(red("20")).toEqual([true, false]);    // 26 red; 24 is >10 % but only 4 EUR above
  });
});
