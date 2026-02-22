import os
import random as _random
import string as _string
import time
import uuid
from contextlib import asynccontextmanager

import asyncpg
import uuid_utils
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

load_dotenv("/Users/User/dev/pg-exp/.env")

DATABASE_URL = os.environ["DATABASE_URL"]
EXPERIMENT_TYPE = os.environ["EXPERIMENT_TYPE"]
PORT = int(os.environ.get("PORT", "8080"))

pool: asyncpg.Pool | None = None


# ---------------------------------------------------------------------------
# Helpers — ID handling
# ---------------------------------------------------------------------------

def id_col() -> str:
    return "external_id" if EXPERIMENT_TYPE == "composite" else "id"


def parse_id(val: str):
    if EXPERIMENT_TYPE in ("uuid_v4", "uuid_v7"):
        return uuid.UUID(val)
    if EXPERIMENT_TYPE == "bigserial":
        return int(val)
    return val


def parse_fk_id(val: str):
    if EXPERIMENT_TYPE in ("uuid_v4", "uuid_v7"):
        return uuid.UUID(val)
    return int(val)


# ---------------------------------------------------------------------------
# Helpers — query execution (discard results, return only PG wall-clock time)
# ---------------------------------------------------------------------------

async def _exec(query: str, *args) -> JSONResponse:
    t0 = time.perf_counter_ns()
    await pool.fetch(query, *args)
    elapsed_us = (time.perf_counter_ns() - t0) / 1_000
    return JSONResponse({"query_us": round(elapsed_us, 1)})


async def _exec_row(query: str, *args) -> JSONResponse:
    t0 = time.perf_counter_ns()
    row = await pool.fetchrow(query, *args)
    elapsed_us = (time.perf_counter_ns() - t0) / 1_000
    if row is None:
        return JSONResponse({"query_us": round(elapsed_us, 1), "found": False}, status_code=404)
    return JSONResponse({"query_us": round(elapsed_us, 1), "found": True})


async def _exec_write(query: str, *args) -> JSONResponse:
    t0 = time.perf_counter_ns()
    result = await pool.execute(query, *args)
    elapsed_us = (time.perf_counter_ns() - t0) / 1_000
    return JSONResponse({"query_us": round(elapsed_us, 1), "command": result})


# ---------------------------------------------------------------------------
# Helpers — random data generation for writes
# ---------------------------------------------------------------------------

_ALNUM = _string.ascii_lowercase + _string.digits
_CHAT_TYPES = ["direct", "group", "channel"]
_MSG_TYPES = ["text", "image", "video", "file", "system"]
_MEDIA_TYPES = ["image", "video", "audio", "document"]
_MEDIA_EXT = {
    "image": ("jpg", "image/jpeg"),
    "video": ("mp4", "video/mp4"),
    "audio": ("mp3", "audio/mpeg"),
    "document": ("pdf", "application/pdf"),
}
_CONTENTS = [
    "Hey, how are you?", "Sounds good!", "Let me check on that.",
    "Thanks for the update!", "Can you send the file?", "Meeting at 3pm.",
    "On it!", "Done!", "I'll look into it.", "Great work on this!",
    "Need some help here.", "Ship it!", "Approved, go ahead.",
    "Can we reschedule?", "Just pushed the fix.", "LGTM!",
]


def _rand_alnum(n: int) -> str:
    return "".join(_random.choices(_ALNUM, k=n))


_TABLE_PREFIX = {"chat": "chat", "chat_message": "msg", "chat_message_media": "med"}


def _build_insert(table: str, cols: list[str], params: list) -> tuple[str, list]:
    """Prepend id or external_id based on experiment type, return (sql, params)."""
    final_cols = []
    final_params = []

    if EXPERIMENT_TYPE == "uuid_v7":
        final_cols.append("id")
        final_params.append(uuid_utils.uuid7())
    elif EXPERIMENT_TYPE == "composite":
        final_cols.append("external_id")
        final_params.append(f"{_TABLE_PREFIX[table]}_{_rand_alnum(12)}")

    final_cols.extend(cols)
    final_params.extend(params)

    placeholders = ", ".join(f"${i+1}" for i in range(len(final_cols)))
    sql = f"INSERT INTO {table} ({', '.join(final_cols)}) VALUES ({placeholders})"
    return sql, final_params


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(_app: FastAPI):
    global pool
    pool = await asyncpg.create_pool(DATABASE_URL, min_size=10, max_size=50)
    yield
    await pool.close()


app = FastAPI(lifespan=lifespan)


@app.exception_handler(ValueError)
async def _value_err(request: Request, exc: ValueError):
    return JSONResponse({"error": f"invalid parameter: {exc}"}, status_code=400)


@app.exception_handler(Exception)
async def _generic_err(request: Request, exc: Exception):
    return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/health")
async def health():
    return JSONResponse({"status": "ok"})


# ===================================================================
#  READ QUERIES  (Q1 – Q12)
# ===================================================================

@app.get("/q/chat-by-id")
async def chat_by_id(id: str):
    col = id_col()
    return await _exec_row(
        f"SELECT * FROM chat WHERE {col} = $1", parse_id(id),
    )


@app.get("/q/chat-messages")
async def chat_messages(chat_id: str, offset: int = 0):
    return await _exec(
        "SELECT * FROM chat_message "
        "WHERE chat_id = $1 AND is_deleted = false "
        "ORDER BY created_at DESC LIMIT 50 OFFSET $2",
        parse_fk_id(chat_id), offset,
    )


@app.get("/q/chat-with-latest-message")
async def chat_with_latest_message(id: str):
    col = id_col()
    return await _exec_row(
        f"SELECT c.*, "
        f"m.id AS last_msg_id, m.sender_id, "
        f"m.content AS last_msg_content, m.created_at AS last_msg_time "
        f"FROM chat c "
        f"LEFT JOIN LATERAL ("
        f"  SELECT id, sender_id, content, created_at "
        f"  FROM chat_message WHERE chat_id = c.id "
        f"  ORDER BY created_at DESC LIMIT 1"
        f") m ON true "
        f"WHERE c.{col} = $1",
        parse_id(id),
    )


@app.get("/q/message-with-media")
async def message_with_media(id: str):
    col = id_col()
    return await _exec_row(
        f"SELECT m.*, "
        f"COALESCE(json_agg(json_build_object("
        f"  'id', mm.id, 'media_type', mm.media_type, 'url', mm.url, "
        f"  'file_name', mm.file_name, 'file_size_bytes', mm.file_size_bytes, "
        f"  'width', mm.width, 'height', mm.height"
        f")) FILTER (WHERE mm.id IS NOT NULL), '[]'::json) AS media "
        f"FROM chat_message m "
        f"LEFT JOIN chat_message_media mm ON mm.message_id = m.id "
        f"WHERE m.{col} = $1 "
        f"GROUP BY m.id",
        parse_id(id),
    )


@app.get("/q/chat-messages-with-media")
async def chat_messages_with_media(chat_id: str, offset: int = 0):
    return await _exec(
        "SELECT m.id, m.sender_id, m.content, m.message_type, m.created_at, "
        "COALESCE(json_agg(json_build_object("
        "  'id', mm.id, 'media_type', mm.media_type, 'url', mm.url, "
        "  'file_name', mm.file_name, 'file_size_bytes', mm.file_size_bytes, "
        "  'width', mm.width, 'height', mm.height"
        ")) FILTER (WHERE mm.id IS NOT NULL), '[]'::json) AS media "
        "FROM chat_message m "
        "LEFT JOIN chat_message_media mm ON mm.message_id = m.id "
        "WHERE m.chat_id = $1 AND m.is_deleted = false "
        "GROUP BY m.id, m.sender_id, m.content, m.message_type, m.created_at "
        "ORDER BY m.created_at DESC LIMIT 50 OFFSET $2",
        parse_fk_id(chat_id), offset,
    )


@app.get("/q/recent-chats-for-user")
async def recent_chats_for_user(user_id: str):
    return await _exec(
        "SELECT c.*, "
        "(SELECT content FROM chat_message WHERE chat_id = c.id "
        "ORDER BY created_at DESC LIMIT 1) AS preview "
        "FROM chat c "
        "WHERE c.created_by_id = $1 AND c.is_archived = false "
        "ORDER BY c.last_message_at DESC NULLS LAST LIMIT 20",
        parse_fk_id(user_id),
    )


@app.get("/q/reply-chain")
async def reply_chain(message_id: str):
    col = id_col()
    return await _exec(
        f"WITH RECURSIVE chain AS ("
        f"  SELECT * FROM chat_message WHERE {col} = $1 "
        f"  UNION ALL "
        f"  SELECT m.* FROM chat_message m "
        f"  JOIN chain c ON c.reply_to_id = m.id"
        f") SELECT * FROM chain",
        parse_id(message_id),
    )


@app.get("/q/chat-media-gallery")
async def chat_media_gallery(chat_id: str, offset: int = 0):
    return await _exec(
        "SELECT mm.*, m.sender_id "
        "FROM chat_message_media mm "
        "JOIN chat_message m ON mm.message_id = m.id "
        "WHERE m.chat_id = $1 AND m.is_deleted = false "
        "ORDER BY mm.created_at DESC LIMIT 50 OFFSET $2",
        parse_fk_id(chat_id), offset,
    )


@app.get("/q/chat-statistics")
async def chat_statistics(chat_id: str):
    col = id_col()
    return await _exec_row(
        f"SELECT c.id, c.title, c.participant_count, "
        f"COUNT(DISTINCT m.id) AS total_messages, "
        f"COUNT(DISTINCT m.sender_id) AS unique_senders, "
        f"COUNT(DISTINCT mm.id) AS total_media, "
        f"COALESCE(SUM(mm.file_size_bytes), 0) AS total_media_bytes, "
        f"MAX(m.created_at) AS last_activity "
        f"FROM chat c "
        f"LEFT JOIN chat_message m ON m.chat_id = c.id "
        f"LEFT JOIN chat_message_media mm ON mm.message_id = m.id "
        f"WHERE c.{col} = $1 "
        f"GROUP BY c.id, c.title, c.participant_count",
        parse_id(chat_id),
    )


@app.get("/q/search-messages")
async def search_messages(chat_id: str, term: str):
    return await _exec(
        "SELECT m.id, m.sender_id, m.content, m.created_at, m.message_type "
        "FROM chat_message m "
        "WHERE m.chat_id = $1 "
        "AND m.content ILIKE '%' || $2 || '%' "
        "AND m.is_deleted = false "
        "ORDER BY m.created_at DESC LIMIT 20",
        parse_fk_id(chat_id), term,
    )


@app.get("/q/active-chats")
async def active_chats():
    return await _exec(
        "SELECT c.id, c.title, c.chat_type, c.participant_count, "
        "COUNT(m.id) AS recent_message_count "
        "FROM chat c "
        "JOIN chat_message m ON m.chat_id = c.id "
        "WHERE c.is_archived = false "
        "AND m.created_at > now() - INTERVAL '24 hours' "
        "AND m.is_deleted = false "
        "GROUP BY c.id, c.title, c.chat_type, c.participant_count "
        "ORDER BY recent_message_count DESC LIMIT 20",
    )


@app.get("/q/top-senders")
async def top_senders(chat_id: str):
    return await _exec(
        "SELECT m.sender_id, COUNT(*) AS message_count, "
        "COUNT(DISTINCT mm.id) AS media_count, "
        "MAX(m.created_at) AS last_message_at "
        "FROM chat_message m "
        "LEFT JOIN chat_message_media mm ON mm.message_id = m.id "
        "WHERE m.chat_id = $1 AND m.is_deleted = false "
        "GROUP BY m.sender_id "
        "ORDER BY message_count DESC LIMIT 10",
        parse_fk_id(chat_id),
    )


# ===================================================================
#  WRITE QUERIES  (W1 – W8)
# ===================================================================

# ---------------------------------------------------------------------------
# W1 – insert a new chat
# ---------------------------------------------------------------------------

@app.post("/w/insert-chat")
async def insert_chat(user_id: str):
    sql, params = _build_insert("chat",
        ["title", "chat_type", "created_by_id", "participant_count", "description"],
        [
            f"Chat {_rand_alnum(8)}",
            _random.choice(_CHAT_TYPES),
            parse_fk_id(user_id),
            _random.randint(2, 100),
            f"Benchmark-created chat {_rand_alnum(6)}",
        ],
    )
    return await _exec_write(sql, *params)


# ---------------------------------------------------------------------------
# W2 – insert a new message into a chat
# ---------------------------------------------------------------------------

@app.post("/w/insert-message")
async def insert_message(chat_id: str, user_id: str):
    sql, params = _build_insert("chat_message",
        ["chat_id", "sender_id", "content", "message_type"],
        [
            parse_fk_id(chat_id),
            parse_fk_id(user_id),
            _random.choice(_CONTENTS),
            _random.choice(_MSG_TYPES),
        ],
    )
    return await _exec_write(sql, *params)


# ---------------------------------------------------------------------------
# W3 – insert a media attachment for a message
# ---------------------------------------------------------------------------

@app.post("/w/insert-media")
async def insert_media(message_id: str):
    mtype = _random.choice(_MEDIA_TYPES)
    ext, mime = _MEDIA_EXT[mtype]
    sql, params = _build_insert("chat_message_media",
        ["message_id", "media_type", "url", "file_name", "file_size_bytes", "mime_type"],
        [
            parse_fk_id(message_id),
            mtype,
            f"https://cdn.example.com/media/{_rand_alnum(12)}.{ext}",
            f"upload_{_rand_alnum(8)}.{ext}",
            _random.randint(10_000, 25_000_000),
            mime,
        ],
    )
    return await _exec_write(sql, *params)


# ---------------------------------------------------------------------------
# W4 – edit a message (update content + set is_edited)
# ---------------------------------------------------------------------------

@app.post("/w/edit-message")
async def edit_message(id: str):
    col = id_col()
    return await _exec_write(
        f"UPDATE chat_message "
        f"SET content = $2, is_edited = true, updated_at = now() "
        f"WHERE {col} = $1 AND is_deleted = false",
        parse_id(id),
        f"Edited: {_random.choice(_CONTENTS)}",
    )


# ---------------------------------------------------------------------------
# W5 – soft-delete a message
# ---------------------------------------------------------------------------

@app.post("/w/soft-delete-message")
async def soft_delete_message(id: str):
    col = id_col()
    return await _exec_write(
        f"UPDATE chat_message "
        f"SET is_deleted = true, updated_at = now() "
        f"WHERE {col} = $1",
        parse_id(id),
    )


# ---------------------------------------------------------------------------
# W6 – archive a chat
# ---------------------------------------------------------------------------

@app.post("/w/archive-chat")
async def archive_chat(id: str):
    col = id_col()
    return await _exec_write(
        f"UPDATE chat "
        f"SET is_archived = true, updated_at = now() "
        f"WHERE {col} = $1",
        parse_id(id),
    )


# ---------------------------------------------------------------------------
# W7 – touch chat timestamp (simulates "new message arrived")
# ---------------------------------------------------------------------------

@app.post("/w/update-chat-timestamp")
async def update_chat_timestamp(id: str):
    col = id_col()
    return await _exec_write(
        f"UPDATE chat "
        f"SET last_message_at = now(), updated_at = now() "
        f"WHERE {col} = $1",
        parse_id(id),
    )


# ---------------------------------------------------------------------------
# W8 – hard-delete a media row
# ---------------------------------------------------------------------------

@app.post("/w/delete-media")
async def delete_media(id: str):
    col = id_col()
    return await _exec_write(
        f"DELETE FROM chat_message_media WHERE {col} = $1",
        parse_id(id),
    )


# ===================================================================
#  SETUP — sample IDs for k6
# ===================================================================

@app.get("/setup/sample-ids")
async def sample_ids():
    col = id_col()
    is_composite = EXPERIMENT_TYPE == "composite"

    async with pool.acquire() as conn:
        chat_id_rows = await conn.fetch(
            f"SELECT {col}::text AS pid FROM chat ORDER BY random() LIMIT 1000"
        )
        chat_ids = [r["pid"] for r in chat_id_rows]

        if is_composite:
            internal_rows = await conn.fetch(
                "SELECT id::text AS iid FROM chat ORDER BY random() LIMIT 1000"
            )
            chat_ids_internal = [r["iid"] for r in internal_rows]
        else:
            chat_ids_internal = list(chat_ids)

        msg_rows = await conn.fetch(
            f"SELECT {col}::text AS pid FROM chat_message "
            f"ORDER BY random() LIMIT 1000"
        )
        message_ids = [r["pid"] for r in msg_rows]

        if is_composite:
            msg_int_rows = await conn.fetch(
                "SELECT id::text AS iid FROM chat_message ORDER BY random() LIMIT 1000"
            )
            message_ids_internal = [r["iid"] for r in msg_int_rows]
        else:
            message_ids_internal = list(message_ids)

        reply_rows = await conn.fetch(
            f"SELECT {col}::text AS pid FROM chat_message "
            f"WHERE reply_to_id IS NOT NULL ORDER BY random() LIMIT 500"
        )
        message_ids_with_replies = [r["pid"] for r in reply_rows]

        media_msg_rows = await conn.fetch(
            f"SELECT m.{col}::text AS pid FROM chat_message m "
            f"WHERE EXISTS ("
            f"  SELECT 1 FROM chat_message_media mm WHERE mm.message_id = m.id"
            f") ORDER BY random() LIMIT 500"
        )
        message_ids_with_media = [r["pid"] for r in media_msg_rows]

        media_rows = await conn.fetch(
            f"SELECT {col}::text AS pid FROM chat_message_media "
            f"ORDER BY random() LIMIT 500"
        )
        media_ids = [r["pid"] for r in media_rows]

        user_rows = await conn.fetch(
            "SELECT sender_id::text AS uid FROM "
            "(SELECT DISTINCT sender_id FROM chat_message) sub "
            "ORDER BY random() LIMIT 500"
        )
        user_ids = [r["uid"] for r in user_rows]

    return JSONResponse({
        "chat_ids": chat_ids,
        "chat_ids_internal": chat_ids_internal,
        "message_ids": message_ids,
        "message_ids_internal": message_ids_internal,
        "message_ids_with_replies": message_ids_with_replies,
        "message_ids_with_media": message_ids_with_media,
        "media_ids": media_ids,
        "user_ids": user_ids,
        "search_terms": [
            "hello", "meeting", "thanks", "please", "update",
            "check", "need", "done", "tomorrow", "great",
        ],
    })


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT)
