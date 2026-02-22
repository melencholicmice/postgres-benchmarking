#!/usr/bin/env python3
"""Collect PostgreSQL performance metrics before and after a benchmark run."""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

import psycopg


TABLES = ["chat", "chat_message", "chat_message_media"]

EXPERIMENT_TYPES = ["bigserial", "uuid_v4", "uuid_v7", "composite"]
INDEX_STRATEGIES = ["no_indexes", "wrong_indexes", "best_indexes"]


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def format_bytes(n: int | float) -> str:
    if n is None:
        return "N/A"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def format_number(n) -> str:
    if n is None:
        return "N/A"
    if isinstance(n, float):
        if n == int(n):
            return f"{int(n):,}"
        return f"{n:,.2f}"
    return f"{n:,}"


# ---------------------------------------------------------------------------
# Metric collection
# ---------------------------------------------------------------------------

def collect_table_sizes(conn) -> list[dict]:
    rows = []
    for table in TABLES:
        with conn.execute(
            """
            SELECT pg_relation_size(%s::regclass) AS data_size,
                   pg_indexes_size(%s::regclass) AS index_size,
                   pg_total_relation_size(%s::regclass) AS total_size
            """,
            (table, table, table),
        ) as cur:
            r = cur.fetchone()
            rows.append({
                "table": table,
                "data_size": r[0],
                "index_size": r[1],
                "total_size": r[2],
            })
    return rows


def collect_index_details(conn) -> list[dict]:
    with conn.execute(
        """
        SELECT c.relname AS index_name,
               t.relname AS table_name,
               pg_relation_size(c.oid) AS index_size,
               am.amname AS index_type
          FROM pg_index i
          JOIN pg_class c ON c.oid = i.indexrelid
          JOIN pg_class t ON t.oid = i.indrelid
          JOIN pg_am am ON am.oid = c.relam
         WHERE t.relname = ANY(%s)
         ORDER BY t.relname, c.relname
        """,
        (TABLES,),
    ) as cur:
        return [
            {
                "index_name": r[0],
                "table_name": r[1],
                "index_size": r[2],
                "index_type": r[3],
            }
            for r in cur.fetchall()
        ]


def collect_row_counts(conn) -> list[dict]:
    rows = []
    for table in TABLES:
        with conn.execute(
            "SELECT reltuples::bigint FROM pg_class WHERE relname = %s",
            (table,),
        ) as cur:
            r = cur.fetchone()
            rows.append({"table": table, "reltuples": r[0] if r else 0})
    return rows


def collect_pgstattuple(conn) -> dict:
    """Returns {table_name: {...stats}, ...} or empty dict if extension unavailable."""
    result = {"tables": {}, "indexes": {}}
    try:
        conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'pgstattuple'").fetchone()
    except Exception:
        return result

    row = conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'pgstattuple'").fetchone()
    if not row:
        return result

    for table in TABLES:
        try:
            with conn.execute("SELECT * FROM pgstattuple(%s)", (table,)) as cur:
                cols = [d[0] for d in cur.description]
                r = cur.fetchone()
                if r:
                    result["tables"][table] = dict(zip(cols, r))
        except Exception:
            pass

    indexes = collect_index_details(conn)
    for idx in indexes:
        try:
            with conn.execute("SELECT * FROM pgstatindex(%s)", (idx["index_name"],)) as cur:
                cols = [d[0] for d in cur.description]
                r = cur.fetchone()
                if r:
                    result["indexes"][idx["index_name"]] = dict(zip(cols, r))
        except Exception:
            pass

    return result


def collect_wal_lsn(conn) -> str:
    with conn.execute("SELECT pg_current_wal_lsn()::text") as cur:
        return cur.fetchone()[0]


def collect_stat_user_tables(conn) -> list[dict]:
    with conn.execute(
        """
        SELECT relname, seq_scan, seq_tup_read, idx_scan, idx_tup_fetch,
               n_tup_ins, n_live_tup, n_dead_tup
          FROM pg_stat_user_tables
         WHERE relname = ANY(%s)
         ORDER BY relname
        """,
        (TABLES,),
    ) as cur:
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def collect_stat_user_indexes(conn) -> list[dict]:
    with conn.execute(
        """
        SELECT indexrelname, relname, idx_scan, idx_tup_read, idx_tup_fetch
          FROM pg_stat_user_indexes
         WHERE relname = ANY(%s)
         ORDER BY relname, indexrelname
        """,
        (TABLES,),
    ) as cur:
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def collect_stat_statements(conn) -> list[dict]:
    try:
        with conn.execute(
            """
            SELECT query, calls, total_exec_time, mean_exec_time,
                   min_exec_time, max_exec_time, stddev_exec_time, rows
              FROM pg_stat_statements
             ORDER BY total_exec_time DESC
             LIMIT 30
            """
        ) as cur:
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception:
        return []


def collect_buffer_cache(conn) -> list[dict]:
    with conn.execute(
        """
        SELECT relname,
               heap_blks_read, heap_blks_hit,
               idx_blks_read, idx_blks_hit
          FROM pg_statio_user_tables
         WHERE relname = ANY(%s)
         ORDER BY relname
        """,
        (TABLES,),
    ) as cur:
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# Snapshot assembly
# ---------------------------------------------------------------------------

def collect_snapshot(conn) -> dict:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "wal_lsn": collect_wal_lsn(conn),
        "table_sizes": collect_table_sizes(conn),
        "index_details": collect_index_details(conn),
        "row_counts": collect_row_counts(conn),
        "pgstattuple": collect_pgstattuple(conn),
    }


# ---------------------------------------------------------------------------
# Delta computation
# ---------------------------------------------------------------------------

def compute_deltas(conn, before: dict, after: dict) -> dict:
    # WAL bytes
    with conn.execute(
        "SELECT pg_wal_lsn_diff(%s::pg_lsn, %s::pg_lsn)",
        (after["wal_lsn"], before["wal_lsn"]),
    ) as cur:
        wal_bytes = int(cur.fetchone()[0])

    # Table size growth
    before_sizes = {r["table"]: r for r in before["table_sizes"]}
    after_sizes = {r["table"]: r for r in after["table_sizes"]}
    size_growth = []
    for table in TABLES:
        b, a = before_sizes.get(table, {}), after_sizes.get(table, {})
        size_growth.append({
            "table": table,
            "data_delta": a.get("data_size", 0) - b.get("data_size", 0),
            "index_delta": a.get("index_size", 0) - b.get("index_size", 0),
            "total_delta": a.get("total_size", 0) - b.get("total_size", 0),
        })

    # Dead tuple increase
    before_pgs = before.get("pgstattuple", {}).get("tables", {})
    after_pgs = after.get("pgstattuple", {}).get("tables", {})
    dead_tuple_increase = {}
    for table in TABLES:
        bt = before_pgs.get(table, {}).get("dead_tuple_count", 0) or 0
        at = after_pgs.get(table, {}).get("dead_tuple_count", 0) or 0
        dead_tuple_increase[table] = at - bt

    return {
        "wal_bytes_generated": wal_bytes,
        "size_growth": size_growth,
        "dead_tuple_increase": dead_tuple_increase,
    }


# ---------------------------------------------------------------------------
# Report formatting
# ---------------------------------------------------------------------------

def _hr(width: int = 66) -> str:
    return "═" * width


def _row(cols: list[str], widths: list[int]) -> str:
    cells = "│".join(f" {c:<{w}} " if i == 0 else f" {c:>{w}} " for i, (c, w) in enumerate(zip(cols, widths)))
    return f"│{cells}│"


def _sep(widths: list[int], left="├", mid="┼", right="┤", fill="─") -> str:
    return left + mid.join(fill * (w + 2) for w in widths) + right


def _top(widths: list[int]) -> str:
    return _sep(widths, "┌", "┬", "┐")


def _bot(widths: list[int]) -> str:
    return _sep(widths, "└", "┴", "┘")


def _table(headers: list[str], rows: list[list[str]], widths: list[int]) -> str:
    lines = [_top(widths), _row(headers, widths), _sep(widths)]
    for r in rows:
        lines.append(_row(r, widths))
    lines.append(_bot(widths))
    return "\n".join(lines)


def _hit_pct(hits, reads) -> str:
    total = (hits or 0) + (reads or 0)
    if total == 0:
        return "N/A"
    return f"{(hits or 0) / total * 100:.1f}%"


def build_report(
    experiment_type: str,
    index_strategy: str,
    after_snapshot: dict,
    deltas: dict,
    stat_tables: list[dict],
    stat_indexes: list[dict],
    stat_statements: list[dict],
    buffer_cache: list[dict],
) -> str:
    lines: list[str] = []

    # Header
    lines.append("╔" + "═" * 66 + "╗")
    lines.append("║  BENCHMARK METRICS REPORT" + " " * 41 + "║")
    tag = f"Experiment: {experiment_type} | Index Strategy: {index_strategy}"
    lines.append(f"║  {tag:<64}║")
    lines.append("╚" + "═" * 66 + "╝")
    lines.append("")

    # Table sizes (after)
    w = [19, 12, 12, 12]
    rows = [
        [t["table"], format_bytes(t["data_size"]), format_bytes(t["index_size"]), format_bytes(t["total_size"])]
        for t in after_snapshot["table_sizes"]
    ]
    lines.append("📊 TABLE SIZES")
    lines.append(_table(["Table", "Data Size", "Index Size", "Total Size"], rows, w))
    lines.append("")

    # Size growth
    rows = [
        [g["table"], format_bytes(g["data_delta"]), format_bytes(g["index_delta"]), format_bytes(g["total_delta"])]
        for g in deltas["size_growth"]
    ]
    lines.append("📊 SIZE GROWTH (during test)")
    lines.append(_table(["Table", "Data Δ", "Index Δ", "Total Δ"], rows, w))
    lines.append("")

    # WAL generation
    lines.append("📊 WAL GENERATION")
    lines.append(f"  Total WAL generated: {format_bytes(deltas['wal_bytes_generated'])}")
    lines.append("")

    # Scan patterns
    w_scan = [19, 12, 12, 12]
    scan_rows = []
    st_map = {r["relname"]: r for r in stat_tables}
    for table in TABLES:
        s = st_map.get(table, {})
        seq = s.get("seq_scan", 0) or 0
        idx = s.get("idx_scan", 0) or 0
        ratio = f"{idx / seq:.2f}" if seq > 0 else ("∞" if idx > 0 else "N/A")
        scan_rows.append([table, format_number(seq), format_number(idx), ratio])
    lines.append("📊 SCAN PATTERNS (index vs sequential)")
    lines.append(_table(["Table", "Seq Scans", "Idx Scans", "Idx/Seq Ratio"], scan_rows, w_scan))
    lines.append("")

    # Buffer cache
    w_buf = [19, 12, 12, 12]
    buf_rows = []
    for bc in buffer_cache:
        heap_pct = _hit_pct(bc.get("heap_blks_hit"), bc.get("heap_blks_read"))
        idx_pct = _hit_pct(bc.get("idx_blks_hit"), bc.get("idx_blks_read"))
        total_hits = (bc.get("heap_blks_hit", 0) or 0) + (bc.get("idx_blks_hit", 0) or 0)
        total_reads = (bc.get("heap_blks_read", 0) or 0) + (bc.get("idx_blks_read", 0) or 0)
        total_pct = _hit_pct(total_hits, total_reads)
        buf_rows.append([bc["relname"], heap_pct, idx_pct, total_pct])
    lines.append("📊 BUFFER CACHE")
    lines.append(_table(["Table", "Heap Hit%", "Idx Hit%", "Total Hit%"], buf_rows, w_buf))
    lines.append("")

    # Index usage
    w_idx = [28, 8, 9, 9]
    idx_rows = []
    idx_size_map = {i["index_name"]: i["index_size"] for i in after_snapshot["index_details"]}
    for si in stat_indexes:
        name = si["indexrelname"]
        size = idx_size_map.get(name, 0)
        idx_rows.append([
            name[:28],
            format_bytes(size),
            format_number(si.get("idx_scan", 0)),
            format_number(si.get("idx_tup_fetch", 0)),
        ])
    lines.append("📊 INDEX USAGE")
    lines.append(_table(["Index Name", "Size", "Scans", "Tuples"], idx_rows, w_idx))
    lines.append("")

    # Top 10 queries
    w_q = [2, 38, 6, 8, 8]
    q_rows = []
    for i, q in enumerate(stat_statements[:10], 1):
        query_text = (q.get("query") or "")[:38].replace("\n", " ")
        total_s = (q.get("total_exec_time", 0) or 0) / 1000.0
        q_rows.append([
            str(i),
            query_text,
            format_number(q.get("calls", 0)),
            f"{q.get('mean_exec_time', 0) or 0:.2f}",
            f"{total_s:.2f}",
        ])
    lines.append("📊 TOP 10 QUERIES BY TOTAL TIME")
    lines.append(_table(["#", "Query (truncated)", "Calls", "Mean(ms)", "Total(s)"], q_rows, w_q))
    lines.append("")

    # Table health (pgstattuple)
    pgs = after_snapshot.get("pgstattuple", {}).get("tables", {})
    if pgs:
        w_h = [19, 12, 12, 12]
        h_rows = []
        for table in TABLES:
            ts = pgs.get(table, {})
            live = ts.get("tuple_count", 0) or 0
            dead = ts.get("dead_tuple_count", 0) or 0
            tlen = ts.get("table_len", 1) or 1
            free = ts.get("free_space", 0) or 0
            free_pct = f"{free / tlen * 100:.1f}%"
            h_rows.append([table, format_number(live), format_number(dead), free_pct])
        lines.append("📊 TABLE HEALTH (pgstattuple)")
        lines.append(_table(["Table", "Live Tuples", "Dead Tuples", "Free Space%"], h_rows, w_h))
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Phase handlers
# ---------------------------------------------------------------------------

def run_before(conn, output_dir: str) -> None:
    print("Resetting pg_stat_statements...")
    try:
        conn.execute("SELECT pg_stat_statements_reset()")
    except Exception as e:
        print(f"  Warning: could not reset pg_stat_statements: {e}")

    print("Resetting table stats...")
    conn.execute("SELECT pg_stat_reset()")

    print("Collecting before snapshot...")
    snapshot = collect_snapshot(conn)

    path = os.path.join(output_dir, "before_snapshot.json")
    with open(path, "w") as f:
        json.dump(snapshot, f, indent=2, default=str)

    print(f"Before snapshot saved to {path}")


def run_after(conn, output_dir: str, experiment_type: str, index_strategy: str) -> None:
    print("Collecting after snapshot...")
    snapshot = collect_snapshot(conn)

    # Additional stats only collected in after phase
    stat_tables = collect_stat_user_tables(conn)
    stat_indexes = collect_stat_user_indexes(conn)
    stat_statements = collect_stat_statements(conn)
    buffer_cache = collect_buffer_cache(conn)

    snapshot["stat_user_tables"] = stat_tables
    snapshot["stat_user_indexes"] = stat_indexes
    snapshot["stat_statements"] = stat_statements
    snapshot["buffer_cache"] = buffer_cache

    after_path = os.path.join(output_dir, "after_snapshot.json")
    with open(after_path, "w") as f:
        json.dump(snapshot, f, indent=2, default=str)
    print(f"After snapshot saved to {after_path}")

    # Load before snapshot
    before_path = os.path.join(output_dir, "before_snapshot.json")
    if not os.path.exists(before_path):
        print(f"ERROR: {before_path} not found. Run --phase before first.")
        sys.exit(1)

    with open(before_path) as f:
        before = json.load(f)

    # Compute deltas
    deltas = compute_deltas(conn, before, snapshot)

    # Add scan and buffer stats to deltas for completeness
    st_map = {r["relname"]: r for r in stat_tables}
    deltas["scan_patterns"] = {}
    for table in TABLES:
        s = st_map.get(table, {})
        deltas["scan_patterns"][table] = {
            "seq_scan": s.get("seq_scan", 0),
            "idx_scan": s.get("idx_scan", 0),
        }

    deltas["buffer_cache"] = {}
    for bc in buffer_cache:
        total_hits = (bc.get("heap_blks_hit", 0) or 0) + (bc.get("idx_blks_hit", 0) or 0)
        total_reads = (bc.get("heap_blks_read", 0) or 0) + (bc.get("idx_blks_read", 0) or 0)
        total = total_hits + total_reads
        deltas["buffer_cache"][bc["relname"]] = {
            "heap_blks_read": bc.get("heap_blks_read", 0),
            "heap_blks_hit": bc.get("heap_blks_hit", 0),
            "idx_blks_read": bc.get("idx_blks_read", 0),
            "idx_blks_hit": bc.get("idx_blks_hit", 0),
            "hit_ratio": total_hits / total if total > 0 else None,
        }

    deltas_path = os.path.join(output_dir, "deltas.json")
    with open(deltas_path, "w") as f:
        json.dump(deltas, f, indent=2, default=str)
    print(f"Deltas saved to {deltas_path}")

    # Build and print report
    report = build_report(
        experiment_type=experiment_type,
        index_strategy=index_strategy,
        after_snapshot=snapshot,
        deltas=deltas,
        stat_tables=stat_tables,
        stat_indexes=stat_indexes,
        stat_statements=stat_statements,
        buffer_cache=buffer_cache,
    )

    print()
    print(report)

    report_path = os.path.join(output_dir, "report.txt")
    with open(report_path, "w") as f:
        f.write(report)
    print(f"Report saved to {report_path}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect PostgreSQL performance metrics for PK benchmarking."
    )
    parser.add_argument(
        "--phase", required=True, choices=["before", "after"],
        help="Collection phase: 'before' resets stats and takes a baseline, 'after' collects results.",
    )
    parser.add_argument("--db-url", required=True, help="PostgreSQL direct connection string.")
    parser.add_argument(
        "--experiment-type", required=True, choices=EXPERIMENT_TYPES,
        help="PK type under test.",
    )
    parser.add_argument(
        "--index-strategy", required=True, choices=INDEX_STRATEGIES,
        help="Indexing strategy under test.",
    )
    parser.add_argument("--output-dir", required=True, help="Directory to write result files.")

    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)

    with psycopg.connect(args.db_url, autocommit=True) as conn:
        if args.phase == "before":
            run_before(conn, args.output_dir)
        else:
            run_after(conn, args.output_dir, args.experiment_type, args.index_strategy)


if __name__ == "__main__":
    main()
