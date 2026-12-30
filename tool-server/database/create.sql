-- Gives the tool server its own database and login inside the runtime-db server. PostgreSQL runs
-- this once, on an empty volume. Running it again is safe.
\getenv password TOOLS_DB_PASSWORD
SELECT 'CREATE ROLE tools' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'tools') \gexec
ALTER ROLE tools LOGIN PASSWORD :'password';
SELECT 'CREATE DATABASE tools OWNER tools'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'tools') \gexec
-- By default every login may connect to every database.
REVOKE CONNECT ON DATABASE runtime, tools, postgres FROM PUBLIC;
