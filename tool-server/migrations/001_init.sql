-- Written by the save_report tool. The unique key makes a retried call harmless.
CREATE TABLE reports (
    id            UUID PRIMARY KEY,
    tenant_id     TEXT NOT NULL,
    user_id       TEXT NOT NULL,
    run_id        UUID NOT NULL,
    tool_call_id  TEXT NOT NULL,
    title         TEXT NOT NULL,
    body          TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (run_id, tool_call_id)
);
CREATE INDEX reports_owner ON reports (tenant_id, user_id, created_at DESC);
