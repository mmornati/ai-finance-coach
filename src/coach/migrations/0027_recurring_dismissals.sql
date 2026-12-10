-- recurring series the user says are NOT recurring (`coach recurring dismiss`): dropped by every detection
CREATE TABLE IF NOT EXISTS recurring_dismissals (
  id TEXT PRIMARY KEY,
  dismissed_at TEXT NOT NULL,
  note TEXT);
