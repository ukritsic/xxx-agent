-- Runtime state: the source of truth for files, chats, runs and jobs.

CREATE TABLE files (
    id            UUID PRIMARY KEY,
    tenant_id     TEXT NOT NULL,
    owner_id      TEXT NOT NULL,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('pdf', 'text', 'excel')),
    size_bytes    BIGINT NOT NULL,
    sha256        TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'processing', 'ready', 'failed', 'deleted')),
    error         TEXT,
    -- Decided by ingestion: which tools can answer questions about this file.
    capabilities  TEXT[] NOT NULL DEFAULT '{}',
    details       JSONB NOT NULL DEFAULT '{}',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX files_owner ON files (tenant_id, owner_id, created_at DESC);

CREATE TABLE conversations (
    id          UUID PRIMARY KEY,
    tenant_id   TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    use_case    TEXT NOT NULL,
    title       TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE conversation_files (
    conversation_id  UUID NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    file_id          UUID NOT NULL REFERENCES files (id) ON DELETE CASCADE,
    PRIMARY KEY (conversation_id, file_id)
);

CREATE TABLE runs (
    id                UUID PRIMARY KEY,
    conversation_id   UUID NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    tenant_id         TEXT NOT NULL,
    user_id           TEXT NOT NULL,
    use_case          TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'queued'
                      CHECK (status IN ('queued', 'running', 'waiting_for_user', 'completed',
                                        'stopped_by_limit', 'failed', 'cancelled', 'expired')),
    stop_reason       TEXT,
    cancel_requested  BOOLEAN NOT NULL DEFAULT false,
    -- Model input as it was when the run started, so a resumed run sees the same prefix.
    context           JSONB,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at       TIMESTAMPTZ
);
-- Two answers can never interleave in one conversation.
CREATE UNIQUE INDEX one_active_run ON runs (conversation_id)
    WHERE status IN ('queued', 'running', 'waiting_for_user');

CREATE TABLE messages (
    id               UUID PRIMARY KEY,
    conversation_id  UUID NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    run_id           UUID NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    seq              INT NOT NULL,
    role             TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content          TEXT NOT NULL,
    citations        JSONB NOT NULL DEFAULT '[]',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (conversation_id, seq)
);

-- One row per completed model call or tool call: the checkpoint and the trace.
CREATE TABLE steps (
    run_id         UUID NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    seq            INT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('model', 'tool')),
    name           TEXT NOT NULL,
    tool_call_id   TEXT,
    content        JSONB NOT NULL,
    input_tokens   INT NOT NULL DEFAULT 0,
    output_tokens  INT NOT NULL DEFAULT 0,
    cost_usd       NUMERIC(12, 6) NOT NULL DEFAULT 0,
    duration_ms    INT NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, seq),
    UNIQUE (run_id, tool_call_id)
);

-- Short batches of tokens and progress, replayable after a disconnect.
CREATE TABLE run_events (
    run_id      UUID NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    seq         INT NOT NULL,
    type        TEXT NOT NULL,
    data        JSONB NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE approvals (
    id            UUID PRIMARY KEY,
    run_id        UUID NOT NULL REFERENCES runs (id) ON DELETE CASCADE,
    tool_call_id  TEXT NOT NULL,
    tool          TEXT NOT NULL,
    arguments     JSONB NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'approved', 'rejected', 'expired', 'cancelled')),
    expires_at    TIMESTAMPTZ NOT NULL,
    decided_at    TIMESTAMPTZ,
    UNIQUE (run_id, tool_call_id)
);

CREATE TABLE jobs (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind          TEXT NOT NULL CHECK (kind IN ('ingest', 'purge', 'run')),
    ref_id        UUID NOT NULL,
    status        TEXT NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'done', 'failed')),
    attempts      INT NOT NULL DEFAULT 0,
    available_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_token   UUID,
    lease_until   TIMESTAMPTZ,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX jobs_claimable ON jobs (available_at) WHERE status IN ('queued', 'running');
