-- When a quote reached the inbox, so the inbox can say how long it has been waiting.
ALTER TABLE inbox_items ADD COLUMN created_at TEXT;
