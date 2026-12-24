"""Spending month (purchase date) and deferred-debit card accounts. Synthetic data only."""
import datetime as dt

from anhelpers import D, account, make_ds, tx
from coach.analytics.dataset import fact_date


def test_card_purchase_counts_in_purchase_month():
    t = tx("2026-11-04", -30, desc="CB SHOP FACT 301026")
    assert t.month == "2026-11" and t.spend_month == "2026-10"


def test_deferred_account_and_batch_day():
    ds = make_ds([tx("2026-10-04", -10, desc="CB X FACT 150926", account="a"),
                  tx("2026-11-04", -10, desc="CB X FACT 151026", account="a"),
                  tx("2026-11-02", -5, desc="CB Y FACT 011126", account="b")],
                 accounts=[account("a"), account("b")])
    assert ds.deferred_accounts() == {"a": 4}


def test_immediate_debit_account_is_not_deferred():
    ds = make_ds([tx("2026-11-05", -5, desc="CB Y FACT 011126", account="b")], accounts=[account("b")])
    assert ds.deferred_accounts() == {}


def test_spend_ready_waits_for_next_batch():
    ds = make_ds([tx("2026-10-04", -10, desc="CB X FACT 150926"), tx("2026-10-04", -8, desc="CB Z FACT 200926")], today=D("2026-11-02"))
    assert ds.spend_ready("2026-09") and not ds.spend_ready("2026-10")


def test_spend_ready_without_deferred_account():
    ds = make_ds([tx("2026-10-04", -10)])
    assert ds.spend_ready("2026-10")


def test_fact_date_bounds():
    b = dt.date(2026, 11, 4)
    assert fact_date("X FACT 151026", b) == dt.date(2026, 10, 15)
    assert fact_date("X FACT 301126", b) is None      # after booking
    assert fact_date("X FACT 010826", b) is None      # more than 45 days before
    assert fact_date("X FACT 311326", b) is None      # invalid date
    assert fact_date("X", b) is None


def test_pending_defaults_empty_and_is_tagged_and_filtered_by_member():
    ds = make_ds([tx("2026-10-04", -10)])
    assert ds.pending == []
    p = tx("2026-11-01", -5, tags=("pending",))
    assert p.is_pending and not tx("2026-11-01", -5).is_pending
    import dataclasses as dc
    mine, other = dc.replace(p, person="adult-1"), dc.replace(p, person="adult-2")
    ds.pending = [mine, other]
    assert ds.member_view("adult-1").pending == [mine]


# ---------------------------------------------------------------- spending views by purchase date, with pending lines
# One fixture: deferred account `a` (batch on the 4th), September purchases booked 4 Oct, October purchases (15 Oct and
# 30 Oct) booked 4 Nov, one card purchase of 5 Nov the bank knows but has not debited yet, today 8 Nov.

def _pending(date, amount, category="food.groceries", account="a", **kw):
    return tx(date, amount, category, account, tags=("pending",), **kw)


def _deferred_ds(today="2026-11-08", extra=(), memory=None, pending=None):
    txs = [tx("2026-10-04", -20, desc="CB SHOP FACT 150926"),
           tx("2026-11-04", -40, desc="CB SHOP FACT 151026"),
           tx("2026-11-04", -30, desc="CB SHOP FACT 301026"), *extra]
    pend = [_pending("2026-11-05", -12)] if pending is None else pending
    return make_ds(txs, today=D(today), history={"a": ("2026-08-01", today)}, memory=memory, pending=pend)


def _cat_row(rows, cat="food.groceries"):
    return next(r for r in rows if r["category"] == cat)


def test_month_categories_counts_by_purchase_date_with_pending():
    from coach.api.views import month_categories
    ds = _deferred_ds()
    nov = month_categories(ds, None)
    assert _cat_row(nov["categories"])["spent"] == "12.00" and _cat_row(nov["categories"])["n_tx"] == 1
    assert nov["total_spent"] == "12.00"
    assert _cat_row(month_categories(ds, None, "2026-10")["categories"])["spent"] == "70.00"


def test_category_overview_last_month_has_30_oct():
    from coach.api.views import category_overview
    row = _cat_row(category_overview(_deferred_ds(), None)["categories"])
    assert row["last_month"] == "70.00" and row["this_month"] == "12.00"


def test_category_detail_series_by_purchase_month():
    from coach.api.views import category_detail
    series = {s["month"]: s for s in category_detail(_deferred_ds(), None, "food.groceries")["series"]}
    assert {m: s["total"] for m, s in series.items()} == {"2026-09": "20.00", "2026-10": "70.00", "2026-11": "12.00"}
    assert series["2026-10"]["covered"] and series["2026-11"]["n_tx"] == 1


def test_category_average_skips_month_before_its_batch():
    from coach.analytics.averages import category_averages
    ds = make_ds([tx("2026-09-04", -50, desc="CB SHOP FACT 150826"), tx("2026-10-04", -20, desc="CB SHOP FACT 150926")],
                 today=D("2026-11-02"), history={"a": ("2026-08-01", "2026-11-02")})
    av = category_averages(ds)
    row = next(c for c in av.categories if c.category == "food.groceries")
    # October is closed and covered, but its purchases are only debited on 4 Nov: not in the average yet
    assert row.months == ["2026-08", "2026-09"] and row.monthly_avg_c == 3500
    assert av.household_months == ["2026-08", "2026-09"] and av.household_monthly_avg_c == 3500


def _subscription(category, day, mkey):
    """A card subscription bought on `day` of May..October, debited with the batch on the 4th of the next month."""
    out = []
    for m in range(5, 11):
        out.append(tx(dt.date(2026, m + 1, 4), -10, category, desc=f"CB {mkey} FACT {day:02d}{m:02d}26"))
    return out


def test_budget_spent_and_projection_no_double_count():
    from coach.analytics.budgets import budget_status
    from coach.analytics.dataset import MemorySnapshot
    from coach.memory.schemas import Budget
    mem = MemorySnapshot(budgets=[Budget(id="video", category="subscriptions.video_streaming", monthly=15),
                                  Budget(id="music", category="subscriptions.music_streaming", monthly=15)])
    ds = _deferred_ds(extra=[*_subscription("subscriptions.video_streaming", 20, "VIDEO"),
                             *_subscription("subscriptions.music_streaming", 5, "MUSIC")],
                      memory=mem, pending=[_pending("2026-11-05", -10, "subscriptions.music_streaming", desc="CB MUSIC")])
    bs = {b.id: b for b in budget_status(ds).budgets}
    # bought on the 20th: nothing spent in November yet, the 20 Nov purchase is still to come (not the 4 Nov debit)
    assert bs["video"].spent_c == 0 and bs["video"].projected_c == 1000
    # bought on the 5th: the 5 Nov purchase is known (pending) and spent; it is not expected a second time
    assert bs["music"].spent_c == 1000 and bs["music"].projected_c == 1000


def test_monthly_review_and_year_review_by_purchase_month():
    from coach.analytics.review import year_review
    from coach.skills.review import monthly_review
    r = monthly_review(_deferred_ds(), "2026-10")
    row = next(m for m in r["movers"] if m["category"] == "food.groceries")
    assert row["spent"] == "70.00" and row["usual"] == "10.00"   # 0 in August (before the first batch: nothing to wait for), 20 in September
    ds = make_ds([tx("2026-01-04", -25, desc="CB SHOP FACT 281225"), tx("2026-01-04", -5, desc="CB SHOP FACT 101225")],
                 today=D("2026-02-10"), history={"a": ("2025-11-01", "2026-02-10")})
    y25, y26 = year_review(ds, 2025), year_review(ds, 2026)
    assert [(e.entity, e.spending_c) for e in y25.top_entities] == [("GROCERIES", 3000)]
    assert y26.top_entities == []


def test_category_spike_by_purchase_month():
    from coach.analytics.anomalies import category_spikes
    txs = [tx(dt.date(2026, m + 1, 4), -100, desc=f"CB SHOP FACT 10{m:02d}26") for m in range(1, 10)]
    txs += [tx("2026-11-04", -100, desc="CB SHOP FACT 101026"), tx("2026-11-04", -600, desc="CB SHOP FACT 251026")]
    ds = make_ds(txs, today=D("2026-11-08"), history={"a": ("2026-01-01", "2026-11-08")})
    spikes = [(a.subject, a.period, a.amount_c) for a in category_spikes(ds)]
    assert spikes == [("food.groceries", "2026-10", 70000)]


def test_kid_spending_by_purchase_month():
    import dataclasses as dc
    from types import SimpleNamespace
    from coach.analytics.dataset import MemorySnapshot
    from coach.household import kids
    from coach.household.people import People
    kid = SimpleNamespace(id="kid-1", name="Kid One", aliases=[], role="child", pocket_money=None)
    ds = _deferred_ds(memory=MemorySnapshot(people=People([kid])))
    ds.txs = [dc.replace(t, person="kid-1") for t in ds.txs]
    ds.pending = [dc.replace(t, person="kid-1") for t in ds.pending]
    sp = kids.kid_report(ds, None, "kid-1", months=3)["spending"]
    assert [(m["month"], m["total_c"]) for m in sp["by_month"]] == [("2026-08", 0), ("2026-09", 2000), ("2026-10", 7000)]
    assert sp["total_c"] == 9000 and sp["this_month_to_date_c"] == 1200


def test_deferred_refund_lowers_its_purchase_month():
    from coach.api.views import month_categories
    ds = _deferred_ds(extra=[tx("2026-11-04", 15, desc="CB SHOP AVOIR FACT 251026")])
    assert _cat_row(month_categories(ds, None, "2026-10")["categories"])["spent"] == "55.00"
    assert _cat_row(month_categories(ds, None)["categories"])["spent"] == "12.00"


def test_cashflow_unchanged_by_deferred_cards():
    from coach.analytics.cashflow import cashflow
    rows = {r.month: r for r in cashflow(_deferred_ds(), months=4, include_current=True, breakdown=False).household.months}
    assert rows["2026-11"].spending_c == 7000 and rows["2026-10"].spending_c == 2000   # booking date, no pending line


def test_digest_never_sees_pending():
    from types import SimpleNamespace
    from coach.alerts.digest import variable_txs
    from coach.analytics.averages import spending_txs
    ds = _deferred_ds()
    keys = {t.key for t in variable_txs(ds, SimpleNamespace(series=[]))}
    assert ds.pending and not keys & {t.key for t in ds.pending} and len(keys) == 3
    assert {t.key for t in ds.pending} <= {t.key for t in spending_txs(ds, None, with_pending=True)}


# ---------------------------------------------------------------- fix round 1

def test_budget_counts_a_purchase_once_pending_or_booked():
    from coach.analytics.budgets import budget_status
    from coach.analytics.dataset import MemorySnapshot
    from coach.memory.schemas import Budget
    mem = MemorySnapshot(budgets=[Budget(id="food", category="food.groceries", monthly=100)])
    pending = _deferred_ds(memory=mem)                                      # the 5 Nov purchase, not debited yet
    booked = _deferred_ds(today="2026-12-08", memory=mem, pending=[],      # the same purchase, debited with the 4 Dec batch
                          extra=[tx("2026-12-04", -12, desc="CB SHOP FACT 051126")])
    a = budget_status(pending).budgets[0]
    b = budget_status(booked, as_of=D("2026-11-30")).budgets[0]
    assert a.month == b.month == "2026-11" and a.spent_c == b.spent_c == 1200


def test_per_transaction_alert_inputs_never_see_pending():
    from coach.analytics.anomalies import detect_anomalies
    ds = _deferred_ds(pending=[_pending("2026-11-06", -500, "shopping.electronics", entity="NEWSHOP")])
    keys = {k for a in detect_anomalies(ds).anomalies if a.type != "category_spike" for k in a.evidence}
    assert ds.pending and not keys & {t.key for t in ds.pending}


def test_explain_spike_by_purchase_month():
    from coach.skills.review import explain_spike
    ds = _deferred_ds()
    oct_ = explain_spike(ds, category="food.groceries", month="2026-10")
    assert oct_["totals"]["spent"] == "70.00" and oct_["totals"]["usual_ex_one_offs"] == "10.00"
    assert oct_["totals"]["baseline_months"] == 2                          # August (no purchase) and September
    assert explain_spike(ds, category="food.groceries", month="2026-11")["totals"]["spent"] == "12.00"


def test_kid_budget_status_by_purchase_date_with_pending():
    import dataclasses as dc
    from types import SimpleNamespace
    from coach.analytics.dataset import MemorySnapshot
    from coach.household import kidbudgets
    from coach.household.people import People
    kid = SimpleNamespace(id="kid-1", name="Kid One", aliases=[], role="child", pocket_money=None)
    kb = SimpleNamespace(id="kb1", member="kid-1", period="monthly", category="food.groceries", group=None, limit=10, note=None)
    ds = _deferred_ds(memory=MemorySnapshot(people=People([kid], kid_budgets=[kb])))
    ds.txs = [dc.replace(t, person="kid-1") for t in ds.txs]
    ds.pending = [dc.replace(t, person="kid-1") for t in ds.pending]
    st = kidbudgets.status(ds)[0]
    assert st["spent_c"] == 1200 and st["status"] == "over"               # the 5 Nov purchase; 4 Nov holds October's
    assert [c for c in kidbudgets.candidates(ds)]                          # the alert reads the same figure


def test_spend_ready_ignores_a_stopped_card():
    txs = [tx(dt.date(2026, m, 4), -10, desc=f"CB SHOP FACT 15{m - 1:02d}26") for m in range(2, 7)]
    ds = make_ds(txs, today=D("2026-09-10"))
    assert ds.deferred_accounts() == {"a": 4}
    assert ds.spend_ready("2026-05") and not ds.spend_ready("2026-06")    # June's batch is still awaited in July
    assert ds.spend_ready("2026-08")                                       # last batch 4 Jun: the card has stopped


# ---------------------------------------------------------------- usual at this day, deferred-card summary
# `_deferred_ds`: household months are August (no purchase), September (20 on the 15th) and October (40 on the 15th, 30 on the 30th).

def test_usual_to_date_household_and_category():
    from coach.analytics.deferred import usual_to_date
    extra = [tx("2026-10-04", -8, "leisure.other", desc="CB FUN FACT 031026"),
             tx("2026-11-04", -100, "food.groceries", tags=("one_off",), desc="CB BIG FACT 151026")]
    ds = _deferred_ds(extra=extra)
    assert usual_to_date(ds, None, 10) == 267                         # only the 3 Oct purchase: 8 / 3 months
    assert usual_to_date(ds, None, 15) == 2267    # one-off left out, 30 Oct beyond the day
    assert usual_to_date(ds, None, 31) == 3267
    assert usual_to_date(ds, None, 15, "food.groceries") == 2000
    assert usual_to_date(ds, None, 15, "leisure.other") == 267
    assert usual_to_date(make_ds([]), None, 15) is None


def test_deferred_summary_totals_and_left_after():
    from coach.analytics.deferred import deferred_summary
    base = _deferred_ds()
    ds = make_ds(list(base.txs), today=D("2026-11-08"), history={"a": ("2026-08-01", "2026-11-08")},
                 pending=[_pending("2026-11-05", -12), _pending("2026-11-07", -8.5)],
                 balances={"a": ("100", "2026-11-07")})
    [c] = deferred_summary(ds, None)
    assert (c.account, c.pending_total_c, c.n) == ("Main", 2050, 2)
    assert (c.first, c.last) == (D("2026-11-05"), D("2026-11-07"))
    assert c.next_debit == D("2026-12-04")
    assert (c.balance_c, c.left_after_c, c.balance_as_of) == (10000, 7950, D("2026-11-07"))


def test_deferred_summary_without_balance():
    from coach.analytics.deferred import deferred_summary
    [c] = deferred_summary(_deferred_ds(), None)
    assert (c.balance_c, c.left_after_c, c.balance_as_of) == (None, None, None)


def test_next_debit_clamps_to_month_end():
    from coach.analytics.deferred import deferred_summary
    txs = [tx("2026-12-31", -20, desc="CB SHOP FACT 151226"), tx("2027-01-31", -20, desc="CB SHOP FACT 150127")]
    ds = make_ds(txs, today=D("2027-02-03"), history={"a": ("2026-10-01", "2027-02-03")},
                 pending=[_pending("2027-02-02", -5)])
    assert ds.deferred_accounts() == {"a": 31}
    assert deferred_summary(ds, None)[0].next_debit == D("2027-02-28")
    ds2 = make_ds(txs, today=D("2027-02-28"), history={"a": ("2026-10-01", "2027-02-28")},
                  pending=[_pending("2027-02-02", -5)])
    assert deferred_summary(ds2, None)[0].next_debit == D("2027-03-31")


def test_no_batch_history_no_summary():
    from coach.analytics.deferred import deferred_summary
    ds = make_ds([tx("2026-10-04", -10)], today=D("2026-11-08"), pending=[_pending("2026-11-05", -12)])
    assert deferred_summary(ds, None) == []


def test_views_expose_usual_to_date_and_deferred():
    from coach.api.views import category_overview, month_categories
    ds = _deferred_ds(today="2026-11-20", pending=[_pending("2026-11-05", -12)])
    m = month_categories(ds, None)
    assert m["day"] == 20 and m["run_so_far"] == "12.00" and m["usual_to_date"] == "20.00"
    [d] = m["deferred"]
    assert d["account"] == "Main" and d["pending_total"] == "12.00" and d["n"] == 1
    assert (d["from"], d["to"], d["next_debit"]) == ("2026-11-05", "2026-11-05", "2026-12-04")
    assert d["balance"] is None and d["left_after"] is None and d["balance_date"] is None
    o = category_overview(ds, None)
    row = _cat_row(o["categories"])
    assert o["day"] == 20 and row["usual_to_date"] == "20.00" and row["pending"] == "12.00"


# ---------------------------------------------------------------- an immediate-debit card with an occasional late line

def _immediate(late=(), pending=()):
    """Eight months of card lines booked two days after the purchase, plus `late` ones: (booking day, amount, 'ddmmyy')."""
    txs = [tx(f"2026-{m:02d}-{day:02d}", -50, desc=f"CB SHOP FACT {day - 2:02d}{m:02d}26") for m in range(5, 13) for day in (3, 12, 21)]
    txs += [tx(b, a, desc=f"CB RESTO FACT {f}") for b, a, f in late]
    return make_ds(txs, today=D("2027-01-10"), pending=list(pending))


def test_an_occasional_late_line_does_not_make_a_card_deferred():
    from coach.analytics.averages import category_averages
    from coach.analytics.deferred import deferred_summary
    plain = _immediate()
    months = category_averages(plain).household_months
    assert len(months) >= 6 and plain.deferred_accounts() == {}
    # one late line, several spread over the months, and two on the same day (a trip) stay an immediate-debit card
    for late in ([("2026-11-20", -20, "081126")],
                 [("2026-07-20", -20, "080726"), ("2026-09-22", -5, "050926"), ("2026-11-20", -7, "081126")],
                 [("2026-11-20", -20, "081126"), ("2026-11-20", -9, "071126")]):
        ds = _immediate(late, pending=[_pending("2027-01-08", -12)])
        assert ds.deferred_accounts() == {} and deferred_summary(ds, None) == []
        assert category_averages(ds).household_months == months
        assert all(ds.spend_ready(m) for m in months)


def test_a_deferred_card_next_to_an_immediate_one_on_the_same_account():
    batches = [(f"2026-{m:02d}-28", -10 - n, f"{5 + n:02d}{m:02d}26") for m in (10, 11) for n in range(3)]
    assert _immediate(batches[:3]).deferred_accounts() == {}                # one full batch: not a rhythm yet
    ds = _immediate(batches)
    assert ds.deferred_accounts() == {"a": 28}
    assert ds.spend_ready("2026-06") and ds.spend_ready("2026-10")          # months before the first batch wait for nothing


def test_a_month_without_a_batch_of_its_own_is_ready_once_a_later_batch_is_booked():
    ds = make_ds([tx("2026-07-04", -10, desc="CB X FACT 150626"), tx("2026-09-04", -10, desc="CB X FACT 150826")], today=D("2026-09-20"))
    assert ds.deferred_accounts() == {"a": 4}
    assert ds.spend_ready("2026-07") and ds.spend_ready("2026-08") and not ds.spend_ready("2026-09")


def test_one_persons_view_keeps_the_accounts_deferred_cards():
    import dataclasses as dc
    ds = _deferred_ds()
    ds.txs = [dc.replace(t, person="adult-1" if i == 0 else "adult-2") for i, t in enumerate(ds.txs)]
    mine = ds.member_view("adult-1")                                        # a single late line of theirs
    assert len(mine.txs) == 1 and mine.deferred_accounts() == {"a": 4}
    assert mine.spend_ready("2026-10") and not mine.spend_ready("2026-11")
