-- =============================================================
-- PHASE: BEST PRACTICE INDEXES
--
-- Principles applied:
--   1. High-cardinality columns lead composite indexes
--   2. Composite indexes match common query patterns
--   3. Partial indexes for skewed boolean filters
--   4. FK columns indexed for join performance
--   5. Covering indexes where beneficial
--   6. No over-indexing — only what queries need
-- =============================================================

-- First, clean slate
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
-- CHAT: best indexes
-- =====================

-- Q6: recent chats for a user, ordered by last_message_at
-- High cardinality (created_by_id) leads, sorted by recency
CREATE INDEX best_chat_user_recent ON chat(created_by_id, last_message_at DESC NULLS LAST);

-- Q11: active non-archived chats — partial index skips archived rows entirely
CREATE INDEX best_chat_active ON chat(last_message_at DESC NULLS LAST)
    WHERE is_archived = false;

-- ==========================
-- CHAT MESSAGE: best indexes
-- ==========================

-- Q2, Q5: paginated messages for a chat, ordered by time
-- This is THE primary access pattern for a chat app
CREATE INDEX best_msg_chat_time ON chat_message(chat_id, created_at DESC);

-- Q3: latest message per chat (LATERAL subquery) — same index serves this

-- Q10: search within a chat (ILIKE still needs seq scan on content,
-- but this index lets PG narrow to chat_id first via index scan + filter)
-- Also serves Q12: top senders in a chat
CREATE INDEX best_msg_chat_sender ON chat_message(chat_id, sender_id, created_at DESC);

-- Q7: reply chain — partial index since most messages have NULL reply_to_id
CREATE INDEX best_msg_replies ON chat_message(reply_to_id)
    WHERE reply_to_id IS NOT NULL;

-- Q11: active chats with recent messages — needs to find messages by time
-- across all chats, filtered by is_deleted
CREATE INDEX best_msg_recent_active ON chat_message(created_at DESC)
    WHERE is_deleted = false;

-- Covering index for common message list query: avoid heap lookups
-- for the most frequent read pattern
CREATE INDEX best_msg_chat_covering ON chat_message(chat_id, created_at DESC)
    INCLUDE (sender_id, content, message_type, is_deleted);

-- ===================================
-- CHAT MESSAGE MEDIA: best indexes
-- ===================================

-- Q4, Q5, Q8: media lookups by message_id — essential FK index
CREATE INDEX best_media_message ON chat_message_media(message_id);

-- Q8: media gallery for a chat — need message_id + ordering
CREATE INDEX best_media_msg_time ON chat_message_media(message_id, created_at DESC);
