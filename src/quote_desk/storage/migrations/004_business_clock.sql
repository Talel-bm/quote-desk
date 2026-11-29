-- The simulated business clock: how many days the demo has been moved forward.
CREATE TABLE business_clock (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    offset_days INTEGER NOT NULL DEFAULT 0
);
INSERT INTO business_clock (id, offset_days) VALUES (1, 0);
