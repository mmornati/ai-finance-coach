"""Card purchases the bank lists as not yet debited: stored under a stable `pnd_` key so a user's correction can follow
the purchase to its booked line, and settled (or dropped when the authorisation vanishes) at each sync."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import date

from coach.analytics.dataset import _BATCH_MIN_LAG_DAYS, fact_date
from coach.ingest.fingerprint import replace_tx_key
from coach.ingest.sync import _amount, _description


def _purchase_date(raw: dict) -> str | None:
    return raw.get("transaction_date") or raw.get("value_date") or None


def pending_key(uid: str, raw: dict, n: int = 0) -> str:
    ref = raw.get("transaction_id") or raw.get("entry_reference")
    if ref:
        parts = [uid, str(ref)]
    else:
        amount, _ = _amount(raw)
        parts = [uid, str(_purchase_date(raw)), f"{amount:.2f}", _description(raw), str(n)]
    return "pnd_" + hashlib.sha1("|".join(parts).encode()).hexdigest()


def _entries(uid: str, raws: list[dict]):
    """(key, raw, amount, currency, day, description) of the storable debits: refunds and dateless entries are skipped."""
    seen: Counter = Counter()
    for raw in raws:
        amount, cur = _amount(raw)
        day = _purchase_date(raw)
        if amount >= 0 or not day:
            continue
        try:
            date.fromisoformat(day)
        except (TypeError, ValueError):
            continue
        desc = _description(raw)
        ident = (day, amount, desc)
        n = seen[ident]
        seen[ident] += 1
        yield pending_key(uid, raw, n), raw, amount, cur, day, desc


def pending_keys(uid: str, raws: list[dict]) -> set[str]:
    return {e[0] for e in _entries(uid, raws)}


def store_pending(con, uid: str, raws: list[dict], now: str) -> int:
    """Upsert this sync's pending debits; returns how many rows were stored."""
    stored = 0
    for key, raw, amount, cur, day, desc in _entries(uid, raws):
        con.execute(
            "INSERT INTO pending_card_purchases(tx_key, account_uid, purchase_date, amount, currency, description, "
            "raw, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(tx_key) DO UPDATE SET last_seen=excluded.last_seen, raw=excluded.raw, "
            "purchase_date=excluded.purchase_date, amount=excluded.amount, description=excluded.description",
            (key, uid, day, amount, cur, desc, json.dumps(raw), now, now))
        stored += 1
    return stored


def _booked_merchant_key(con, key: str, memory_dir=None) -> str:
    """The merchant key of a booked line: its ``tx_enriched`` row, else parsed now (a sync settles before it normalises)."""
    row = con.execute("SELECT merchant_key FROM tx_enriched WHERE tx_key=?", (key,)).fetchone()
    if row:
        return row[0] or ""
    from coach.classify.parsers import parse_tx
    from coach.classify.parsers.common import RawTx, household
    t = con.execute("""SELECT t.description, t.amount, t.booking_date, t.currency, t.counterparty, t.bank_tx_code, t.raw,
                              a.cash_account_type, COALESCE(a.bank, s.aspsp_name), a.iban, s.aspsp_country
                       FROM transactions t JOIN accounts a ON a.uid=t.account_uid
                       LEFT JOIN sessions s ON s.session_id=a.session_id WHERE t.tx_key=?""", (key,)).fetchone()
    if not t:
        return ""
    try:
        raw_d = json.loads(t[6]) if t[6] else None
    except ValueError:
        raw_d = None
    p = parse_tx(RawTx(t[0] or "", t[1], t[2] or "", t[3] or "EUR", t[4] or "", t[5] or "", t[7] or "", t[8] or "", raw_d),
                 household(con, memory_dir), bank=t[8], iban=t[9], country=t[10])
    return p["merchant_key"] or ""


def _carry_merchant_label(con, pkey: str, bkey: str, memory_dir=None) -> None:
    """A merchant fix made on a pending purchase is keyed on its pending merchant key ("SHOP"), while the booked line
    ("CB SHOP FACT 021026") parses to another one ("SHOP FACT"). Give the booked key the same decision: the user's label
    of the pending key, or the category of the memory annotation that matches the pending key by merchant. A user label
    already on the booked key is never overwritten."""
    import re
    from coach.classify import corrections
    from coach.classify.pending import parsed_pending
    from coach.classify.rules import annotation_for, load_annotations
    pp = parsed_pending(con, pkey, memory_dir)
    pk = pp["merchant_key"] if pp else ""
    bk = _booked_merchant_key(con, bkey, memory_dir)
    if not pk or not bk or pk == bk:
        return
    if con.execute("SELECT 1 FROM merchants WHERE merchant_key=? AND source='user'", (bk,)).fetchone():
        return
    label = con.execute("SELECT category, merchant_name FROM merchants WHERE merchant_key=? AND source='user'", (pk,)).fetchone()
    if label:
        corrections.correct_merchant(con, bk, label[0], name=label[1], exact=True, commit=False, listed=True)
        return
    if memory_dir is None:                       # no memory directory given: no annotations (never the real one)
        return
    ann = annotation_for(load_annotations(memory_dir), pkey, pk, pp["desc"], pp["date"], pp["amount"])
    rx = ((ann or {}).get("match") or {}).get("merchant_key")
    if ann and ann.get("category") and rx and not re.search(rx, bk, re.I):
        corrections.correct_merchant(con, bk, ann["category"], exact=True, commit=False, listed=True)


def settle_pending(con, uid: str, seen_keys: set[str], memory_dir=None, date_from: str | None = None) -> dict[str, int]:
    """A pending purchase the bank no longer lists is either booked or cancelled. `seen_keys` = the pending keys of this
    sync: those rows are left alone. An unlisted row settles onto a booked line first seen no earlier than the row
    itself (same amount, purchase date within a day, one-to-one, oldest first). Otherwise it is dropped (cancelled) only
    when this response could have listed it: `date_from` is None (a full sync covers every date) or the purchase date is
    on or after it, or a later card statement batch on the account carries a purchase date on or after it (that batch
    closed its cycle). Else it is kept as it is, with its corrections: a narrow window says nothing about older entries."""
    rows = [r for r in con.execute(
        "SELECT tx_key, purchase_date, amount, first_seen FROM pending_card_purchases WHERE account_uid=? "
        "ORDER BY purchase_date, first_seen, tx_key", (uid,)) if r[0] not in seen_keys]
    booked, closed = [], ""                      # closed: the latest purchase date a statement batch carries
    for key, bdate, amount, desc, seen in con.execute(
            "SELECT tx_key, booking_date, amount, COALESCE(description,''), first_seen FROM transactions "
            "WHERE account_uid=? AND amount<0 ORDER BY booking_date, tx_key", (uid,)):
        try:
            b = date.fromisoformat(bdate)
        except (TypeError, ValueError):
            continue
        f = fact_date(desc, b)
        booked.append((key, f or b, round(amount, 2), seen or ""))
        if f and (b - f).days > _BATCH_MIN_LAG_DAYS:
            closed = max(closed, f.isoformat())
    # a booked line an earlier pending purchase already settled stays claimed
    claimed = {r[0] for r in con.execute("SELECT new_key FROM tx_key_remap WHERE reason=?",
                                         ("pending card purchase booked",))}
    out = {"booked": 0, "dropped": 0, "kept": 0}
    for pkey, pday, pamount, pseen in rows:
        pd = date.fromisoformat(pday)
        match = next((k for k, d, a, fs in booked if k not in claimed and a == round(pamount, 2)
                      and abs((d - pd).days) <= 1 and fs >= pseen), None)
        if match:
            claimed.add(match)
            # replace_tx_key overwrites the remap row of a reused pending key: park the earlier one under its own
            # old_key so the booked line it settled stays claimed
            con.execute("UPDATE tx_key_remap SET old_key = old_key || '>' || new_key WHERE old_key=? AND reason=?",
                        (pkey, "pending card purchase booked"))
            _carry_merchant_label(con, pkey, match, memory_dir)
            replace_tx_key(con, pkey, match, reason="pending card purchase booked")
            con.execute("DELETE FROM pending_card_purchases WHERE tx_key=?", (pkey,))
            out["booked"] += 1
        elif date_from is None or pday >= date_from or closed >= pday:
            for t in ("tx_overrides", "tx_splits", "tx_person"):
                con.execute(f"DELETE FROM {t} WHERE tx_key=?", (pkey,))
            con.execute("DELETE FROM pending_card_purchases WHERE tx_key=?", (pkey,))
            out["dropped"] += 1
        else:
            out["kept"] += 1
    return out
