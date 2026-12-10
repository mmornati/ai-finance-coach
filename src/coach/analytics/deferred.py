"""Deferred-debit cards: what a usual month had spent by this same day, and what the cards will still debit.

Both read the spending views' data (purchase date, ``Dataset.pending``); neither touches cash flow or balances' booking.
"""
from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass
from typing import Optional

from coach.analytics.averages import category_averages, pending_in, spending_txs
from coach.analytics.common import Result, Scope, div_cents
from coach.analytics.dataset import Dataset


def usual_by_category(ds: Dataset, scope: Optional[Scope], day: int) -> Optional[tuple[int, dict[str, int]]]:
    """(household total, per category) of the usual spending by day `day`, in cents; None without covered months."""
    months = category_averages(ds, scope).household_months
    if not months:
        return None
    ms = set(months)
    per: dict[str, int] = {}
    for t in spending_txs(ds, scope, with_pending=True):
        if t.spend_month in ms and not t.is_one_off and t.purchase_date.day <= day:
            per[t.category] = per.get(t.category, 0) - t.amount_c
    return div_cents(sum(per.values()), len(months)), {c: div_cents(v, len(months)) for c, v in per.items()}


def usual_to_date(ds: Dataset, scope: Optional[Scope], day: int, category: Optional[str] = None) -> Optional[int]:
    """Cents a usual month had spent by day `day`: run-rate spending (one-offs left out) with a purchase day <= `day`,
    averaged over the household's covered months (the months of the household average). None without such months."""
    got = usual_by_category(ds, scope, day)
    if got is None:
        return None
    return got[0] if category is None else got[1].get(category, 0)


@dataclass
class DeferredCard(Result):
    account: str
    pending_total_c: int
    n: int
    first: dt.date
    last: dt.date
    next_debit: Optional[dt.date]
    balance_c: Optional[int]
    left_after_c: Optional[int]
    balance_as_of: Optional[dt.date]


def _next_debit(today: dt.date, batch_day: int) -> dt.date:
    def clamp(y: int, m: int) -> dt.date:
        return dt.date(y, m, min(batch_day, calendar.monthrange(y, m)[1]))
    this = clamp(today.year, today.month)
    if this > today:
        return this
    return clamp(today.year + (today.month == 12), today.month % 12 + 1)


def deferred_summary(ds: Dataset, scope: Optional[Scope]) -> list[DeferredCard]:
    """One entry per deferred card account with purchases the bank has not debited yet."""
    batch = ds.deferred_accounts()
    by_acc: dict[str, list] = {}
    for t in pending_in(ds, scope):
        if t.account in batch:
            by_acc.setdefault(t.account, []).append(t)
    out = []
    for uid in sorted(by_acc, key=ds.label):
        rows = by_acc[uid]
        total = -sum(t.amount_c for t in rows)
        b = ds.balance_of(uid)
        out.append(DeferredCard(ds.label(uid), total, len(rows), min(t.purchase_date for t in rows),
                                max(t.purchase_date for t in rows), _next_debit(ds.today, batch[uid]),
                                b.amount_c if b else None, b.amount_c - total if b else None,
                                b.as_of if b else None))
    return out
