-- Files are shared within a tenant, so they are listed by tenant and no longer by owner.
CREATE INDEX files_tenant ON files (tenant_id, created_at DESC);
DROP INDEX files_owner;
