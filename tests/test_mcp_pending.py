"""MCP transactions_search / explain_transaction with card purchases the bank has not debited yet. Synthetic data."""
from helpers import add_tx
from coach.ingest.pending import store_pending
from mcphelpers import payload, session, world  # noqa: F401


def raw(amount, day, desc):
    return {"transaction_date": day, "status": "PDNG", "transaction_amount": {"amount": f"{abs(amount):.2f}", "currency": "EUR"},
            "credit_debit_indicator": "DBIT", "remittance_information": [desc]}


def add_batches(con):
    """Two full statement batches: `fo` also holds immediate-debit lines, so single late lines would not make it a deferred card."""
    add_tx(con, "fo", "batch1", "2026-09-30", -31.0, "CB BAKERYTOWN FACT 050926", "card")
    add_tx(con, "fo", "batch2", "2026-08-31", -17.0, "CB BAKERYTOWN FACT 050826", "card")
    for m, last in ((8, 31), (9, 30)):
        for n in (6, 7):
            add_tx(con, "fo", f"batch{m}-{n}", f"2026-{m:02d}-{last}", -2.0 - n, f"CB BAKERYTOWN FACT {n:02d}{m:02d}26", "card")


def test_mcp_transactions_search_marks_pending_and_redacts(session):
    con = session.con
    add_batches(con)
    store_pending(con, "fo", [raw(-23.4, "2026-10-02", "ZORBLAX GADGETS"), raw(-9.9, "2026-10-03", "ACME GROCERS")], "t")
    con.commit()
    out = payload(session.call("transactions_search", {"date_from": "2026-10-01", "limit": 50}))
    pending = [t for t in out["transactions"] if t.get("pending")]
    assert len(pending) == 2 and all(t["ref"].startswith("h_") for t in pending)
    assert all("pending" not in t for t in out["transactions"] if t not in pending)
    assert "tx_key" not in str(out) and "pend-" not in str(out)
    ex = payload(session.call("explain_transaction", {"tx_ref": pending[0]["ref"]}))
    assert ex["pending"] is True


def test_search_and_explain_agree_on_the_purchase_date(session):
    con = session.con
    add_batches(con)
    store_pending(con, "fo", [raw(-23.4, "2026-10-02", "ZORBLAX GADGETS")], "t")
    con.commit()
    out = payload(session.call("transactions_search", {"date_from": "2026-09-01", "date_to": "2026-09-30"}))
    assert out["dates"].startswith("Spending uses the purchase date")
    row = next(t for t in out["transactions"] if t["amount"] == "-31.00")
    assert (row["date"], row["purchase_date"], row["booked_date"]) == ("2026-09-05", "2026-09-05", "2026-09-30")
    ex = payload(session.call("explain_transaction", {"tx_ref": row["ref"]}))
    assert (ex["date"], ex["purchase_date"], ex["booked_date"]) == ("2026-09-05", "2026-09-05", "2026-09-30")
    assert ex["dates"] == out["dates"]
    pend = next(t for t in payload(session.call("transactions_search", {"date_from": "2026-10-01"}))["transactions"]
                if t.get("pending"))
    assert pend["booked_date"] is None and pend["date"] == "2026-10-02"
    ex = payload(session.call("explain_transaction", {"tx_ref": pend["ref"]}))
    assert ex["booked_date"] is None and ex["date"] == ex["purchase_date"] == "2026-10-02"


def test_spending_tools_say_which_date_they_use(session):
    from coach.mcp.tools import SPENDING_DATES
    add_tx(session.con, "fo", "batch1", "2026-09-30", -31.0, "CB BAKERYTOWN FACT 050926", "card")
    session.con.commit()
    for name, args in (("category_averages", {}), ("budget_status", {}), ("monthly_review", {}), ("anomalies", {}),
                       ("explain_spike", {"category": "food"}), ("year_review", {})):
        r = session.call(name, args)
        assert r.ok, (name, r.text)
        assert payload(r)["dates"] == SPENDING_DATES, name
    assert "dates" not in payload(session.call("cashflow", {}))                      # booking date: no such note
