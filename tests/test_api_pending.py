"""Transactions list, review queue and MCP search with card purchases the bank has not debited yet. Synthetic data."""
import pytest

from apihelpers import ctx, world  # noqa: F401
from coach.classify.commands import review_rows
from coach.classify import rules as R, corrections
from coach.classify.normalize import normalize_all
from coach.ingest.pending import pending_key, settle_pending, store_pending
from helpers import add_tx


def raw(amount, day, desc):
    return {"transaction_date": day, "status": "PDNG", "transaction_amount": {"amount": f"{abs(amount):.2f}", "currency": "EUR"},
            "credit_debit_indicator": "DBIT", "remittance_information": [desc]}


def make_pending(con):
    """The deferred account 'fo' (two past statement batches) and two pending purchases: one nothing categorises, one a known merchant."""
    add_tx(con, "fo", "batch1", "2026-09-30", -31.0, "CB BAKERYTOWN FACT 050926", "card")
    add_tx(con, "fo", "batch2", "2026-08-31", -17.0, "CB BAKERYTOWN FACT 050826", "card")
    for m, last in ((8, 31), (9, 30)):                      # full batches: `fo` also holds immediate-debit lines
        for n in (6, 7):
            add_tx(con, "fo", f"batch{m}-{n}", f"2026-{m:02d}-{last}", -2.0 - n, f"CB BAKERYTOWN FACT {n:02d}{m:02d}26", "card")
    a, b = raw(-23.4, "2026-10-02", "ZORBLAX GADGETS"), raw(-9.9, "2026-10-03", "ACME GROCERS")
    store_pending(con, "fo", [a, b], "t")
    con.commit()
    return pending_key("fo", a), pending_key("fo", b)


@pytest.fixture
def pend(ctx):
    with ctx.state.write() as con:
        return make_pending(con)


def listing(ctx, **params):
    r = ctx.get("/transactions", limit=200, **params)
    assert r.status_code == 200, r.text
    return r.json()


def test_list_includes_pending_flagged(ctx, pend):
    items = {i["tx_key"]: i for i in listing(ctx)["items"]}
    p = items[pend[0]]
    assert p["pending"] is True and p["booked_date"] is None and p["date"] == p["purchase_date"] == "2026-10-02"
    assert p["category"] == "other.uncategorized" and "pending" in p["tags"]
    booked = items["batch1"]
    assert booked["pending"] is False and booked["booked_date"] == "2026-09-30" and booked["purchase_date"] == "2026-09-05"
    assert booked["date"] == "2026-09-05"


def test_list_filters_on_purchase_date(ctx, pend):
    # booked on 30 September, bought on 5 September: it belongs to the September window, not to the October one
    sept = {i["tx_key"] for i in listing(ctx, date_from="2026-09-01", date_to="2026-09-30")["items"]}
    octo = {i["tx_key"] for i in listing(ctx, date_from="2026-10-01", date_to="2026-10-31")["items"]}
    assert "batch1" in sept and "batch1" not in octo
    assert pend[0] in octo and pend[0] not in sept
    early = {i["tx_key"] for i in listing(ctx, date_from="2026-09-02", date_to="2026-09-10")["items"]}
    late = {i["tx_key"] for i in listing(ctx, date_from="2026-09-25", date_to="2026-09-30")["items"]}
    assert "batch1" in early and "batch1" not in late                   # bought on the 5th, debited on the 30th
    tot = listing(ctx, date_from="2026-10-01", date_to="2026-10-31", q="zorblax")["totals"]
    assert tot["count"] == 1 and tot["outflow"] == "-23.40"


def test_booking_basis_matches_the_cash_flow_and_totals_say_what_is_pending(ctx, pend):
    octo = {"date_from": "2026-10-01", "date_to": "2026-10-31"}
    tot = listing(ctx, **octo)["totals"]
    assert tot["pending_count"] == 2 and tot["pending_sum"] == "-33.30"
    sept = {"date_from": "2026-09-01", "date_to": "2026-09-30", "date_basis": "booking"}
    booked = listing(ctx, **sept)
    item = next(i for i in booked["items"] if i["tx_key"] == "batch1")
    assert item["date"] == "2026-09-30" and booked["totals"]["pending_count"] == 0
    assert "batch1" in {i["tx_key"] for i in listing(ctx, **{**sept, "date_from": "2026-09-25"})["items"]}
    assert not {i["tx_key"] for i in listing(ctx, date_basis="booking")["items"]} & set(pend)
    months = {m["month"]: m for m in ctx.get("/analytics/cashflow", months=3).json()["household"]["months"]}
    assert booked["totals"]["spending"] == months["2026-09"]["spending"]             # the bar that was clicked
    assert ctx.get("/transactions", date_basis="nope").status_code == 422


def test_export_has_no_pending(ctx, pend):
    r = ctx.client.get("/api/v1/transactions/export.csv")
    assert r.status_code == 200
    assert "ZORBLAX" not in r.text and "-23.40" not in r.text and "-9.90" not in r.text
    line = next(l for l in r.text.splitlines() if "FACT 050926" in l)
    assert line.startswith("2026-09-30,")                              # booked lines, on the booking date


def test_category_fix_on_pending_row(ctx, pend):
    key = pend[0]
    body = {"tx_key": key, "category": "shopping.electronics", "scope": "transaction"}
    pv = ctx.post("/transactions/category", body, dry_run=True).json()
    assert pv["changed"] is True and pv["affected"]["count"] == 1
    assert ctx.sql("SELECT COUNT(*) FROM tx_overrides WHERE tx_key=?", key) == [(0,)]
    assert ctx.post("/transactions/category", body).status_code == 200
    item = next(i for i in listing(ctx)["items"] if i["tx_key"] == key)
    assert item["category"] == "shopping.electronics" and item["overridden"] and item["pending"]
    # the explanation works on a pending key too
    d = ctx.get("/transactions/detail", tx_key=key).json()
    assert d["final"]["category"] == "shopping.electronics" and d["item"]["pending"] is True


def test_category_fix_on_pending_row_by_merchant(ctx, pend):
    key = pend[0]
    body = {"tx_key": key, "category": "shopping.electronics", "scope": "merchant"}
    pv = ctx.post("/transactions/category", body, dry_run=True)
    assert pv.status_code == 200, pv.text
    assert pv.json()["changed"] is True and pv.json()["affected"]["count"] == 1
    assert ctx.post("/transactions/category", body).status_code == 200
    item = next(i for i in listing(ctx)["items"] if i["tx_key"] == key)
    assert item["category"] == "shopping.electronics"


def test_category_fix_on_pending_row_by_memory_annotation(ctx, pend):
    key = pend[0]
    body = {"tx_key": key, "category": "shopping.electronics", "scope": "memory", "match": "transaction"}
    pv = ctx.post("/transactions/category", body, dry_run=True)
    assert pv.status_code == 200, pv.text
    assert pv.json()["affected"]["count"] == 1 and not pv.json()["affected"]["warnings"]
    assert ctx.post("/transactions/category", body).status_code == 200
    item = next(i for i in listing(ctx)["items"] if i["tx_key"] == key)
    assert item["category"] == "shopping.electronics"
    by_merchant = {"tx_key": key, "category": "shopping.clothing", "scope": "memory", "match": "merchant"}
    assert ctx.post("/transactions/category", by_merchant, dry_run=True).status_code == 200


def test_review_queue_has_uncategorized_pending(ctx, pend):
    with ctx.state.read() as con:
        rows = review_rows(con, ctx.cfg, 0.7, 10**9)
    keys = [r["key"] for r in rows]
    assert "ZORBLAX GADGETS" in keys
    row = rows[keys.index("ZORBLAX GADGETS")]
    assert row["n"] == 1 and row["total"] == -23.4 and row["reason"] == "uncategorized"
    assert set(row) == set(rows[0])                                   # the shape of every row
    assert "ACME GROCERS" not in keys                                 # categorised by its user label
    assert rows[-1]["key"] == "ZORBLAX GADGETS"                       # appended after the booked rows


def book_and_settle(ctx, desc="CB ZORBLAX GADGETS FACT 021026"):
    """The bank books the purchase under its batch-line wording, then the sync settles the pending row onto it."""
    with ctx.state.write() as con:
        add_tx(con, "fo", "booked1", "2026-10-30", -23.4, desc, "card")
        con.execute("UPDATE transactions SET first_seen='z' WHERE tx_key='booked1'")
        normalize_all(con)
        assert settle_pending(con, "fo", set(), ctx.cfg.memory_dir)["booked"] == 1
        con.commit()
        rows = [r for r in R.categorised(con, annotations=R.load_annotations(ctx.cfg.memory_dir), memory_dir=ctx.cfg.memory_dir)
                if r["tx_key"] == "booked1"]
    assert len(rows) == 1
    return rows[0]


def test_merchant_fix_on_pending_row_follows_it_to_the_booked_line(ctx, pend):
    body = {"tx_key": pend[0], "category": "shopping.electronics", "scope": "merchant"}
    assert ctx.post("/transactions/category", body).status_code == 200
    assert book_and_settle(ctx)["category"] == "shopping.electronics"


def test_memory_merchant_fix_on_pending_row_follows_it_to_the_booked_line(ctx, pend):
    body = {"tx_key": pend[0], "category": "shopping.electronics", "scope": "memory", "match": "merchant"}
    assert ctx.post("/transactions/category", body).status_code == 200
    assert book_and_settle(ctx)["category"] == "shopping.electronics"


def test_settling_never_overwrites_a_label_of_the_booked_key(ctx, pend):
    body = {"tx_key": pend[0], "category": "shopping.electronics", "scope": "merchant"}
    assert ctx.post("/transactions/category", body).status_code == 200
    with ctx.state.write() as con:
        corrections.correct_merchant(con, "ZORBLAX GADGETS FACT", "shopping.clothing", exact=True, listed=True)
    assert book_and_settle(ctx)["category"] == "shopping.clothing"


def test_review_correct_a_pending_only_merchant(ctx, pend):
    """A merchant of the queue that only card purchases not debited yet carry can be corrected from the Review page."""
    r = ctx.get("/review", limit=200)
    assert r.status_code == 200, r.text
    assert "ZORBLAX GADGETS" in [i["key"] for i in r.json()["items"]]
    assert ctx.sql("SELECT COUNT(*) FROM tx_enriched WHERE merchant_key='ZORBLAX GADGETS'") == [(0,)]
    r = ctx.post("/review/correct", {"key": "ZORBLAX GADGETS", "category": "shopping.electronics"})
    assert r.status_code == 200, r.text
    assert r.json()["merchants"] == ["ZORBLAX GADGETS"]
    item = next(i for i in listing(ctx)["items"] if i["tx_key"] == pend[0])
    assert item["category"] == "shopping.electronics" and item["pending"]
    assert "ZORBLAX GADGETS" not in [i["key"] for i in ctx.get("/review", limit=200).json()["items"]]


def test_review_correct_refuses_a_key_outside_the_queue(ctx, pend):
    r = ctx.post("/review/correct", {"key": "NO SUCH MERCHANT", "category": "shopping.electronics"})
    assert r.status_code == 400
