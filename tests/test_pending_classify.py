"""Pending card purchases: classified in memory with the normal chain, loaded apart from booked lines. Synthetic data."""
import datetime as dt

import pytest

from coach.analytics.dataset import load_dataset
from coach.classify.corrections import CorrectionError, set_override, tx_exists
from coach.classify.normalize import normalize_all
from coach.classify.pending import categorised_pending
from coach.db import connect
from coach.ingest.pending import pending_key, store_pending

TODAY = dt.date(2026, 11, 8)


@pytest.fixture
def con(cfg):
    c = connect(cfg, insecure=True, create=True)
    c.execute("INSERT INTO sessions(session_id, aspsp_name, aspsp_country, valid_until, created_at, raw) "
              "VALUES ('s1','Test Bank','FR','2099-01-01','t','{}')")
    for uid in ("acc1", "acc2"):
        c.execute("INSERT INTO accounts(uid, session_id, name, iban, currency, cash_account_type, raw) "
                  "VALUES (?,'s1',?,?,'EUR','CACC','{}')", (uid, uid.upper(), "FR76" + uid))
    c.commit()
    return c


def booked(con, key, day, amount, desc, uid="acc1"):
    con.execute("INSERT INTO transactions(tx_key, account_uid, booking_date, amount, currency, description, "
                "first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?)", (key, uid, day, amount, "EUR", desc, "t", "t"))


def raw(amount=-4.5, day="2026-11-03", desc="SHOPNAME"):
    return {"transaction_date": day, "status": "PDNG", "transaction_amount": {"amount": f"{abs(amount):.2f}",
            "currency": "EUR"}, "credit_debit_indicator": "DBIT", "remittance_information": [desc]}


def ds_of(con, **kw):
    normalize_all(con)
    return load_dataset(con, None, **kw)


def make_deferred(con, uid="acc1"):
    """Two batch lines (booked 20+ days after their purchase date): the account is a deferred-debit one."""
    booked(con, f"{uid}:b1", "2026-09-30", -10.0, "CB OLDPLACE FACT 050926", uid)
    booked(con, f"{uid}:b2", "2026-10-30", -12.0, "CB OTHERPLACE FACT 051026", uid)


def pend(con, uid="acc1", **kw):
    r = raw(**kw)
    store_pending(con, uid, [r], "t")
    con.commit()
    return pending_key(uid, r)


def cat_of(con, key, booked_txs=()):
    rows = [r for r in categorised_pending(con, annotations=[], booked=booked_txs) if r["tx_key"] == key]
    assert len(rows) == 1
    return rows[0]


def test_pending_uses_override_first(con):
    pk = pend(con)
    set_override(con, pk, "food.restaurants")
    r = cat_of(con, pk)
    assert (r["category"], r["source"]) == ("food.restaurants", "override")
    assert "pending" in r["tags"]
    assert con.execute("SELECT COUNT(*) FROM tx_enriched").fetchone()[0] == 0


def test_pending_never_borrows_the_category_of_another_merchant_with_the_same_first_word(con):
    make_deferred(con)
    booked(con, "acc1:b3", "2026-10-30", -20.0, "CB WALLETCO BAKERY FACT 101026")
    con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES ('acc1:b3','food.groceries')")
    con.commit()
    pend(con, desc="WALLETCO GARAGE")
    assert [t.category for t in ds_of(con, today=TODAY, annotations=[]).pending] == ["other.uncategorized"]


def test_a_database_without_the_pending_table_reads_as_no_pending_purchase(con, cfg):
    """`[db] auto_migrate = false` with migration 0028 still to run."""
    from coach.classify.commands import review_rows
    from coach.classify.pending import parsed_pending
    make_deferred(con)
    con.execute("DROP TABLE pending_card_purchases")
    con.commit()
    ds = ds_of(con, today=TODAY, annotations=[])
    assert ds.deferred_accounts() and ds.pending == [] and len(ds.txs) == 2
    assert review_rows(con, cfg, 0.7, 10) is not None
    assert categorised_pending(con, annotations=[]) == [] and parsed_pending(con, "pnd_x") is None
    assert tx_exists(con, "acc1:b1") and not tx_exists(con, "pnd_x")


def test_pending_takes_the_category_of_its_merchants_booked_purchases(con):
    make_deferred(con)
    booked(con, "acc1:b3", "2026-10-30", -20.0, "CB SHOPNAME FACT 101026")
    con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES ('acc1:b3','food.groceries')")
    con.commit()
    pk = pend(con)
    ds = ds_of(con, today=TODAY, annotations=[])
    assert [t.category for t in ds.txs if t.key == "acc1:b3"] == ["food.groceries"]
    r = cat_of(con, pk, ds.txs)
    assert r["category"] == "food.groceries"
    assert [t.category for t in ds.pending] == ["food.groceries"]


def test_pending_unknown_merchant_is_uncategorized(con):
    make_deferred(con)
    pk = pend(con, desc="ZZQQ UNKNOWN")
    r = cat_of(con, pk)
    assert (r["category"], r["source"]) == ("other.uncategorized", "none")


def test_pending_only_on_deferred_accounts(con):
    make_deferred(con, "acc1")
    booked(con, "acc2:b1", "2026-10-30", -10.0, "CB X FACT 291026", "acc2")     # immediate debit: 1 day lag
    pend(con, "acc1")
    pend(con, "acc2")
    ds = ds_of(con, today=TODAY, annotations=[])
    assert ds.deferred_accounts().keys() == {"acc1"}
    assert [t.account for t in ds.pending] == ["acc1"]


def test_pending_twin_of_booked_line_is_dropped(con):
    make_deferred(con)
    pend(con, amount=-4.5, day="2026-11-03")
    pend(con, amount=-7.0, day="2026-11-04", desc="OTHERSHOP")
    # the bank booked the first one (purchase date one day off) but the pending row is still stored
    booked(con, "acc1:b3", "2026-11-07", -4.5, "CB SHOPNAME FACT 021126")
    ds = ds_of(con, today=TODAY, annotations=[])
    assert [t.amount_c for t in ds.pending] == [-700]


def test_pending_not_in_ds_txs(con):
    make_deferred(con)
    pk = pend(con)
    ds = ds_of(con, today=TODAY, annotations=[])
    assert [t.key for t in ds.pending] == [pk]
    assert pk not in {t.key for t in ds.txs}
    t = ds.pending[0]
    assert t.is_pending and t.date == dt.date(2026, 11, 3) and t.amount_c == -450


def test_set_override_accepts_pending_key(con):
    pk = pend(con)
    assert tx_exists(con, pk) and not tx_exists(con, "pnd_nope")
    set_override(con, pk, "food.groceries")
    assert con.execute("SELECT category FROM tx_overrides WHERE tx_key=?", (pk,)).fetchone() == ("food.groceries",)
    with pytest.raises(CorrectionError):
        set_override(con, "pnd_nope", "food.groceries")


def test_pending_in_another_currency_is_left_out_like_booked_ones(con):
    make_deferred(con)
    pk = pend(con)
    con.execute("UPDATE pending_card_purchases SET currency='USD' WHERE tx_key=?", (pk,))
    con.commit()
    ds = ds_of(con, today=TODAY, annotations=[])
    assert ds.pending == [] and pk in ds.foreign


def test_pending_twin_guard_is_one_to_one(con):
    make_deferred(con)
    a = pend(con, amount=-4.5, day="2026-11-03", desc="SHOPNAME A")
    b = pend(con, amount=-4.5, day="2026-11-03", desc="SHOPNAME B")
    booked(con, "acc1:b3", "2026-11-07", -4.5, "CB SHOPNAME FACT 031126")
    ds = ds_of(con, today=TODAY, annotations=[])
    assert len(ds.pending) == 1 and ds.pending[0].key in (a, b)
    booked(con, "acc1:b4", "2026-11-07", -4.5, "CB SHOPNAME FACT 031126")
    assert ds_of(con, today=TODAY, annotations=[]).pending == []


def test_pending_chain_order_override_then_rule_then_history(con):
    make_deferred(con)
    booked(con, "acc1:b3", "2026-10-30", -20.0, "CB NETFLIX FACT 101026")
    con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES ('acc1:b3','food.groceries')")   # history says A
    con.commit()
    pk = pend(con, desc="NETFLIX")
    ds = ds_of(con, today=TODAY, annotations=[])
    r = cat_of(con, pk, ds.txs)                                       # a built-in merchant rule says B: it beats history
    assert (r["category"], r["source"]) == ("subscriptions.video_streaming", "rule")
    set_override(con, pk, "food.restaurants")                         # override says C: it beats the rule
    assert cat_of(con, pk, ds.txs)["category"] == "food.restaurants"
    con.execute("DELETE FROM tx_overrides WHERE tx_key=?", (pk,))
    assert cat_of(con, pk, ds.txs)["category"] == "subscriptions.video_streaming"
