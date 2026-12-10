import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderApp } from "@/test/utils";
import Memory, { RejectDialog } from "./Memory";
import { resetCsrfForTests } from "@/lib/api";
import { setLanguage } from "@/i18n";
import type { Proposal } from "@/api/types";

const proposal: Proposal = {
  id: "p-20261004-ab12cd", accept_command: "uv run coach memory accept p-20261004-ab12cd", status: "pending", created: "2026-10-04T10:00:00", file: "budgets.yaml",
  reason: "Add a restaurant budget", source: "coach-llm", sealed: true, applicable: true, error: null, diff: "+budgets:\n+  - id: b", changes: [], suspicious_paths: [], stale: false,
};
let listed: Proposal = proposal;

const questions = [
  { id: "q-fill-1", status: "open", topic: "Liabilities", topic_code: "liabilities", origin: "generated", evidence: {},
    question: "The outstanding capital of home-loan dates from 2026-01-15: what is it now?",
    question_msg: { code: "question.outstandingStale", params: { id: "home-loan", as_of_date: "2026-01-15" }, text: "The outstanding capital of home-loan dates from 2026-01-15: what is it now?" } },
  { id: "q-custom-1", status: "open", topic: "Cars", origin: "coach", evidence: {}, question: "Is the car insured by the employer?" },
  { id: "q-merchant-1", status: "open", topic: "Categorization", topic_code: "categorization", origin: "generated", evidence: { payments: 9 },
    suggested_target: { file: "categorization.yaml" }, question: "What is GARDEN SHOP & CO? 9 payments",
    question_msg: { code: "question.merchant", params: { merchant: "GARDEN SHOP & CO", count: 9 }, text: "What is GARDEN SHOP & CO? 9 payments" } },
  { id: "q-people-1", status: "open", topic: "Categorization", topic_code: "categorization", origin: "generated", evidence: { counterparties: 3 },
    suggested_target: { file: "categorization.yaml" }, question: "3 counterparties may be people",
    question_msg: { code: "question.peopleHeldBack", params: { count: 3 }, text: "3 counterparties may be people" } },
];
let calls: { url: string; init?: RequestInit }[];
beforeEach(() => {
  resetCsrfForTests();
  calls = [];
  listed = proposal;
  vi.stubGlobal("clipboard", undefined);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    let body: unknown = {};
    if (url.endsWith("/session")) body = { csrf_token: "tok" };
    else if (url.startsWith("/api/v1/proposals?")) body = { proposals: [listed] };
    else if (url.startsWith("/api/v1/questions?")) body = { questions: questions, counts: { open: 2, answered: 0, dismissed: 0 } };
    else if (url.startsWith("/api/v1/memory/overview")) body = { files: [], history_enabled: true, counts: { open_questions: 0 }, check: { errors: 0, warnings: 0, info: 0, by_code: {} } };
    else if (url.startsWith("/api/v1/memory/history?")) body = { enabled: true, changes: [{ id: "9f8e7d6", date: "2026-10-04T10:00:00", subject: "coach: set-budget", files: ["budgets.yaml"], reason: null, source: "ui" }] };
    else if (url.includes("/diff")) body = { id: "9f8e7d6", diff: "+x", revert_command: "uv run coach memory revert 9f8e7d6" };
    else if (url.includes("/accept")) body = { id: proposal.id, status: "accepted", change_id: "abc1234" };
    else if (url.includes("/reject")) body = { id: proposal.id, status: "rejected" };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
});
afterEach(() => vi.unstubAllGlobals());

const acceptCall = () => calls.find((c) => c.url === `/api/v1/proposals/${proposal.id}/accept`);

describe("proposals", () => {
  it("accepts from the page with the CSRF token, after showing the diff", async () => {
    renderApp(<Memory />, "/memory?tab=proposals");
    expect(await screen.findByText("Add a restaurant budget")).toBeInTheDocument();
    expect(screen.getByText(/- id: b/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^accept$/i }));
    await waitFor(() => expect(acceptCall()).toBeTruthy());
    expect((acceptCall()!.init!.headers as Record<string, string>)["X-CSRF-Token"]).toBe("tok");
    expect(JSON.parse(acceptCall()!.init!.body as string)).toEqual({ confirm_fields: [], force: false });
  });

  it("keeps Accept locked until each instruction-like field is ticked", async () => {
    listed = { ...proposal, suspicious_paths: ["budgets"] };
    renderApp(<Memory />, "/memory?tab=proposals");
    const btn = await screen.findByRole("button", { name: /^accept$/i });
    expect(btn).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /budgets/ }));
    expect(btn).toBeEnabled();
    await userEvent.click(btn);
    await waitFor(() => expect(acceptCall()).toBeTruthy());
    expect(JSON.parse(acceptCall()!.init!.body as string)).toEqual({ confirm_fields: ["budgets"], force: false });
  });

  it("keeps Accept locked on a file that changed since, until that is ticked", async () => {
    listed = { ...proposal, stale: true };
    renderApp(<Memory />, "/memory?tab=proposals");
    const btn = await screen.findByRole("button", { name: /^accept$/i });
    expect(btn).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /changed since/i }));
    await userEvent.click(btn);
    await waitFor(() => expect(acceptCall()).toBeTruthy());
    expect(JSON.parse(acceptCall()!.init!.body as string)).toEqual({ confirm_fields: [], force: true });
  });

  it("cannot accept a proposal modified after creation", async () => {
    listed = { ...proposal, sealed: false };
    renderApp(<Memory />, "/memory?tab=proposals");
    expect(await screen.findByRole("button", { name: /^accept$/i })).toBeDisabled();
  });

  it("rejecting asks for confirmation first, then posts the rejection with the CSRF token", async () => {
    renderApp(<Memory />, "/memory?tab=proposals");
    await userEvent.click(await screen.findByRole("button", { name: /reject…/i }));
    const dialog = await screen.findByRole("dialog", { name: /reject this proposal/i });
    expect(calls.filter((c) => c.url.includes("/reject"))).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(calls.some((c) => c.url === `/api/v1/proposals/${proposal.id}/reject`)).toBe(true));
    const post = calls.find((c) => c.url.includes("/reject"))!;
    expect((post.init!.headers as Record<string, string>)["X-CSRF-Token"]).toBe("tok");
  });

  it("the reject dialog can be cancelled without any request", async () => {
    const onClose = vi.fn();
    renderApp(<RejectDialog p={proposal} onClose={onClose} />);
    await userEvent.click(screen.getByRole("button", { name: "Keep it" }));
    expect(onClose).toHaveBeenCalled();
    expect(calls.some((c) => c.init?.method === "POST")).toBe(false);
  });
});

describe("history is read-only in the page", () => {
  it("offers the revert command, not a revert button", async () => {
    renderApp(<Memory />, "/memory?tab=history");
    expect(await screen.findByText("set-budget")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^revert/i })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "View" }));
    expect(await screen.findByText("uv run coach memory revert 9f8e7d6")).toBeInTheDocument();
    expect(calls.some((c) => c.init?.method === "POST")).toBe(false);
  });
});

describe("in another language", () => {
  it("translates the page frame but keeps the command and the server's text as they are", async () => {
    await setLanguage("it");
    renderApp(<Memory />, "/memory?tab=proposals");
    expect(await screen.findByText("Add a restaurant budget")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Memoria" })).toBeInTheDocument();
    expect(screen.getByText("Proposte")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Accetta" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Rifiuta…" })).toBeInTheDocument();
  });
});

describe("open questions", () => {
  it("translates a generated question and its topic, and keeps a proposed question's own words", async () => {
    await setLanguage("fr", { persist: false });
    renderApp(<Memory />, "/memory?tab=questions");
    expect(await screen.findByText(/Le capital restant dû de home-loan date du 15 janv\. 2026/)).toBeInTheDocument();
    expect(screen.getByText("Emprunts")).toBeInTheDocument();
    expect(screen.getByText("Is the car insured by the employer?")).toBeInTheDocument();
    expect(screen.getByText("Cars")).toBeInTheDocument();
    await setLanguage("en", { persist: false });
  });

  it("opens the transactions of the merchant a question is about", async () => {
    renderApp(<Memory />, "/memory?tab=questions");
    expect(await screen.findByText(/GARDEN SHOP & CO/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Open transactions" });
    expect(link).toHaveAttribute("href", "/transactions?merchant=GARDEN+SHOP+%26+CO");
  });

  it("sends the people question to the review list of those counterparties", async () => {
    renderApp(<Memory />, "/memory?tab=questions");
    expect(await screen.findByText(/3 counterparties may be people/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review these counterparties" })).toHaveAttribute("href", "/review?people=1");
  });
});
