"""Balloon loans (issue 121): regular instalments that repay a part of the capital, then one large final instalment. Synthetic data only.

Hand check of the reference loan, 10,000 EUR at 12 % (1 % a month), 12 instalments, the last one of 5,000:
C = P (1 - 1.01^-11) / 0.01 + 5000 x 1.01^-12  ->  P = (10000 - 4437.25) / 10.36763 = 536.55."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from anhelpers import D, make_ds, tx
from coach.analytics import forecast as fc
from coach.analytics.common import add_months, money_str
from coach.analytics.dataset import MemorySnapshot
from coach.analytics.recurring import detect_recurring
from coach.analytics.upcoming import calendar_items
from coach.loans import infer as I, networth as NW, scenario as SC, schedule as S, service as LS
from coach.memory import schemas

TODAY = D("2026-10-04")


def loan(**kw) -> schemas.Liability:
    base = dict(id="car", kind="car_loan", lender="LoanCo", principal=10000, start_date=D("2025-12-15"), term_months=12, rate={"nominal": 12.0},
                balloon_amount=5000, payment_match="^LOANCO")
    base.update(kw)
    return schemas.Liability(**base)


def world(lb, n_paid=9, today=TODAY, extra=()):
    """The regular instalments of 2026-01-15 .. (n_paid of them), data complete through today."""
    txs = [tx(add_months(D("2026-01-15"), i), -536.55, "debt.loan_repayment", entity="LOANCO") for i in range(n_paid)] + list(extra)
    return make_ds(txs, today=today, history={"a": ("2026-01-01", None)}, last_sync={"a": today.isoformat()}, balances={"a": 9000.0},
                   memory=MemorySnapshot(liabilities=[("liabilities/car.yaml", lb)]))


def test_the_schedule_amortizes_towards_the_balloon():
    s = S.compute(loan(), TODAY)
    assert s.status == "computed" and money_str(s.payment_c) == "536.55" and len(s.rows) == 12
    assert [r.kind for r in s.rows] == ["regular"] * 11 + ["balloon"]
    last = s.rows[-1]
    assert abs(last.payment_c - 500000) <= 12 and last.balance_c == 0 and s.balloon_c == last.payment_c      # the cents of the rounding
    assert sum(r.principal_c for r in s.rows) == 1000000
    assert s.rows[-2].balance_c == last.principal_c and abs(last.principal_c - 495050) <= 12                 # 5000 / 1.01
    assert last.due == D("2026-12-15") and any("balloon" in a for a in s.assumptions)


def test_the_example_of_the_issue():
    lb = loan(principal=100000, term_months=58, rate={"nominal": 7.0}, balloon_amount=80000, monthly_payment=887)
    s = S.compute(lb, TODAY)
    assert 88000 <= s.payment_c <= 89500 and s.payment_check["status"] == "matches"
    assert abs(s.rows[-1].payment_c - 8000000) <= 60 and s.rows[-2].balance_c > 7900000


def test_insurance_deferral_and_a_zero_rate():
    s = S.compute(loan(insurance={"monthly": 10}, deferral={"months": 2, "kind": "partial"}), TODAY)
    assert [r.kind for r in s.rows][:3] == ["deferral", "deferral", "regular"] and s.rows[-1].total_c == s.rows[-1].payment_c + 1000
    z = S.compute(loan(rate={"nominal": 0}, principal=16000), TODAY)
    assert money_str(z.payment_c) == "1000.00" and money_str(z.balloon_c) == "5000.00"


def test_an_impossible_balloon_is_invalid_and_leases_or_mortgages_have_none():
    s = S.compute(loan(balloon_amount=50000), TODAY)
    assert s.status == "invalid" and s.missing[0].startswith("balloon_amount") and s.rows == []
    for kind in ("loa", "mortgage"):
        with pytest.raises(ValueError, match="balloon_amount"):
            loan(kind=kind)


def test_from_the_declared_capital_and_only_the_balloon_left():
    base = dict(principal=None, start_date=None, term_months=None, end_date=D("2026-12-15"), payment_day=15)
    s = S.compute(loan(outstanding=6000, outstanding_as_of=D("2026-09-20"), **base), TODAY)
    assert s.mode == "from_outstanding" and [r.kind for r in s.rows] == ["regular", "regular", "balloon"] and abs(s.balloon_c - 500000) <= 5
    one = S.compute(loan(outstanding=4950.5, outstanding_as_of=D("2026-11-20"), monthly_payment=536.55, **base), D("2026-11-25"))
    assert [r.kind for r in one.rows] == ["balloon"] and money_str(one.balloon_c) == "5000.01" and one.payment_check is None
    no_end = S.compute(loan(outstanding=6000, outstanding_as_of=D("2026-09-20"), monthly_payment=536.55, **{**base, "end_date": None}), TODAY)
    assert no_end.status == "not_computable"


def test_net_worth_owes_the_balloon_until_it_is_paid():
    ds = world(loan(), 11, D("2026-11-20"))
    nw = NW.build(ds, ds.today, schedules=LS.schedules(ds))
    assert abs(nw.liabilities_c - 495050) <= 12


def _projected(ds, days=90):
    r = fc.forecast(ds, days)
    events = [(e.date, e.amount_c) for e in r.accounts[0].events + [e for e in r.household.events if e.account is None] if e.amount_c < 0]
    cal = [(i.date, i.amount_c) for i in calendar_items(ds, days).items if i.kind in ("loan_payment", "payment")]
    return sorted(events), sorted(cal)


def test_the_balloon_is_projected_once_with_and_without_a_recurring_series():
    lb = loan()
    balloon = -S.compute(lb, TODAY).balloon_c
    linked = world(lb)
    assert [k.id for x in detect_recurring(linked).series for k in x.links] == ["car"]                       # a series explains the instalments
    for ds in (linked, world(lb, 0, extra=[tx("2026-02-01", -5, "food.cafes_bars")])):
        events, cal = _projected(ds)
        assert [a for _d, a in events] == [-53655, -53655, balloon]
        assert [d.month for d, _a in events] == [10, 11, 12] and events == cal


def test_without_a_schedule_the_declared_balloon_falls_on_the_end_date():
    lb = loan(rate=None, monthly_payment=536.55, end_date=D("2026-12-15"), payment_match=None)
    ds = world(lb, 0, extra=[tx("2026-02-01", -5, "food.cafes_bars")])
    got = [(d, a, c) for d, a, c, _n in LS.upcoming_payments(ds, lb, TODAY, D("2027-03-01"))]
    assert got == [(D("2026-10-15"), 53655, "assumed"), (D("2026-11-15"), 53655, "assumed"), (D("2026-12-15"), 500000, "assumed")]


@pytest.mark.parametrize("match", [None, {"amount": 536.55, "tolerance_pct": 3}])
def test_the_paid_balloon_is_neither_missed_nor_unexpected(match):
    lb = loan(amount_match=match)
    paid = tx("2026-12-15", -5000, "debt.loan_repayment", entity="LOANCO")
    ds = world(lb, 11, D("2026-12-22"), [paid])
    assert LS.observed_of(ds, lb)[-1].amount_c == 500000 and LS.alerts_of(ds, lb) == []
    late = world(lb, 11, D("2026-12-22"))
    assert [(a.type, a.date) for a in LS.alerts_of(late, lb)] == [("missed_payment", D("2026-12-15"))]


def test_the_last_regular_instalment_is_not_reported_as_different_from_the_balloon():
    lb = loan()
    assert LS.alerts_of(world(lb, 11, D("2026-11-20")), lb) == []


def test_the_reminder_starts_six_months_before():
    lb = loan()
    card, = [c for c in LS.loan_cards(world(lb)) if c["subtype"] == "loan_balloon"]
    assert card["severity"] == "high" and card["date"] == "2026-06-15" and "72 days" in card["title"]
    assert [c for c in LS.loan_cards(world(lb, 5, D("2026-06-01"))) if c["subtype"] == "loan_balloon"] == []
    mid, = [c for c in LS.loan_cards(world(lb, 6, D("2026-07-01"))) if c["subtype"] == "loan_balloon"]
    assert mid["severity"] == "medium"
    items = calendar_items(world(lb, 5, D("2026-06-01")), 60).items
    assert [i.date for i in items if i.kind == "loan_balloon"] == [D("2026-06-15")]


def test_scenarios_and_inference_say_that_a_balloon_is_not_modelled():
    lb = loan()
    s = S.compute(lb, TODAY)
    for res in (SC.prepay(lb, s, TODAY, 1000), SC.renegotiate(lb, s, TODAY, 5.0)):
        assert res["status"] == "needs_fields" and "balloon" in res["missing"][0]
    lb2 = loan(principal=None)
    inf = I.infer_loan(lb2, LS.observed_of(world(lb2), lb2), TODAY)
    assert [f.field for f in inf.fields] == ["monthly_payment"] and any("balloon" in n for n in inf.notes)


def test_every_balloon_sentence_is_translated():
    codes = ["schedule.balloon", "schedule.missing.balloonTooLarge", "loan.source.balloon", "loan.balloonReminderTitle_other",
             "loan.balloonReminderNote", "loanAlert.balloon.title_other", "loanAlert.balloon.body", "scenario.balloonNotModelled",
             "scenario.balloonRenegotiation", "infer.balloon"]
    root = Path(__file__).resolve().parents[1] / "web" / "src" / "locales"
    for lang in ("en", "fr", "it"):
        bundle = json.loads((root / lang / "server.json").read_text(encoding="utf-8"))
        for code in codes:
            node = bundle
            for part in code.split("."):
                node = node[part]
            assert isinstance(node, str) and node, (lang, code)
