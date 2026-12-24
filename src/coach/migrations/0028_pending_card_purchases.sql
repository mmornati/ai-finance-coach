-- card purchases the bank lists as not yet debited, kept under a stable key so a correction survives the booking
CREATE TABLE IF NOT EXISTS pending_card_purchases (
  tx_key TEXT PRIMARY KEY,
  account_uid TEXT NOT NULL,
  purchase_date TEXT NOT NULL,
  amount REAL NOT NULL,
  currency TEXT,
  description TEXT,
  raw TEXT,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_pending_card_account ON pending_card_purchases(account_uid);
