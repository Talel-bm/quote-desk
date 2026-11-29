-- At most one outbox email per draft, enforced by the database itself (audit B1).
ALTER TABLE outbox ADD COLUMN draft_position INTEGER REFERENCES events(position);
CREATE UNIQUE INDEX outbox_one_per_draft ON outbox(quote_id, draft_position);
