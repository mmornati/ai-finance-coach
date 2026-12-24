"""Category of the card purchases the bank has not debited yet (``pending_card_purchases``).

They go through the same chain as a booked line (override, type rule, user label, regex rule, entity, memory
annotation, splits), parsed in memory: nothing is written to ``tx_enriched``. A purchase nothing decides borrows the
category of the latest booked purchase of the same merchant (the whole merchant key: a shared first word may be a
payment intermediary or an article), else it is uncategorized and goes to the review queue."""
from __future__ import annotations

import json
from pathlib import Path

from coach.classify.parsers import parse_tx
from coach.classify.parsers.common import RawTx, household
from coach.classify.rules import (entity_names, finalise_row, key_aliases, load_annotations, load_rules,
                                  mortgage_matchers, resolve, split_parts)

UNCATEGORIZED = "other.uncategorized"
PENDING_TAG = "pending"


def has_pending_table(con) -> bool:
    """False on a database whose migration 0028 has not run yet (``[db] auto_migrate = false``): read it as no pending purchase."""
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_card_purchases'").fetchone() is not None


def _merchant(key: str) -> str:
    """The merchant key without the word that introduces the purchase date of a booked card line: "CB SHOP FACT 021026" is
    keyed "SHOP FACT", the same purchase still pending "SHOP"."""
    return (key or "").removesuffix(" FACT")


def _history(booked) -> dict:
    """merchant key -> category of its latest categorised booked purchase."""
    by_key: dict[str, str] = {}
    for t in sorted(booked, key=lambda t: (t.date, t.key)):           # oldest first: the latest overwrites
        if t.amount_c < 0 and t.mkey and t.category != UNCATEGORIZED:
            by_key[_merchant(t.mkey)] = t.category
    return by_key


def categorised_pending(con, rules: dict | None = None, annotations: list[dict] | None = None,
                        memory_dir: Path | None = None, booked=()) -> list[dict]:
    """One dict per pending purchase with the keys :func:`coach.classify.rules.categorised` yields (split parts
    expanded the same way); ``tags`` always holds ``"pending"``. `booked`: the booked ``Tx`` list, for the merchant
    fallback. Purchases of accounts flagged ``exclude`` / ``needs_review`` are left out, as for booked lines."""
    if not has_pending_table(con):
        return []
    rules = load_rules() if rules is None else rules
    if annotations is None:
        if memory_dir is None:
            from coach.config import load_config
            memory_dir = load_config().memory_dir
        annotations = load_annotations(memory_dir)
    rows = con.execute("""SELECT p.tx_key, p.account_uid, p.purchase_date, p.amount, p.currency, p.description, p.raw,
                                 COALESCE(a.bank, s.aspsp_name), a.iban, a.cash_account_type, s.aspsp_country, a.purpose
                          FROM pending_card_purchases p
                          JOIN accounts a ON a.uid=p.account_uid AND a.exclude=0 AND a.needs_review=0
                          LEFT JOIN sessions s ON s.session_id=a.session_id
                          ORDER BY p.purchase_date, p.tx_key""").fetchall()
    if not rows:
        return []
    h = household(con, memory_dir)
    aliases, entity, splits = key_aliases(con), entity_names(con), split_parts(con)
    names = {k: n for k, n in con.execute("SELECT merchant_key, merchant_name FROM merchants")}
    mortgages = mortgage_matchers(memory_dir)
    by_key = _history(booked)
    fallback = lambda r: by_key.get(_merchant(r["key"]))          # noqa: E731
    out = []
    for key, uid, day, amount, cur, desc, raw, bank, iban, ctype, country, purpose in rows:
        try:
            raw_d = json.loads(raw) if raw else None
        except ValueError:
            raw_d = None
        p = parse_tx(RawTx(desc or "", amount, day, cur or "EUR", "", "", ctype or "", bank or "", raw_d), h,
                     bank=bank, iban=iban, country=country)
        mkey = p["merchant_key"]
        cat, src = resolve(con, key, p["tx_type"], mkey, rules, linked=False, purpose=purpose, amount=amount)
        mname = names.get(mkey) or p["merchant_raw"]
        r = dict(tx_key=key, date=day, amount=amount, type=p["tx_type"], key=mkey, merchant=mname,
                 entity=entity.get(mkey) or mname, category=cat, source=src, desc=desc, op_date=p["op_date"],
                 aliases=tuple(aliases.get(key, ())), account=uid, bank=bank, purpose=purpose, splits=splits.get(key))
        out.extend(finalise_row(r, annotations, mortgages, fallback, (PENDING_TAG,)))
    return out


def parsed_pending(con, tx_key: str, memory_dir: Path | None = None) -> dict | None:
    """One pending purchase as the parser reads it (``tx_type``, ``op_date``, ``merchant_raw``, ``merchant_key``) with the
    account facts the explanation needs, or None when `tx_key` is not a pending purchase."""
    if not has_pending_table(con):
        return None
    row = con.execute("""SELECT p.account_uid, p.purchase_date, p.amount, p.currency, p.description, p.raw,
                                COALESCE(a.bank, s.aspsp_name), a.iban, a.cash_account_type, s.aspsp_country, a.purpose,
                                COALESCE(a.label, a.name, a.uid)
                         FROM pending_card_purchases p JOIN accounts a ON a.uid=p.account_uid
                         LEFT JOIN sessions s ON s.session_id=a.session_id WHERE p.tx_key=?""", (tx_key,)).fetchone()
    if not row:
        return None
    uid, day, amount, cur, desc, raw, bank, iban, ctype, country, purpose, label = row
    try:
        raw_d = json.loads(raw) if raw else None
    except ValueError:
        raw_d = None
    p = parse_tx(RawTx(desc or "", amount, day, cur or "EUR", "", "", ctype or "", bank or "", raw_d), household(con, memory_dir),
                 bank=bank, iban=iban, country=country)
    return dict(date=day, amount=amount, desc=desc, tx_type=p["tx_type"], op_date=p["op_date"], merchant_raw=p["merchant_raw"],
                merchant_key=p["merchant_key"], purpose=purpose, bank=bank, account_label=label)
