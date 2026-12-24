from coach.db import connect
from coach.ingest.pending import pending_key, pending_keys, settle_pending, store_pending
from coach.ingest.sync import sync_account
from helpers import FakeClient, eb_tx
import pytest


@pytest.fixture
def con(cfg):
    c = connect(cfg, insecure=True, create=True)
    c.execute("INSERT INTO sessions(session_id, aspsp_name, aspsp_country, valid_until, created_at, raw) "
              "VALUES ('s1','Test Bank','FR','2099-01-01','t','{}')")
    c.execute("INSERT INTO accounts(uid, session_id, name, iban, currency, cash_account_type, raw) "
              "VALUES ('acc1','s1','ACC','FR76','EUR','CACC','{}')")
    c.commit()
    return c


def raw(amount=-4.5, day="2026-10-02", desc="CB COFFEE", debit=True, **extra):
    r = {"transaction_date": day, "status": "PDNG", "transaction_amount": {"amount": f"{abs(amount):.2f}",
         "currency": "EUR"}, "credit_debit_indicator": "DBIT" if debit else "CRDT", "remittance_information": [desc]}
    r.update(extra)
    return r


T0, T1 = "2026-10-03T10:00:00", "2026-10-20T10:00:00"      # the pending row first seen, then its booked line


def booked(con, key, day, amount, desc, seen=T1):
    con.execute("INSERT INTO transactions(tx_key, account_uid, booking_date, amount, currency, description, "
                "first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?)", (key, "acc1", day, amount, "EUR", desc, seen, seen))


def test_pending_key_is_stable_across_syncs(con):
    r = raw()
    assert pending_key("acc1", r) == pending_key("acc1", dict(r))
    assert store_pending(con, "acc1", [r], "t1") == 1
    assert store_pending(con, "acc1", [r], "t2") == 1
    assert con.execute("SELECT COUNT(*), MIN(first_seen), MAX(last_seen) FROM pending_card_purchases"
                       ).fetchone() == (1, "t1", "t2")
    assert pending_key("acc1", raw(transaction_id="T9")) == pending_key("acc1", raw(amount=-9, transaction_id="T9"))


def test_refund_and_dateless_not_stored(con):
    rs = [raw(amount=5, debit=False), raw(day=None)]
    assert store_pending(con, "acc1", rs, T0) == 0
    assert con.execute("SELECT COUNT(*) FROM pending_card_purchases").fetchone()[0] == 0
    assert store_pending(con, "acc1", [raw(day=None, value_date="2026-10-03")], "t") == 1


def test_override_follows_booked_line(con):
    r = raw()
    store_pending(con, "acc1", [r], T0)
    pk = pending_key("acc1", r)
    con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES (?, 'coffee')", (pk,))
    booked(con, "acc1:ref:b1", "2026-10-20", -4.5, "CB COFFEE FACT 021026")
    assert settle_pending(con, "acc1", set()) == {"booked": 1, "dropped": 0, "kept": 0}
    assert con.execute("SELECT tx_key FROM tx_overrides").fetchall() == [("acc1:ref:b1",)]
    assert con.execute("SELECT COUNT(*) FROM pending_card_purchases").fetchone()[0] == 0
    assert con.execute("SELECT new_key FROM tx_key_remap WHERE old_key=?", (pk,)).fetchone() == ("acc1:ref:b1",)


def test_two_identical_purchases_settle_one_to_one(con):
    rs = [raw(), raw()]
    store_pending(con, "acc1", rs, T0)
    keys = pending_keys("acc1", rs)
    assert len(keys) == 2
    for k in keys:
        con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES (?, 'coffee')", (k,))
    booked(con, "acc1:ref:b1", "2026-10-20", -4.5, "CB COFFEE FACT 021026")
    booked(con, "acc1:ref:b2", "2026-10-20", -4.5, "CB COFFEE FACT 021026")
    assert settle_pending(con, "acc1", set()) == {"booked": 2, "dropped": 0, "kept": 0}
    assert sorted(r[0] for r in con.execute("SELECT tx_key FROM tx_overrides")) == ["acc1:ref:b1", "acc1:ref:b2"]
    assert sorted(r[0] for r in con.execute("SELECT new_key FROM tx_key_remap")) == ["acc1:ref:b1", "acc1:ref:b2"]


def test_vanished_unbooked_purchase_dropped_with_its_override(con):
    r = raw()
    store_pending(con, "acc1", [r], T0)
    pk = pending_key("acc1", r)
    con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES (?, 'coffee')", (pk,))
    assert settle_pending(con, "acc1", set()) == {"booked": 0, "dropped": 1, "kept": 0}
    assert con.execute("SELECT COUNT(*) FROM tx_overrides").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM pending_card_purchases").fetchone()[0] == 0


def test_still_listed_unbooked_purchase_is_kept(con):
    r = raw()
    store_pending(con, "acc1", [r], T0)
    booked(con, "acc1:ref:b1", "2026-10-02", -4.5, "CB COFFEE")        # a twin booked line must not attract it
    assert settle_pending(con, "acc1", pending_keys("acc1", [r])) == {"booked": 0, "dropped": 0, "kept": 0}


def test_sync_stores_then_settles(con):
    p = {**eb_tx("p1", "2026-10-03", -7.0, "CB SHOP", status="PDNG"), "transaction_date": "2026-10-02"}
    sync_account(con, FakeClient({"acc1": [{"transactions": [p]}]}), "acc1", False, True, out=lambda *_: None)
    assert con.execute("SELECT COUNT(*) FROM pending_card_purchases").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM pending_transactions").fetchone()[0] == 1
    b = eb_tx("b1", "2026-10-25", -7.0, "CB SHOP FACT 021026")
    sync_account(con, FakeClient({"acc1": [{"transactions": [b]}]}), "acc1", False, True, out=lambda *_: None)
    assert con.execute("SELECT COUNT(*) FROM pending_card_purchases").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM tx_key_remap WHERE reason LIKE 'pending card%'").fetchone()[0] == 1


@pytest.mark.parametrize("label", ["CB TEA", "CB COFFEE", "CB A", "CB B", "CB C"])
def test_identical_pair_one_booked_settles_the_unlisted_and_keeps_the_listed(con, label):
    rs = [raw(desc=label), raw(desc=label)]
    store_pending(con, "acc1", rs, T0)
    k0, k1 = sorted(pending_keys("acc1", rs))
    for k in (k0, k1):
        con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES (?, ?)", (k, k[-4:]))
    booked(con, "acc1:ref:b1", "2026-10-20", -4.5, label + " FACT 021026")
    for listed, gone in ((k0, k1), (k1, k0)):                  # either one may be the one the bank still lists
        con.execute("DELETE FROM tx_overrides WHERE tx_key LIKE 'acc1:%'")
        assert settle_pending(con, "acc1", {listed}) == {"booked": 1, "dropped": 0, "kept": 0}
        assert con.execute("SELECT tx_key FROM pending_card_purchases").fetchall() == [(listed,)]
        assert con.execute("SELECT tx_key FROM tx_overrides WHERE tx_key=?", (listed,)).fetchone()
        con.execute("DELETE FROM transactions"); con.execute("DELETE FROM tx_key_remap")
        con.execute("DELETE FROM pending_card_purchases"); con.execute("DELETE FROM tx_overrides")
        store_pending(con, "acc1", rs, T0)
        for k in (k0, k1):
            con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES (?, 'x')", (k,))
        booked(con, "acc1:ref:b1", "2026-10-20", -4.5, label + " FACT 021026")


def test_pending_never_settles_onto_a_line_first_seen_before_it(con):
    r = raw()
    store_pending(con, "acc1", [r], T1)
    pk = pending_key("acc1", r)
    con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES (?, 'coffee')", (pk,))
    booked(con, "acc1:ref:old", "2026-10-02", -4.5, "CB COFFEE", seen=T0)
    assert settle_pending(con, "acc1", set()) == {"booked": 0, "dropped": 1, "kept": 0}
    assert con.execute("SELECT COUNT(*) FROM tx_overrides").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM tx_key_remap").fetchone()[0] == 0


def test_booked_line_stays_claimed_after_a_pending_key_is_reused(con):
    r = raw()
    store_pending(con, "acc1", [r], T0)
    booked(con, "acc1:ref:b1", "2026-10-02", -4.5, "CB COFFEE")
    assert settle_pending(con, "acc1", set())["booked"] == 1
    store_pending(con, "acc1", [r], T1)                          # the same key comes back for a new purchase
    booked(con, "acc1:ref:b2", "2026-10-03", -4.5, "CB COFFEE")
    assert settle_pending(con, "acc1", set())["booked"] == 1
    assert sorted(r[0] for r in con.execute("SELECT new_key FROM tx_key_remap")) == ["acc1:ref:b1", "acc1:ref:b2"]
    store_pending(con, "acc1", [r], T1)
    assert settle_pending(con, "acc1", set()) == {"booked": 0, "dropped": 1, "kept": 0}   # b1 and b2 are both taken


def test_malformed_date_is_skipped(con):
    assert store_pending(con, "acc1", [raw(day="not-a-date"), raw(day="2026-13-45")], T0) == 0
    assert pending_keys("acc1", [raw(day="not-a-date")]) == set()
    assert store_pending(con, "acc1", [raw(day=20261002), raw(day=["2026-10-02"])], T0) == 0   # not a string


def test_sync_carries_a_memory_merchant_annotation_with_its_own_memory_dir(con, cfg):
    (cfg.memory_dir / "categorization.yaml").write_text(
        "annotations:\n  - id: shop-electronics\n    match: {merchant_key: '^SHOP$'}\n    category: shopping.electronics\n")
    quiet = dict(out=lambda *_: None, memory_dir=cfg.memory_dir)
    p = {**eb_tx("p1", "2026-10-03", -7.0, "CB SHOP", status="PDNG"), "transaction_date": "2026-10-02"}
    sync_account(con, FakeClient({"acc1": [{"transactions": [p]}]}), "acc1", False, True, **quiet)
    b = eb_tx("b1", "2026-10-25", -7.0, "CB SHOP FACT 021026")
    sync_account(con, FakeClient({"acc1": [{"transactions": [b]}]}), "acc1", False, True, **quiet)
    # the booked line's merchant key ("SHOP FACT") is not matched by the annotation: the label carries the decision
    assert con.execute("SELECT category, source FROM merchants WHERE merchant_key='SHOP FACT'").fetchall() == [
        ("shopping.electronics", "user")]



def override_on(con, r, seen=T0):
    store_pending(con, "acc1", [r], seen)
    pk = pending_key("acc1", r)
    con.execute("INSERT INTO tx_overrides(tx_key, category, note) VALUES (?, 'coffee', 'mine')", (pk,))
    return pk


def test_unlisted_row_older_than_the_window_is_kept_with_its_override(con):
    pk = override_on(con, raw(day="2026-10-02"))
    assert settle_pending(con, "acc1", set(), date_from="2026-10-13") == {"booked": 0, "dropped": 0, "kept": 1}
    assert con.execute("SELECT tx_key FROM pending_card_purchases").fetchall() == [(pk,)]
    assert con.execute("SELECT tx_key, note FROM tx_overrides").fetchall() == [(pk, "mine")]


def test_unlisted_old_row_dropped_once_a_batch_covers_its_date(con):
    pk = override_on(con, raw(day="2026-10-02"))
    # a statement batch line of another purchase: booked on the 31st, bought on the 2nd (more than 10 days before)
    booked(con, "acc1:ref:b1", "2026-10-31", -12.0, "CB BAKERY FACT 021026")
    assert settle_pending(con, "acc1", set(), date_from="2026-10-24") == {"booked": 0, "dropped": 1, "kept": 0}
    assert con.execute("SELECT COUNT(*) FROM tx_overrides WHERE tx_key=?", (pk,)).fetchone()[0] == 0


def test_batch_of_an_earlier_cycle_or_a_quick_debit_does_not_drop_an_old_row(con):
    override_on(con, raw(day="2026-10-02"))
    booked(con, "acc1:ref:b1", "2026-09-30", -12.0, "CB BAKERY FACT 050926")    # closed the cycle before the purchase
    booked(con, "acc1:ref:b2", "2026-10-28", -3.0, "CB KIOSK FACT 250926")     # 33 days: batch, but older purchase
    booked(con, "acc1:ref:b3", "2026-10-26", -8.0, "CB SNACK FACT 201026")     # 6 days: an ordinary debit, not a batch
    assert settle_pending(con, "acc1", set(), date_from="2026-10-24")["kept"] == 1


def test_unlisted_row_inside_the_window_is_still_dropped(con):
    override_on(con, raw(day="2026-10-15"))
    assert settle_pending(con, "acc1", set(), date_from="2026-10-15") == {"booked": 0, "dropped": 1, "kept": 0}
    assert con.execute("SELECT COUNT(*) FROM pending_card_purchases").fetchone()[0] == 0


def test_zero_entry_incremental_sync_keeps_old_rows(con):
    quiet = dict(out=lambda *_: None)
    booked(con, "acc1:ref:b0", "2026-10-20", -30.0, "VIR SYNTH")              # last booking: date_from = 13 October
    old = {**eb_tx("p1", "2026-10-03", -7.0, "CB SHOP", status="PDNG"), "transaction_date": "2026-10-02"}
    new = {**eb_tx("p2", "2026-10-16", -5.0, "CB CAFE", status="PDNG"), "transaction_date": "2026-10-15"}
    sync_account(con, FakeClient({"acc1": [{"transactions": [old, new]}]}), "acc1", False, True, **quiet)
    keys = dict(con.execute("SELECT purchase_date, tx_key FROM pending_card_purchases"))
    con.execute("INSERT INTO tx_overrides(tx_key, category) VALUES (?, 'shopping')", (keys["2026-10-02"],))
    sync_account(con, FakeClient({"acc1": [{"transactions": []}]}), "acc1", False, True, **quiet)
    # the older purchase is outside the window the request covered: kept, with its correction; the newer one is gone
    assert con.execute("SELECT tx_key FROM pending_card_purchases").fetchall() == [(keys["2026-10-02"],)]
    assert con.execute("SELECT tx_key FROM tx_overrides").fetchall() == [(keys["2026-10-02"],)]
    sync_account(con, FakeClient({"acc1": [{"transactions": []}]}), "acc1", True, True, **quiet)     # full sync
    assert con.execute("SELECT COUNT(*) FROM pending_card_purchases").fetchone()[0] == 0
