-- Supabase / PostgreSQL hardening for this app.
--
-- Run this in the Supabase SQL Editor AFTER the app has started once
-- against the database (so the users and checks tables exist), and
-- before real user data is stored. It is idempotent: running it
-- again is safe.
--
-- Why: the Flask app connects server-side with DATABASE_URL and does
-- its own authorization. Browser clients must never reach these
-- tables through Supabase's Data API (PostgREST) with the public
-- anon key or a signed-in authenticated role. Enabling row level
-- security with no public policies, and revoking table grants from
-- anon/authenticated, closes that path. The app's own database
-- connection (table owner) is unaffected.
--
-- Do NOT add permissive policies for anon/authenticated, and do not
-- use FORCE ROW LEVEL SECURITY here: the server-side app connection
-- is the trusted path and enforces per-user access in code.

DO $$
BEGIN
    IF to_regclass('public.users') IS NOT NULL THEN
        EXECUTE 'ALTER TABLE public.users ENABLE ROW LEVEL SECURITY';
        EXECUTE 'REVOKE ALL ON TABLE public.users FROM anon, authenticated';
    END IF;
    IF to_regclass('public.checks') IS NOT NULL THEN
        EXECUTE 'ALTER TABLE public.checks ENABLE ROW LEVEL SECURITY';
        EXECUTE 'REVOKE ALL ON TABLE public.checks FROM anon, authenticated';
    END IF;
END $$;

-- Identity/serial sequences behind the tables, if present.
DO $$
DECLARE
    seq regclass;
BEGIN
    FOR seq IN
        SELECT c.oid::regclass
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind = 'S'
          AND c.relname IN ('users_id_seq', 'checks_id_seq')
    LOOP
        EXECUTE format('REVOKE ALL ON SEQUENCE %s FROM anon, authenticated', seq);
    END LOOP;
END $$;

-- Any view in the exposed public schema must run with the caller's
-- permissions (security_invoker, PostgreSQL 15+), never the view
-- owner's, and must not be readable through the Data API roles.
DO $$
DECLARE
    view_name text;
BEGIN
    FOR view_name IN
        SELECT viewname FROM pg_views WHERE schemaname = 'public'
    LOOP
        BEGIN
            EXECUTE format(
                'ALTER VIEW public.%I SET (security_invoker = true)',
                view_name);
        EXCEPTION WHEN OTHERS THEN
            -- Older PostgreSQL without security_invoker: the REVOKE
            -- below still closes Data API access to the view.
            RAISE NOTICE 'security_invoker not set on view %: %',
                view_name, SQLERRM;
        END;
        EXECUTE format(
            'REVOKE ALL ON TABLE public.%I FROM anon, authenticated',
            view_name);
    END LOOP;
END $$;

-- Future tables created by the app owner in public must not become
-- Data API readable by default.
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    REVOKE ALL ON TABLES FROM anon, authenticated;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    REVOKE ALL ON SEQUENCES FROM anon, authenticated;

-- Verification (read-only): both tables should show rowsecurity =
-- true, and no policies should exist for anon/authenticated.
SELECT tablename, rowsecurity
FROM pg_tables
WHERE schemaname = 'public' AND tablename IN ('users', 'checks');

SELECT tablename, policyname, roles
FROM pg_policies
WHERE schemaname = 'public' AND tablename IN ('users', 'checks');
