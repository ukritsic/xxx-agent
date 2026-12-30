-- Who may do what. OpenID only proves who somebody is: their verified email is looked up here.
CREATE TABLE role_tools (
    role  TEXT NOT NULL,
    tool  TEXT NOT NULL,            -- "<server>:<tool>"
    PRIMARY KEY (role, tool)
);

CREATE TABLE members (
    email       TEXT PRIMARY KEY CHECK (email = lower(email)),
    tenant_id   TEXT NOT NULL CHECK (tenant_id <> ''),   -- whose data they may reach
    role        TEXT NOT NULL,                           -- which tools the agent may use for them
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX members_tenant ON members (tenant_id);

INSERT INTO role_tools (role, tool) VALUES
    ('analyst', 'files:search_document'),
    ('analyst', 'files:run_python'),
    ('analyst', 'files:web_search'),
    ('analyst', 'files:web_fetch'),
    ('analyst', 'files:save_report'),
    ('reader',  'files:search_document');

-- The demo users in identity/realm.json. Nobody can own a real address that ends in .example.
INSERT INTO members (email, tenant_id, role) VALUES
    ('admin_t1@t1.example', 't1', 'analyst'),
    ('admin_t2@t2.example', 't2', 'analyst');
