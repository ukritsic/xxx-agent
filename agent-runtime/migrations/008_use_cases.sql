-- Use cases move from code to the database, so an admin can add one in the web app.
CREATE TABLE use_cases (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     TEXT,                 -- NULL: built in, for every tenant
    name          TEXT NOT NULL,
    -- What this use case is for. The rules in agent/rules.md are added to it.
    instructions  TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX use_cases_name ON use_cases (tenant_id, lower(name));

CREATE TABLE use_case_tools (
    use_case_id  UUID NOT NULL REFERENCES use_cases (id) ON DELETE CASCADE,
    tool         TEXT NOT NULL REFERENCES tools (tool) ON DELETE CASCADE,
    PRIMARY KEY (use_case_id, tool)
);

-- Every chat of the use case can read these files.
CREATE TABLE use_case_files (
    use_case_id  UUID NOT NULL REFERENCES use_cases (id) ON DELETE CASCADE,
    file_id      UUID NOT NULL REFERENCES files (id) ON DELETE CASCADE,
    PRIMARY KEY (use_case_id, file_id)
);

-- The one that was in code. Its ID is DEFAULT_USE_CASE in runs/lifecycle.py.
INSERT INTO use_cases (id, name, instructions) VALUES (
    '00000000-0000-4000-8000-000000000001',
    'File assistant',
    'You answer questions about the files a user uploaded: you look things up in documents and you analyse spreadsheets.'
);
INSERT INTO use_case_tools (use_case_id, tool)
SELECT '00000000-0000-4000-8000-000000000001', 'files:' || name
FROM unnest(ARRAY['search_document', 'run_python', 'show_rows', 'web_search', 'web_fetch',
                  'save_report']) AS name;

ALTER TABLE conversations ADD COLUMN use_case_id UUID REFERENCES use_cases (id);
UPDATE conversations SET use_case_id = '00000000-0000-4000-8000-000000000001'
WHERE use_case = 'file_assistant';
ALTER TABLE conversations ALTER COLUMN use_case_id SET NOT NULL, DROP COLUMN use_case;

-- A run belongs to a chat, and a chat never changes its use case. From now on runs.tools holds
-- only the tools that both the user and the use case have, so a later edit cannot change a run.
ALTER TABLE runs DROP COLUMN use_case;
