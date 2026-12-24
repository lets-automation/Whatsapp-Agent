PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO settings VALUES ('automation_enabled', 'true');
CREATE TABLE IF NOT EXISTS contacts (
 id INTEGER PRIMARY KEY, whatsapp_id TEXT NOT NULL UNIQUE,
 language TEXT NOT NULL DEFAULT 'en', last_inbound REAL NOT NULL DEFAULT 0,
 created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
 contact_id INTEGER PRIMARY KEY REFERENCES contacts(id),
 state TEXT NOT NULL DEFAULT 'idle', generation INTEGER NOT NULL DEFAULT 0,
 expires_at REAL NOT NULL DEFAULT 0, reply_count INTEGER NOT NULL DEFAULT 0,
 history_start INTEGER NOT NULL DEFAULT 0, control_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
 event_key TEXT PRIMARY KEY, kind TEXT NOT NULL, received_at REAL NOT NULL,
 payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
 id INTEGER PRIMARY KEY, contact_id INTEGER NOT NULL REFERENCES contacts(id),
 event_key TEXT UNIQUE, provider_id TEXT UNIQUE, direction TEXT NOT NULL,
 text TEXT NOT NULL, message_type TEXT NOT NULL DEFAULT 'text',
 created_at REAL NOT NULL, media TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS messages_contact ON messages(contact_id, id);
CREATE TABLE IF NOT EXISTS jobs (
 id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),
 contact_id INTEGER NOT NULL REFERENCES contacts(id), generation INTEGER NOT NULL,
 kind TEXT NOT NULL DEFAULT 'reply', state TEXT NOT NULL DEFAULT 'queued',
 created_at REAL NOT NULL, error TEXT
);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, id);
CREATE TABLE IF NOT EXISTS leads (
 contact_id INTEGER PRIMARY KEY REFERENCES contacts(id),
 name TEXT, business TEXT, industry TEXT, problem TEXT, service_interest TEXT,
 budget TEXT, timeline TEXT, email TEXT, next_step TEXT,
 evidence TEXT NOT NULL DEFAULT '{}', updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
 id TEXT PRIMARY KEY, job_id INTEGER UNIQUE REFERENCES jobs(id),
 contact_id INTEGER NOT NULL REFERENCES contacts(id), generation INTEGER NOT NULL,
 message_id INTEGER NOT NULL REFERENCES messages(id), kind TEXT NOT NULL DEFAULT 'bot',
 state TEXT NOT NULL DEFAULT 'ready', provider_id TEXT UNIQUE,
 attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0,
 created_at REAL NOT NULL, updated_at REAL NOT NULL, error TEXT
);
CREATE INDEX IF NOT EXISTS outbox_state ON outbox(state, next_attempt, created_at);
CREATE TABLE IF NOT EXISTS usage (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 provider TEXT NOT NULL, input_tokens INTEGER NOT NULL DEFAULT 0,
 output_tokens INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER NOT NULL,
 result TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
 id INTEGER PRIMARY KEY, contact_id INTEGER REFERENCES contacts(id),
 action TEXT NOT NULL, created_at REAL NOT NULL
);
-- Workspace CRM (additive): lifecycle status, tags, notes and booking state per contact.
CREATE TABLE IF NOT EXISTS crm (
 contact_id INTEGER PRIMARY KEY REFERENCES contacts(id),
 status TEXT NOT NULL DEFAULT 'new', tags TEXT NOT NULL DEFAULT '[]',
 notes TEXT NOT NULL DEFAULT '', booking_state TEXT NOT NULL DEFAULT '',
 updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS quick_replies (
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL, created_at REAL NOT NULL
);
-- The customer's preferred visit/appointment time, read from their own message.
CREATE TABLE IF NOT EXISTS booking_slots (
 contact_id INTEGER PRIMARY KEY REFERENCES contacts(id),
 preferred TEXT NOT NULL, message_id INTEGER, excerpt TEXT NOT NULL DEFAULT '',
 updated_at REAL NOT NULL,
 visit_date TEXT, visit_time TEXT, pending_date TEXT, pending_time TEXT,
 stage TEXT NOT NULL DEFAULT ''
);
-- One enquiry per customer and business domain (knowledge pack).
CREATE TABLE IF NOT EXISTS enquiries (
 contact_id INTEGER NOT NULL REFERENCES contacts(id), pack TEXT NOT NULL,
 requirement TEXT NOT NULL DEFAULT '{}', offered TEXT NOT NULL DEFAULT '[]',
 handoff_reason TEXT NOT NULL DEFAULT '', handoff_text TEXT NOT NULL DEFAULT '',
 handoff_at REAL, lost_reason TEXT NOT NULL DEFAULT '',
 follow_up_on TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL,
 PRIMARY KEY (contact_id, pack)
);
PRAGMA user_version = 1;
