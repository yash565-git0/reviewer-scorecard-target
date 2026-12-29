-- Initialize non-superuser runtime role so PostgreSQL Row-Level Security (RLS)
-- policies are strictly enforced on all application queries.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user
            WITH LOGIN
            PASSWORD 'app_password'
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOBYPASSRLS
            NOINHERIT;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE ledgerflow TO app_user;
GRANT USAGE ON SCHEMA public TO app_user;
