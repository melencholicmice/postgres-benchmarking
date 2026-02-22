#!/usr/bin/env python3
"""Seed script for PostgreSQL primary-key benchmarking experiment.

Loads ~20M rows across 3 tables (chat, chat_message, chat_message_media)
using psycopg v3 COPY for maximum throughput.

Usage:
    python seed/seed.py --experiment-type bigserial \
        --db-url "postgresql://bench:bench_secret_2024@localhost:5432/pgbench"
"""

from __future__ import annotations

import argparse
import random
import string
import time
from datetime import datetime, timedelta, timezone

import psycopg
import uuid_utils

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

NUM_USERS = 50_000
BATCH_SIZE = 100_000

CHAT_TYPES = ["direct", "group", "channel"]
MESSAGE_TYPES = ["text", "image", "video", "file", "system"]
MESSAGE_TYPE_WEIGHTS = [0.70, 0.12, 0.06, 0.06, 0.06]
MEDIA_TYPES = ["image", "video", "audio", "document"]
MEDIA_EXT_MIME = {
    "image": ("jpg", "image/jpeg"),
    "video": ("mp4", "video/mp4"),
    "audio": ("mp3", "audio/mpeg"),
    "document": ("pdf", "application/pdf"),
}
METADATA_CHOICES = [
    '{"source": "web"}',
    '{"source": "mobile"}',
    '{"source": "desktop"}',
    '{"source": "api"}',
    '{"source": "web", "version": "2.1"}',
    '{"source": "mobile", "platform": "ios"}',
    '{"source": "mobile", "platform": "android"}',
]

MESSAGES = [
    "Hey, how's it going?",
    "Can you send me that file?",
    "Sure, I'll look into it.",
    "Thanks for the update!",
    "Let me check and get back to you.",
    "Sounds good to me.",
    "I'll be there in 10 minutes.",
    "Did you see the latest announcement?",
    "Great work on the presentation!",
    "Can we reschedule to tomorrow?",
    "I'm working on it right now.",
    "Please review when you get a chance.",
    "Happy birthday!",
    "The meeting is at 3pm.",
    "Got it, thanks!",
    "I agree with your proposal.",
    "Let's discuss this in the meeting.",
    "Can you clarify what you mean?",
    "I'll send the report by EOD.",
    "Looking forward to it!",
    "Sorry, I missed your message.",
    "That's a great idea!",
    "I'm not sure about that approach.",
    "Let me think about it.",
    "Could you share the link?",
    "Done! Let me know if you need anything else.",
    "I'll follow up with the team.",
    "No worries, take your time.",
    "The deadline is next Friday.",
    "We need to fix this ASAP.",
    "How about we meet at noon?",
    "I've updated the document.",
    "Please check the attached file.",
    "What do you think about the new design?",
    "I'll handle that.",
    "Can we push this to next week?",
    "Everything looks good!",
    "I have a question about the project.",
    "Let me know when you're free.",
    "I'm on my way.",
    "Can you help me with this?",
    "I'll take care of it.",
    "That works for me.",
    "Just finished the review.",
    "We should discuss priorities.",
    "I'm running a bit late.",
    "Perfect, thanks for letting me know.",
    "Do we have a backup plan?",
    "I've sent you an invite.",
    "Let's circle back on this.",
    "Any updates on the timeline?",
    "I'll ping you when it's ready.",
    "Noted. Will do.",
    "This is really helpful, thanks.",
    "Can we get more details?",
    "Looks like a bug in the system.",
    "I've escalated the issue.",
    "Approved! Go ahead.",
    "We need more testing on this.",
    "The client loved the demo.",
    "Let's set up a quick sync.",
    "I'm out of office tomorrow.",
    "Remind me to follow up on this.",
    "Which version are we using?",
    "I've merged the PR.",
    "Deployment is scheduled for tonight.",
    "Can you double-check the numbers?",
    "The API is returning errors.",
    "Fixed! Should be working now.",
    "Heads up, breaking change incoming.",
    "I'll write up a summary.",
    "Who's owning this task?",
    "Blocked on the external dependency.",
    "New release is out.",
    "Just a friendly reminder.",
    "All tests are passing now.",
    "I've added you to the channel.",
    "The server is back up.",
    "Need access to the staging env.",
    "Let's do a quick retro.",
    "Ship it!",
    "I updated the ticket.",
    "We hit our target this quarter!",
    "Can you review my branch?",
    "Logging off for today, see you tomorrow!",
    "The dashboard looks great.",
    "We should pair on this.",
    "Here's the link you asked for.",
    "I ran into an issue with the migration.",
    "On it!",
    "Let me grab the latest from main.",
    "We need to update the docs.",
    "Customer reported a regression.",
    "Hotfix deployed.",
    "I'll set up the meeting.",
    "Can you repro the issue?",
    "This is low priority for now.",
    "Let's keep this thread for updates.",
    "I'll be offline for the next hour.",
    "Thanks everyone, good session!",
    "Wrapping up for the day.",
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ALNUM = string.ascii_lowercase + string.digits


def elapsed(t0: float) -> str:
    s = time.time() - t0
    if s < 60:
        return f"{s:.1f}s"
    return f"{s / 60:.1f}m"


def rand_alnum(n: int) -> str:
    return "".join(random.choices(_ALNUM, k=n))


def make_ext_id(prefix: str) -> str:
    return f"{prefix}_{rand_alnum(10)}"


def gen_user_ids(exp: str) -> list:
    if exp in ("bigserial", "composite"):
        return list(range(1, NUM_USERS + 1))
    return [str(uuid_utils.uuid7()) for _ in range(NUM_USERS)]


def copy_batch(conn: psycopg.Connection, sql: str, rows: list[tuple]) -> None:
    with conn.cursor() as cur:
        with cur.copy(sql) as copy:
            for row in rows:
                copy.write_row(row)
    conn.commit()


# ---------------------------------------------------------------------------
# Column lists per table — order matches write_row tuples
# ---------------------------------------------------------------------------


def chat_cols(exp: str) -> list[str]:
    cols: list[str] = []
    if exp == "uuid_v7":
        cols.append("id")
    if exp == "composite":
        cols.append("external_id")
    cols += [
        "title", "chat_type", "created_by_id",
        "created_at", "updated_at", "last_message_at",
        "is_archived", "participant_count", "description", "metadata",
    ]
    return cols


def msg_cols(exp: str) -> list[str]:
    cols: list[str] = []
    if exp == "uuid_v7":
        cols.append("id")
    if exp == "composite":
        cols.append("external_id")
    cols += [
        "chat_id", "sender_id", "content", "message_type",
        "created_at", "updated_at",
        "is_edited", "is_deleted", "reply_to_id", "metadata",
    ]
    return cols


def media_cols(exp: str) -> list[str]:
    cols: list[str] = []
    if exp == "uuid_v7":
        cols.append("id")
    if exp == "composite":
        cols.append("external_id")
    cols += [
        "message_id", "media_type", "url", "file_name",
        "file_size_bytes", "mime_type",
        "width", "height", "duration_seconds", "created_at",
    ]
    return cols


def copy_sql(table: str, cols: list[str]) -> str:
    return f"COPY {table} ({', '.join(cols)}) FROM STDIN"


# ---------------------------------------------------------------------------
# Row generators
# ---------------------------------------------------------------------------


def gen_chat_row(
    exp: str, idx: int, user_ids: list,
    base_ts: datetime, span_s: int,
) -> tuple:
    created = base_ts + timedelta(seconds=random.randint(0, span_s))
    updated = created + timedelta(seconds=random.randint(0, 86400))
    last_msg = (
        updated + timedelta(seconds=random.randint(0, 3600))
        if random.random() < 0.8 else None
    )

    row: list = []
    if exp == "uuid_v7":
        row.append(str(uuid_utils.uuid7()))
    if exp == "composite":
        row.append(make_ext_id("chat"))
    row += [
        f"Chat {idx}",
        random.choice(CHAT_TYPES),
        random.choice(user_ids),
        created, updated, last_msg,
        random.random() < 0.05,
        random.randint(2, 200),
        f"Description for chat {idx}" if random.random() < 0.3 else None,
        random.choice(METADATA_CHOICES),
    ]
    return tuple(row)


def gen_msg_row(
    exp: str, chat_id, user_ids: list,
    ts: datetime, reply_to, mid: str | None,
) -> tuple:
    edited = random.random() < 0.08
    updated = ts + timedelta(seconds=random.randint(0, 600)) if edited else ts

    row: list = []
    if exp == "uuid_v7":
        row.append(mid)
    if exp == "composite":
        row.append(make_ext_id("msg"))
    row += [
        chat_id,
        random.choice(user_ids),
        random.choice(MESSAGES),
        random.choices(MESSAGE_TYPES, weights=MESSAGE_TYPE_WEIGHTS, k=1)[0],
        ts, updated,
        edited,
        random.random() < 0.02,
        reply_to,
        random.choice(METADATA_CHOICES) if random.random() < 0.4 else None,
    ]
    return tuple(row)


def gen_media_row(exp: str, message_id, counter: int, ts: datetime) -> tuple:
    mtype = random.choice(MEDIA_TYPES)
    ext, mime = MEDIA_EXT_MIME[mtype]
    is_visual = mtype in ("image", "video")
    is_temporal = mtype in ("video", "audio")

    row: list = []
    if exp == "uuid_v7":
        row.append(str(uuid_utils.uuid7()))
    if exp == "composite":
        row.append(make_ext_id("med"))
    row += [
        message_id,
        mtype,
        f"https://cdn.example.com/media/{rand_alnum(12)}.{ext}",
        f"file_{counter}.{ext}",
        random.randint(10_000, 50_000_000),
        mime,
        random.randint(100, 3840) if is_visual else None,
        random.randint(100, 2160) if is_visual else None,
        round(random.uniform(1.0, 7200.0), 2) if is_temporal else None,
        ts,
    ]
    return tuple(row)


# ---------------------------------------------------------------------------
# Phase 1 — Seed chats
# ---------------------------------------------------------------------------


def seed_chats(
    conn: psycopg.Connection, exp: str,
    count: int, user_ids: list,
) -> list:
    print(f"\n{'='*60}")
    print(f"Phase 1: Seeding {count:,} chats")
    t0 = time.time()

    base_ts = datetime.now(timezone.utc) - timedelta(days=365)
    span_s = 365 * 86400
    cols = chat_cols(exp)
    sql = copy_sql("chat", cols)

    client_ids: list = []
    batch: list[tuple] = []

    for i in range(count):
        row = gen_chat_row(exp, i, user_ids, base_ts, span_s)
        batch.append(row)

        if exp == "uuid_v7":
            client_ids.append(row[0])

        if len(batch) >= BATCH_SIZE:
            copy_batch(conn, sql, batch)
            batch.clear()
            print(f"  chats: {i + 1:,}/{count:,}  ({elapsed(t0)})")

    if batch:
        copy_batch(conn, sql, batch)
        batch.clear()
        print(f"  chats: {count:,}/{count:,}  ({elapsed(t0)})")

    if exp == "uuid_v7":
        chat_ids = client_ids
    else:
        print("  Fetching generated chat IDs …")
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM chat ORDER BY id")
            chat_ids = [r[0] for r in cur]
        print(f"  Fetched {len(chat_ids):,} IDs ({elapsed(t0)})")

    print(f"  Phase 1 complete — {len(chat_ids):,} chats in {elapsed(t0)}")
    return chat_ids


# ---------------------------------------------------------------------------
# Phase 2 — Seed messages
# ---------------------------------------------------------------------------


def seed_messages(
    conn: psycopg.Connection, exp: str,
    chat_ids: list, msgs_per_chat: int, user_ids: list,
) -> int:
    total_est = len(chat_ids) * msgs_per_chat
    print(f"\n{'='*60}")
    print(f"Phase 2: Seeding ~{total_est:,} messages")
    t0 = time.time()

    cols = msg_cols(exp)
    sql = copy_sql("chat_message", cols)
    base_ts = datetime.now(timezone.utc) - timedelta(days=365)
    span_s = 365 * 86400

    batch: list[tuple] = []
    total_written = 0

    for chat_idx, chat_id in enumerate(chat_ids):
        n = max(1, int(random.gauss(msgs_per_chat, msgs_per_chat * 0.3)))
        chat_start = base_ts + timedelta(seconds=random.randint(0, span_s))
        msg_span = max(n * 30, 1)

        chat_msg_ids: list[str] = []

        for j in range(n):
            ts = chat_start + timedelta(seconds=int(msg_span * j / n))

            reply_to = None
            mid = None

            if exp == "uuid_v7":
                mid = str(uuid_utils.uuid7())
                if chat_msg_ids and random.random() < 0.2:
                    reply_to = random.choice(chat_msg_ids)
                chat_msg_ids.append(mid)

            batch.append(gen_msg_row(exp, chat_id, user_ids, ts, reply_to, mid))

        if len(batch) >= BATCH_SIZE:
            copy_batch(conn, sql, batch)
            total_written += len(batch)
            batch.clear()
            print(f"  messages: {total_written:,}  ({elapsed(t0)})")

    if batch:
        copy_batch(conn, sql, batch)
        total_written += len(batch)
        batch.clear()
        print(f"  messages: {total_written:,}  ({elapsed(t0)})")

    print(f"  Phase 2 complete — {total_written:,} messages in {elapsed(t0)}")
    return total_written


# ---------------------------------------------------------------------------
# Phase 3 — Backfill reply_to_id  (bigserial / uuid_v4 / composite)
# ---------------------------------------------------------------------------


def backfill_replies(conn: psycopg.Connection) -> None:
    print(f"\n{'='*60}")
    print("Phase 3: Backfilling reply_to_id (~20% of messages)")
    print("  This uses a window function over all messages — may take a few minutes …")
    t0 = time.time()

    with conn.cursor() as cur:
        cur.execute("""
            UPDATE chat_message m
            SET reply_to_id = sub.prev_id
            FROM (
                SELECT id,
                       LAG(id) OVER (PARTITION BY chat_id ORDER BY id) AS prev_id
                FROM chat_message
            ) sub
            WHERE m.id = sub.id
              AND sub.prev_id IS NOT NULL
              AND random() < 0.2
        """)
        updated = cur.rowcount
    conn.commit()
    print(f"  Updated {updated:,} rows in {elapsed(t0)}")


# ---------------------------------------------------------------------------
# Phase 4 — Seed media
# ---------------------------------------------------------------------------


def seed_media(
    conn: psycopg.Connection, exp: str, media_ratio: float,
) -> int:
    print(f"\n{'='*60}")
    print(f"Phase 4: Seeding media (sampling ~{media_ratio * 100:.0f}% of messages)")
    t0 = time.time()

    cols = media_cols(exp)
    sql = copy_sql("chat_message_media", cols)

    print("  Sampling messages from DB …")
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, created_at FROM chat_message TABLESAMPLE BERNOULLI(%s)",
            [media_ratio * 100],
        )
        sampled = cur.fetchall()
    print(f"  Sampled {len(sampled):,} messages ({elapsed(t0)})")

    batch: list[tuple] = []
    total_written = 0
    counter = 0

    for msg_id, msg_ts in sampled:
        counter += 1
        batch.append(gen_media_row(exp, msg_id, counter, msg_ts))

        if len(batch) >= BATCH_SIZE:
            copy_batch(conn, sql, batch)
            total_written += len(batch)
            batch.clear()
            print(f"  media: {total_written:,}  ({elapsed(t0)})")

    if batch:
        copy_batch(conn, sql, batch)
        total_written += len(batch)
        batch.clear()
        print(f"  media: {total_written:,}  ({elapsed(t0)})")

    print(f"  Phase 4 complete — {total_written:,} media rows in {elapsed(t0)}")
    return total_written


# ---------------------------------------------------------------------------
# Phase 5 — VACUUM ANALYZE
# ---------------------------------------------------------------------------


def vacuum_analyze(conn: psycopg.Connection) -> None:
    print(f"\n{'='*60}")
    print("Phase 5: VACUUM ANALYZE")
    t0 = time.time()
    conn.autocommit = True
    with conn.cursor() as cur:
        for table in ("chat", "chat_message", "chat_message_media"):
            t1 = time.time()
            cur.execute(f"VACUUM ANALYZE {table}")
            print(f"  {table} ({elapsed(t1)})")
    conn.autocommit = False
    print(f"  VACUUM ANALYZE complete in {elapsed(t0)}")


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def print_counts(conn: psycopg.Connection) -> None:
    print(f"\n{'='*60}")
    print("Verification — row counts:")
    total = 0
    with conn.cursor() as cur:
        for table in ("chat", "chat_message", "chat_message_media"):
            cur.execute(f"SELECT count(*) FROM {table}")
            n = cur.fetchone()[0]
            total += n
            print(f"  {table}: {n:,}")
    print(f"  TOTAL: {total:,}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed PostgreSQL tables for PK benchmarking experiment",
    )
    parser.add_argument(
        "--experiment-type", required=True,
        choices=["bigserial", "uuid_v4", "uuid_v7", "composite"],
        help="Primary-key strategy to seed for",
    )
    parser.add_argument(
        "--db-url", required=True,
        help="PostgreSQL connection string (direct, not via pgbouncer)",
    )
    parser.add_argument(
        "--chat-count", type=int, default=200_000,
        help="Number of chats (default: 200000)",
    )
    parser.add_argument(
        "--messages-per-chat", type=int, default=75,
        help="Average messages per chat (default: 75)",
    )
    parser.add_argument(
        "--media-ratio", type=float, default=0.33,
        help="Fraction of messages with 1 media attachment (default: 0.33)",
    )
    args = parser.parse_args()

    exp = args.experiment_type
    total_msg_est = args.chat_count * args.messages_per_chat
    total_media_est = int(total_msg_est * args.media_ratio)

    print(f"{'='*60}")
    print(f"PG PK Benchmark — Seed Script")
    print(f"{'='*60}")
    print(f"  Experiment type  : {exp}")
    print(f"  Chat count       : {args.chat_count:,}")
    print(f"  Messages/chat    : ~{args.messages_per_chat}")
    print(f"  Media ratio      : {args.media_ratio}")
    print(f"  Estimated rows   : {args.chat_count + total_msg_est + total_media_est:,}")
    print(f"    chats          : {args.chat_count:,}")
    print(f"    messages       : ~{total_msg_est:,}")
    print(f"    media          : ~{total_media_est:,}")
    print(f"  Users (senders)  : {NUM_USERS:,}")
    print(f"  DB URL           : {args.db_url[:50]}{'…' if len(args.db_url) > 50 else ''}")

    overall_t0 = time.time()

    print(f"\nGenerating {NUM_USERS:,} user IDs …")
    user_ids = gen_user_ids(exp)

    conn = psycopg.connect(args.db_url)
    try:
        chat_ids = seed_chats(conn, exp, args.chat_count, user_ids)
        seed_messages(conn, exp, chat_ids, args.messages_per_chat, user_ids)

        if exp != "uuid_v7":
            backfill_replies(conn)
        else:
            print(f"\n{'='*60}")
            print("Phase 3: Skipped (reply_to_id set inline for uuid_v7)")

        seed_media(conn, exp, args.media_ratio)
        vacuum_analyze(conn)
        print_counts(conn)
    finally:
        conn.close()

    total_s = time.time() - overall_t0
    print(f"\n{'='*60}")
    print(f"All done in {total_s:.1f}s ({total_s / 60:.1f} minutes)")


if __name__ == "__main__":
    main()
