"""Balloon loans (credit ballon): regular instalments that repay only a part of the capital, then one large final instalment.

``balloon_amount`` of the liability is that WHOLE final instalment (without insurance), as the lender's table prints it. The schedule
(:mod:`coach.loans.schedule`) solves the regular instalments from it; this module says when it falls and how much leaves the account,
so the forecast, the calendar, the payment alerts and the reminders share one definition.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Optional

from coach.analytics.common import add_months, money_str
from coach.i18n_msg import server_msg
from coach.loans import schedule as S
from coach.skills.money import cents

SERIES_STOP_DAYS = 10          # the monthly series stops this long before the balloon: the balloon replaces that month's instalment


@dataclass(frozen=True)
class Balloon:
    due: Optional[dt.date]
    amount_c: int              # what leaves the account (insurance included when the schedule knows it)
    scheduled: bool            # from the computed schedule, else the declared amount on the end date


def balloon_of(lb, sch: S.LoanSchedule) -> Optional[Balloon]:
    lb = S.lax(lb)
    if not lb.balloon_amount:
        return None
    if sch.status == "computed" and sch.rows and sch.rows[-1].kind == "balloon":
        return Balloon(sch.rows[-1].due, sch.rows[-1].total_c, True)
    return Balloon(lb.end_date, cents(lb.balloon_amount), False)


def reminder_date(b: Balloon, months: int) -> Optional[dt.date]:
    return add_months(b.due, -months) if b.due else None


def cards(lb, sch: S.LoanSchedule, today: dt.date, months: int = 6) -> list[dict]:
    """The insight card of an upcoming balloon, from `months` before it to its due date."""
    from coach.loans.payments import _aid
    lb = S.lax(lb)
    b = balloon_of(lb, sch)
    if b is None or b.due is None or not reminder_date(b, months) <= today <= b.due:
        return []
    who, left, amount = lb.lender or lb.id, (b.due - today).days, money_str(b.amount_c)
    title = f"{who}: final balloon payment in {left} days"
    body = (f"The last instalment of this loan is {amount} EUR, due on {b.due}. Check how it will be paid and ask the lender which options "
            "your contract gives, and by when.")
    return [{"id": _aid("loan-balloon", lb.id, b.due), "kind": "loan", "subtype": "loan_balloon", "severity": "high" if left <= 90 else "medium",
             "title": title, "title_msg": server_msg("loanAlert.balloon.title", title, lender=who, count=left),
             "body": body, "body_msg": server_msg("loanAlert.balloon.body", body, balloon_amount=amount, due_date=b.due),
             "amount": amount, "date": reminder_date(b, months).isoformat(), "subject": who, "evidence": [lb.id], "persist": "ui"}]
