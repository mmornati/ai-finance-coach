"""Glue of the loans package (E9): cached schedules per Dataset, the payments each loan expects, the feed cards and the per-loan overview
that the CLI, the API and the MCP tools share."""
from __future__ import annotations

import datetime as dt
from typing import Optional

import calendar

from coach.analytics.common import add_months, money_str
from coach.i18n_msg import server_msg, server_msg_or_none
from coach.loans import balloon as B, infer as I, loa as LOA, payments as P, schedule as S


def schedules(ds) -> dict:
    """liability id -> LoanSchedule, computed once per Dataset (``ds.today`` is the 'today' of the figures)."""
    got = ds._cache.get("loan_schedules")
    if got is None:
        got = {lb.id: S.compute(lb, ds.today) for _rel, lb in ds.memory.liabilities}
        ds._cache["loan_schedules"] = got
    return got


def schedule_of(ds, lb) -> S.LoanSchedule:
    return schedules(ds).get(lb.id) or S.compute(lb, ds.today)


def observed_of(ds, lb) -> list:
    cache = ds._cache.setdefault("loan_observed", {})
    if lb.id not in cache:
        cache[lb.id] = P.observed(ds, lb)
    return cache[lb.id]


# where an upcoming instalment comes from (the 4th item of upcoming_payments): its English note -> the message the web translates
PAYMENT_SOURCE = {
    "from the amortization schedule": lambda: server_msg("loan.source.schedule", "from the amortization schedule"),
    "from the amortization schedule (approximate: variable rate)":
        lambda: server_msg("loan.source.scheduleApprox", "from the amortization schedule (approximate: variable rate)"),
    "from memory: monthly_payment on the start_date day":
        lambda: server_msg("loan.source.memory", "from memory: monthly_payment on the start_date day"),
    "from memory: balloon_amount on the end date":
        lambda: server_msg("loan.source.balloon", "from memory: balloon_amount on the end date"),
}


def payment_source_msg(note: Optional[str]) -> Optional[dict]:
    """The message of a note of :func:`upcoming_payments` (None for another text)."""
    f = PAYMENT_SOURCE.get(note or "")
    return f() if f else None


def balloon_of(ds, lb) -> Optional[B.Balloon]:
    return B.balloon_of(lb, schedule_of(ds, lb))


def series_stops(ds, rec) -> dict:
    """series id -> last day the monthly series of a balloon loan is replayed: the balloon replaces the instalment of its month and
    nothing is due after it."""
    dues = {lb.id: b.due for _rel, lb in ds.memory.liabilities for b in (balloon_of(ds, lb),) if b and b.due}
    return {x.id: min(dues[k.id] for k in x.links if k.kind == "liability" and k.id in dues) - dt.timedelta(days=B.SERIES_STOP_DAYS)
            for x in rec.series if any(k.kind == "liability" and k.id in dues for k in x.links)}


def linked_balloon_payments(ds, lb, start: dt.date, end: dt.date) -> list[tuple[dt.date, int, str, str]]:
    """What a recurring series cannot know about a loan it explains: the balloon, when it falls in [start, end]."""
    b = balloon_of(ds, lb)
    return [x for x in upcoming_payments(ds, lb, start, end) if x[0] == b.due and x[1] == b.amount_c] if b else []


def upcoming_payments(ds, lb, start: dt.date, end: dt.date) -> list[tuple[dt.date, int, str, str]]:
    """The instalments of a liability that no recurring series explains, in [start, end]: [(date, amount_c (positive, what leaves the
    account), certainty, note)]. From the computed schedule (exact dates and amounts, insurance included) when there is one, else
    the flat ``monthly_payment`` on the day of the ``start_date`` (assumed)."""
    lb = S.lax(lb)
    sch = schedule_of(ds, lb)
    if sch.status == "computed":
        return [(r.due, r.total_c, "scheduled",
                 "from the amortization schedule" + (" (approximate: variable rate)" if sch.approximate else ""))
                for r in S.due_items(sch, start, end) if r.total_c > 0 and not (lb.end_date and r.due > lb.end_date and r.kind != "balloon")]
    balloon = B.balloon_of(lb, sch)
    out = []
    last = lb.end_date
    if balloon and balloon.due:
        last = balloon.due - dt.timedelta(days=B.SERIES_STOP_DAYS)
        if start <= balloon.due <= end:
            out.append((balloon.due, balloon.amount_c, "assumed", "from memory: balloon_amount on the end date"))
    if not lb.monthly_payment or (last and last < start):
        return out
    day = lb.payment_day or (lb.start_date.day if lb.start_date else 1)
    amount = int(round(lb.monthly_payment * 100))
    k = 0
    while True:
        first = dt.date(start.year, start.month, 1)
        mm = add_months(first, k)
        dd = mm.replace(day=min(day, calendar.monthrange(mm.year, mm.month)[1]))
        k += 1
        if dd > end:
            break
        if dd < start or (last and dd > last):
            continue
        out.append((dd, amount, "assumed", "from memory: monthly_payment on the start_date day"))
    return sorted(out)


# ---------------------------------------------------------------- the feed

def _card(a: P.Alert, who: str) -> dict:
    return {"id": a.id, "kind": "loan", "subtype": a.type, "severity": a.severity, "title": a.title, "title_msg": a.title_msg,
            "body": a.body, "body_msg": a.body_msg,
            "amount": money_str(a.amount_c) if a.amount_c is not None else None, "date": a.date.isoformat(), "subject": who,
            "evidence": list(a.evidence[:5]) + [a.loan], "persist": "ui"}


def alerts_of(ds, lb) -> list[P.Alert]:
    from coach.analytics.forecast import resolve_liability_account
    key = ("loan_alerts", lb.id)
    if key not in ds._cache:
        ds._cache[key] = P.alerts(ds, lb, schedule_of(ds, lb), observed_of(ds, lb), ds.today, resolve_liability_account(ds, lb))
    return ds._cache[key]


def loan_cards(ds) -> list[dict]:
    """Payment alerts (missed / changed / extra / wrong account) and the LOA end-of-contract reminders as insight cards."""
    cards: list[dict] = []
    months = getattr(ds.settings, "loan_reminder_months", 6)
    for _rel, lb in ds.memory.liabilities:
        lb = S.lax(lb)
        who = lb.lender or lb.id
        cards += [_card(a, who) for a in alerts_of(ds, lb)]
        sch = schedule_of(ds, lb)
        if sch.status == "computed" and sch.outstanding_check:
            c = sch.outstanding_check
            title = f"{who}: the schedule differs from the declared capital"
            body = (f"Your statement of {c.get('as_of')} says {c.get('declared')} EUR is due; the theoretical table says "
                    f"{c.get('computed')} EUR on that date. The declared figure is used (rolled forward). Was there an early "
                    "repayment or a renegotiation? Update the loan (rate, term, capital).")
            cards.append({"id": P._aid("loan-capital", lb.id, c.get("as_of"), c.get("declared")), "kind": "loan", "subtype": "capital_differs", "severity": "medium",
                          "title": title, "title_msg": server_msg("loanAlert.capital.title", title, lender=who),
                          "body": body,
                          "body_msg": server_msg_or_none("loanAlert.capital.body", body, statement_date=c.get("as_of"),
                                                         declared_amount=c.get("declared"), computed_amount=c.get("computed")),
                          "amount": c.get("declared"), "date": c.get("as_of"), "subject": who, "evidence": [lb.id], "persist": "ui"})
        cards += LOA.cards(lb, ds.today, months)
        cards += B.cards(lb, sch, ds.today, months)
    return cards


def calendar_reminders(ds, start: dt.date, end: dt.date) -> list[dict]:
    """The date of the 6-month reminder of a lease or a balloon when it falls in [start, end]: [{date, id, kind, title, note}]."""
    out = []
    months = getattr(ds.settings, "loan_reminder_months", 6)
    for _rel, lb in ds.memory.liabilities:
        lb = S.lax(lb)
        b = balloon_of(ds, lb)
        rd = B.reminder_date(b, months) if b else None
        if rd is not None and start <= rd <= end:
            who = lb.lender or lb.id
            title = server_msg("loan.balloonReminderTitle", f"{who}: {months} months before the balloon payment", who=who, count=months)
            note = server_msg("loan.balloonReminderNote", f"{money_str(b.amount_c)} EUR due on {b.due}", balloon_amount=money_str(b.amount_c),
                              due_date=b.due)
            out.append({"date": rd, "id": lb.id, "kind": "loan_balloon", "title": title["text"], "note": note["text"], "title_msg": title,
                        "note_msg": note})
        if not LOA.is_lease(lb) or lb.end_date is None:
            continue
        e = LOA.end_status(lb, ds.today, months)
        rd = dt.date.fromisoformat(e["reminder_date"])
        if start <= rd <= end:
            who = lb.lender or lb.id
            title = server_msg("lease.reminderTitle", f"{who}: {months} months before the end: buy or return?", who=who, count=months)
            note = server_msg("lease.reminderNote", f"contract ends {lb.end_date}", end_date=lb.end_date)
            out.append({"date": rd, "id": lb.id, "kind": "loa_decision", "title": title["text"], "note": note["text"], "title_msg": title,
                        "note_msg": note})
    return out


# ---------------------------------------------------------------- per-loan overview

def overview_of(ds, rec, lb, rel: Optional[str] = None, with_rows: bool = False) -> dict:
    """Everything the loan page / CLI shows for one liability."""
    from coach.analytics.forecast import resolve_liability_account
    sch = schedule_of(ds, lb)
    obs = observed_of(ds, lb)
    uid = resolve_liability_account(ds, lb)
    series = [x for x in (rec.series if rec is not None else []) if any(k.kind == "liability" and k.id == lb.id for k in x.links)]
    s = max(series, key=lambda x: x.last_date, default=None)
    inf = I.infer_loan(lb, obs, ds.today)
    sd = sch.to_dict()
    rows = sd.pop("rows")
    out = {"id": lb.id, "kind": lb.kind, "schedule": {**sd, "rows_count": len(rows)},
           "payments": {**P.summary(obs), "series_id": s.id if s else None,
                        "next_expected": s.next_expected.isoformat() if s and s.next_expected else None,
                        "debited_uid": uid,
                        "recent": [{"date": p.date.isoformat(), "amount": money_str(p.amount_c), "account": p.account_label}
                                   for p in obs[-12:]]},
           "alerts": [a.to_dict() for a in alerts_of(ds, lb)],
           "inference": inf.to_dict() if inf.status in ("inferred", "insufficient") else {"status": inf.status, "notes": inf.notes,
                                                                                             "notes_msg": inf.notes_msg},
           "lease": LOA.status(lb, ds.today, getattr(ds.settings, "loan_reminder_months", 6))}
    if with_rows:
        out["schedule"]["rows"] = rows
    return out


# ---------------------------------------------------------------- net worth snapshots (E9-4)

def record_networth(con, cfg, today: Optional[dt.date] = None) -> dict:
    """Store today's net worth snapshot and back-fill the past months (database only; never touches the memory). Called by the
    scheduled run and after a sync; raises on error (the callers wrap it: a failed snapshot never fails a sync)."""
    from coach.analytics import api as analytics_api
    from coach.loans import history as H, networth as NW
    ds = analytics_api.build_dataset(con, cfg, today)
    nw = NW.build(ds, ds.today, asset_stale_months=cfg.memory_asset_stale_months, liability_stale_months=cfg.memory_stale_months,
                  schedules=schedules(ds))
    H.record_snapshot(con, nw)
    n = H.backfill(con, ds, ds.today, schedules(ds))
    return {"as_of": ds.today.isoformat(), "net_worth": money_str(nw.net_worth_c), "n_unknown": nw.n_unknown, "backfilled_months": n}
