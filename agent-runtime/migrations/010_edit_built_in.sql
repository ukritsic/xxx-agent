-- An admin can edit a built-in use case. The first change makes a version for their tenant, which
-- takes its place there. Other tenants keep the original.
ALTER TABLE use_cases
    ADD COLUMN replaces UUID REFERENCES use_cases (id),
    ADD CONSTRAINT use_cases_replaces_check CHECK (replaces IS NULL OR tenant_id IS NOT NULL);
CREATE UNIQUE INDEX use_cases_replaces ON use_cases (tenant_id, replaces);
