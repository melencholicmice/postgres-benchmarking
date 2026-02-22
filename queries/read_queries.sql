-- =============================================================
-- 12 READ QUERIES — benchmarked in each experiment phase
--
-- Parameterized with $1, $2, etc.
-- The Python server and k6 script reference these by name (Q1–Q12).
-- =============================================================


-- Q1: Simple PK lookup on chat
-- Tests: PK index efficiency, row fetch
-- ---------------------------------------------------------------
-- name: get_chat_by_id
SELECT id, title, chat_type, created_by_id, created_at,
       updated_at, last_message_at, is_archived,
       participant_count, description, metadata
FROM chat
WHERE id = $1;


-- Q2: Paginated messages for a chat (most common query in any chat app)
-- Tests: composite index on (chat_id, created_at), pagination
-- ---------------------------------------------------------------
-- name: get_chat_messages_paginated
SELECT id, chat_id, sender_id, content, message_type,
       created_at, is_edited, is_deleted, reply_to_id
FROM chat_message
WHERE chat_id = $1
  AND is_deleted = false
ORDER BY created_at DESC
LIMIT 50 OFFSET $2;


-- Q3: Chat with its latest message (LATERAL join)
-- Tests: LATERAL subquery, index on (chat_id, created_at)
-- ---------------------------------------------------------------
-- name: get_chat_with_latest_message
SELECT c.id, c.title, c.chat_type, c.participant_count,
       m.id AS last_msg_id, m.sender_id AS last_msg_sender,
       m.content AS last_msg_content, m.created_at AS last_msg_time
FROM chat c
LEFT JOIN LATERAL (
    SELECT id, sender_id, content, created_at
    FROM chat_message
    WHERE chat_id = c.id
    ORDER BY created_at DESC
    LIMIT 1
) m ON true
WHERE c.id = $1;


-- Q4: Single message with all its media (1-to-many aggregation)
-- Tests: PK lookup + FK join + json_agg
-- ---------------------------------------------------------------
-- name: get_message_with_media
SELECT m.id, m.chat_id, m.sender_id, m.content, m.message_type,
       m.created_at, m.is_edited,
       COALESCE(json_agg(
           json_build_object(
               'id', mm.id, 'media_type', mm.media_type,
               'url', mm.url, 'file_name', mm.file_name,
               'file_size_bytes', mm.file_size_bytes,
               'width', mm.width, 'height', mm.height
           )
       ) FILTER (WHERE mm.id IS NOT NULL), '[]') AS media
FROM chat_message m
LEFT JOIN chat_message_media mm ON mm.message_id = m.id
WHERE m.id = $1
GROUP BY m.id;


-- Q5: Messages with media for a chat (three-table join, paginated)
-- Tests: two-level join, aggregation per row, pagination
-- ---------------------------------------------------------------
-- name: get_chat_messages_with_media
SELECT m.id, m.sender_id, m.content, m.message_type, m.created_at,
       COALESCE(json_agg(
           json_build_object(
               'id', mm.id, 'media_type', mm.media_type,
               'url', mm.url, 'file_name', mm.file_name
           )
       ) FILTER (WHERE mm.id IS NOT NULL), '[]') AS media
FROM chat_message m
LEFT JOIN chat_message_media mm ON mm.message_id = m.id
WHERE m.chat_id = $1
  AND m.is_deleted = false
GROUP BY m.id, m.sender_id, m.content, m.message_type, m.created_at
ORDER BY m.created_at DESC
LIMIT 50 OFFSET $2;


-- Q6: Recent chats for a user (inbox query)
-- Tests: index on (created_by_id, last_message_at), subquery
-- ---------------------------------------------------------------
-- name: get_recent_chats_for_user
SELECT c.id, c.title, c.chat_type, c.last_message_at,
       c.participant_count, c.is_archived,
       (SELECT content
        FROM chat_message
        WHERE chat_id = c.id
        ORDER BY created_at DESC
        LIMIT 1) AS preview
FROM chat c
WHERE c.created_by_id = $1
  AND c.is_archived = false
ORDER BY c.last_message_at DESC NULLS LAST
LIMIT 20;


-- Q7: Reply chain (recursive CTE walking up the reply tree)
-- Tests: recursive CTE, self-FK index, reply_to_id partial index
-- ---------------------------------------------------------------
-- name: get_reply_chain
WITH RECURSIVE chain AS (
    SELECT id, chat_id, sender_id, content, created_at, reply_to_id, 1 AS depth
    FROM chat_message
    WHERE id = $1

    UNION ALL

    SELECT m.id, m.chat_id, m.sender_id, m.content, m.created_at, m.reply_to_id, c.depth + 1
    FROM chat_message m
    INNER JOIN chain c ON m.id = c.reply_to_id
)
SELECT id, chat_id, sender_id, content, created_at, reply_to_id, depth
FROM chain
ORDER BY depth;


-- Q8: Media gallery for a chat (join through messages)
-- Tests: two-table join, index on message_id, pagination
-- ---------------------------------------------------------------
-- name: get_chat_media_gallery
SELECT mm.id, mm.media_type, mm.url, mm.file_name,
       mm.file_size_bytes, mm.width, mm.height,
       mm.duration_seconds, mm.created_at,
       m.sender_id
FROM chat_message_media mm
INNER JOIN chat_message m ON mm.message_id = m.id
WHERE m.chat_id = $1
  AND m.is_deleted = false
ORDER BY mm.created_at DESC
LIMIT 50 OFFSET $2;


-- Q9: Chat statistics (heavy aggregation across all 3 tables)
-- Tests: multi-table join, COUNT DISTINCT, SUM, MAX
-- ---------------------------------------------------------------
-- name: get_chat_statistics
SELECT
    c.id,
    c.title,
    c.participant_count,
    COUNT(DISTINCT m.id) AS total_messages,
    COUNT(DISTINCT m.sender_id) AS unique_senders,
    COUNT(DISTINCT mm.id) AS total_media,
    COALESCE(SUM(mm.file_size_bytes), 0) AS total_media_bytes,
    MAX(m.created_at) AS last_activity
FROM chat c
LEFT JOIN chat_message m ON m.chat_id = c.id
LEFT JOIN chat_message_media mm ON mm.message_id = m.id
WHERE c.id = $1
GROUP BY c.id, c.title, c.participant_count;


-- Q10: Search messages in a chat (text pattern match)
-- Tests: ILIKE scan, chat_id filter, how indexes help narrow first
-- ---------------------------------------------------------------
-- name: search_messages_in_chat
SELECT m.id, m.sender_id, m.content, m.created_at, m.message_type
FROM chat_message m
WHERE m.chat_id = $1
  AND m.content ILIKE '%' || $2 || '%'
  AND m.is_deleted = false
ORDER BY m.created_at DESC
LIMIT 20;


-- Q11: Active chats with recent message counts (dashboard query)
-- Tests: time-range filter, GROUP BY, JOIN, ORDER BY aggregate
-- ---------------------------------------------------------------
-- name: get_active_chats
SELECT c.id, c.title, c.chat_type, c.participant_count,
       COUNT(m.id) AS recent_message_count
FROM chat c
INNER JOIN chat_message m ON m.chat_id = c.id
WHERE c.is_archived = false
  AND m.created_at > now() - INTERVAL '24 hours'
  AND m.is_deleted = false
GROUP BY c.id, c.title, c.chat_type, c.participant_count
ORDER BY recent_message_count DESC
LIMIT 20;


-- Q12: Top senders in a chat (leaderboard query)
-- Tests: GROUP BY with JOIN, aggregate + sort
-- ---------------------------------------------------------------
-- name: get_top_senders_in_chat
SELECT
    m.sender_id,
    COUNT(*) AS message_count,
    COUNT(DISTINCT mm.id) AS media_count,
    MAX(m.created_at) AS last_message_at
FROM chat_message m
LEFT JOIN chat_message_media mm ON mm.message_id = m.id
WHERE m.chat_id = $1
  AND m.is_deleted = false
GROUP BY m.sender_id
ORDER BY message_count DESC
LIMIT 10;


-- =============================================================
-- 8 WRITE QUERIES (W1–W8)
-- =============================================================


-- W1: Insert a new chat
-- Tests: PK generation overhead (identity vs uuid), index maintenance
-- ---------------------------------------------------------------
-- name: insert_chat
INSERT INTO chat (title, chat_type, created_by_id, participant_count, description)
VALUES ($1, $2, $3, $4, $5);
-- uuid_v7 prepends: id = app-generated UUIDv7
-- composite prepends: external_id = app-generated text


-- W2: Insert a new message into a chat
-- Tests: FK lookup on chat_id, PK generation, index updates
-- ---------------------------------------------------------------
-- name: insert_message
INSERT INTO chat_message (chat_id, sender_id, content, message_type)
VALUES ($1, $2, $3, $4);


-- W3: Insert a media attachment for a message
-- Tests: FK lookup on message_id, PK generation
-- ---------------------------------------------------------------
-- name: insert_media
INSERT INTO chat_message_media (message_id, media_type, url, file_name, file_size_bytes, mime_type)
VALUES ($1, $2, $3, $4, $5, $6);


-- W4: Edit a message (update content, set is_edited flag)
-- Tests: PK/external_id lookup for UPDATE, index maintenance on updated columns
-- ---------------------------------------------------------------
-- name: edit_message
UPDATE chat_message
SET content = $2, is_edited = true, updated_at = now()
WHERE id = $1 AND is_deleted = false;


-- W5: Soft-delete a message
-- Tests: PK lookup for UPDATE, boolean column update, partial index impact
-- ---------------------------------------------------------------
-- name: soft_delete_message
UPDATE chat_message
SET is_deleted = true, updated_at = now()
WHERE id = $1;


-- W6: Archive a chat
-- Tests: PK lookup for UPDATE, partial index invalidation
-- ---------------------------------------------------------------
-- name: archive_chat
UPDATE chat
SET is_archived = true, updated_at = now()
WHERE id = $1;


-- W7: Touch chat timestamp (simulates "new message arrived")
-- Tests: PK lookup for UPDATE, index re-ordering on last_message_at
-- ---------------------------------------------------------------
-- name: update_chat_timestamp
UPDATE chat
SET last_message_at = now(), updated_at = now()
WHERE id = $1;


-- W8: Hard-delete a media row
-- Tests: PK lookup for DELETE, index entry removal
-- ---------------------------------------------------------------
-- name: delete_media
DELETE FROM chat_message_media WHERE id = $1;
