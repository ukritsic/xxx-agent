-- Every tool the agent can have, and our policy for it. A tool that is not here does not exist
-- for the agent. A server's own description of its tool is never trusted for the policy.
CREATE TABLE tools (
    tool            TEXT PRIMARY KEY CHECK (tool ~ '^[^:]+:[^:]+$'),  -- "<server>:<tool>"
    needs_approval  BOOLEAN NOT NULL,   -- no default on purpose: somebody has to decide
    timeout_s       REAL NOT NULL DEFAULT 20 CHECK (timeout_s > 0)
);
-- The model calls a tool by its name alone, so two servers cannot offer the same one.
CREATE UNIQUE INDEX tools_name ON tools (split_part(tool, ':', 2));

INSERT INTO tools (tool, needs_approval, timeout_s) VALUES
    ('files:search_document', false, 20),
    ('files:run_python',      false, 90),
    ('files:show_rows',       false, 60),
    ('files:web_search',      false, 20),
    ('files:web_fetch',       false, 20),
    ('files:save_report',     true,  20);

-- The role "admin" has no rows in role_tools: auth.py gives it every tool of this table.
UPDATE members SET role = 'admin' WHERE email IN ('admin_t1@t1.example', 'admin_t2@t2.example');
