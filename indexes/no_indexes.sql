-- =============================================================
-- PHASE: NO INDEXES
-- Only PK indexes (auto) and FK constraints exist.
-- PostgreSQL does NOT auto-create indexes on FK columns.
-- This is the baseline — sequential scans will dominate.
-- =============================================================

-- Drop any previously created benchmark indexes
-- (PK indexes and UNIQUE constraints from migrations are untouched)

DO $$
DECLARE
    idx RECORD;
BEGIN
    FOR idx IN
        SELECT indexname, tablename
        FROM pg_indexes
        WHERE schemaname = 'public'
          AND tablename IN ('chat', 'chat_message', 'chat_message_media')
          AND indexname NOT LIKE '%_pkey'
          AND indexname NOT LIKE 'chat_external_id_key'
          AND indexname NOT LIKE 'chat_message_external_id_key'
          AND indexname NOT LIKE 'chat_message_media_external_id_key'
    LOOP
        EXECUTE format('DROP INDEX IF EXISTS %I', idx.indexname);
        RAISE NOTICE 'Dropped index: %', idx.indexname;
    END LOOP;
END $$;
