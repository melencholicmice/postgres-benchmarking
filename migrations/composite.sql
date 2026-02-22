-- =============================================================
-- EXPERIMENT: COMPOSITE (internal BIGINT PK + external TEXT id)
-- Internal int for joins/FKs, external text for API lookups
-- =============================================================

DROP TABLE IF EXISTS chat_message_media CASCADE;
DROP TABLE IF EXISTS chat_message CASCADE;
DROP TABLE IF EXISTS chat CASCADE;

-- ----- CHAT -----
CREATE TABLE chat (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    external_id     TEXT NOT NULL UNIQUE,
    title           VARCHAR(255) NOT NULL,
    chat_type       VARCHAR(20) NOT NULL CHECK (chat_type IN ('direct', 'group', 'channel')),
    created_by_id   BIGINT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_message_at TIMESTAMPTZ,
    is_archived     BOOLEAN NOT NULL DEFAULT false,
    participant_count INTEGER NOT NULL DEFAULT 0,
    description     TEXT,
    metadata        JSONB DEFAULT '{}'::jsonb
);

-- ----- CHAT MESSAGE -----
CREATE TABLE chat_message (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    external_id     TEXT NOT NULL UNIQUE,
    chat_id         BIGINT NOT NULL REFERENCES chat(id),
    sender_id       BIGINT NOT NULL,
    content         TEXT NOT NULL,
    message_type    VARCHAR(20) NOT NULL CHECK (message_type IN ('text', 'image', 'video', 'file', 'system')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    is_edited       BOOLEAN NOT NULL DEFAULT false,
    is_deleted      BOOLEAN NOT NULL DEFAULT false,
    reply_to_id     BIGINT REFERENCES chat_message(id),
    metadata        JSONB DEFAULT '{}'::jsonb
);

-- ----- CHAT MESSAGE MEDIA -----
CREATE TABLE chat_message_media (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    external_id     TEXT NOT NULL UNIQUE,
    message_id      BIGINT NOT NULL REFERENCES chat_message(id),
    media_type      VARCHAR(20) NOT NULL CHECK (media_type IN ('image', 'video', 'audio', 'document')),
    url             TEXT NOT NULL,
    file_name       VARCHAR(255) NOT NULL,
    file_size_bytes BIGINT NOT NULL,
    mime_type       VARCHAR(100) NOT NULL,
    width           INTEGER,
    height          INTEGER,
    duration_seconds NUMERIC(10,2),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
