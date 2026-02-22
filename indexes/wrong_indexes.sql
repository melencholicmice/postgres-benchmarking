-- =============================================================
-- PHASE: WRONG INDEXES (anti-patterns)
--
-- Common mistakes:
--   1. Indexing low-cardinality columns alone (boolean, enum)
--   2. Composite indexes with low-cardinality column FIRST
--   3. Over-indexing: single-column index on every column
--   4. Missing covering columns
--   5. No partial indexes where they'd help
-- =============================================================

-- First, clean slate (drop non-PK/non-UNIQUE-constraint indexes)
DO $$
DECLARE
    idx RECORD;
BEGIN
    FOR idx IN
        SELECT indexname
        FROM pg_indexes
        WHERE schemaname = 'public'
          AND tablename IN ('chat', 'chat_message', 'chat_message_media')
          AND indexname NOT LIKE '%_pkey'
          AND indexname NOT LIKE 'chat_external_id_key'
          AND indexname NOT LIKE 'chat_message_external_id_key'
          AND indexname NOT LIKE 'chat_message_media_external_id_key'
    LOOP
        EXECUTE format('DROP INDEX IF EXISTS %I', idx.indexname);
    END LOOP;
END $$;

-- =====================
-- CHAT: wrong indexes
-- =====================

-- Anti-pattern: index on boolean (only 2 distinct values → useless selectivity)
CREATE INDEX wrong_chat_is_archived ON chat(is_archived);

-- Anti-pattern: index on low-cardinality enum alone
CREATE INDEX wrong_chat_chat_type ON chat(chat_type);

-- Anti-pattern: composite with low-cardinality column FIRST
-- Planner can't skip efficiently when leading column has 3 values
CREATE INDEX wrong_chat_type_created_by ON chat(chat_type, created_by_id);

-- Anti-pattern: index on column rarely filtered alone
CREATE INDEX wrong_chat_participant_count ON chat(participant_count);

-- Anti-pattern: redundant single-column when composite would serve better
CREATE INDEX wrong_chat_created_at ON chat(created_at);
CREATE INDEX wrong_chat_updated_at ON chat(updated_at);

-- ==========================
-- CHAT MESSAGE: wrong indexes
-- ==========================

-- Anti-pattern: boolean indexes
CREATE INDEX wrong_msg_is_deleted ON chat_message(is_deleted);
CREATE INDEX wrong_msg_is_edited ON chat_message(is_edited);

-- Anti-pattern: low-cardinality enum alone
CREATE INDEX wrong_msg_message_type ON chat_message(message_type);

-- Anti-pattern: composite with low cardinality FIRST (is_deleted before chat_id)
-- This means scanning all is_deleted=false rows across ALL chats before filtering
CREATE INDEX wrong_msg_deleted_chat ON chat_message(is_deleted, chat_id);

-- Anti-pattern: composite with enum first
CREATE INDEX wrong_msg_type_sender_chat ON chat_message(message_type, sender_id, chat_id);

-- Anti-pattern: index on content (huge text column, bloats index)
CREATE INDEX wrong_msg_content ON chat_message(content);

-- Anti-pattern: redundant single-column indexes instead of smart composites
CREATE INDEX wrong_msg_chat_id ON chat_message(chat_id);
CREATE INDEX wrong_msg_sender_id ON chat_message(sender_id);
CREATE INDEX wrong_msg_created_at ON chat_message(created_at);

-- ===================================
-- CHAT MESSAGE MEDIA: wrong indexes
-- ===================================

-- Anti-pattern: low-cardinality enum alone
CREATE INDEX wrong_media_media_type ON chat_message_media(media_type);

-- Anti-pattern: composite with low cardinality first
CREATE INDEX wrong_media_type_message ON chat_message_media(media_type, message_id);

-- Anti-pattern: index on large text columns
CREATE INDEX wrong_media_url ON chat_message_media(url);
CREATE INDEX wrong_media_file_name ON chat_message_media(file_name);

-- Anti-pattern: single-column indexes everywhere
CREATE INDEX wrong_media_file_size ON chat_message_media(file_size_bytes);
CREATE INDEX wrong_media_created_at ON chat_message_media(created_at);
