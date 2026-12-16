"""Automated Data Quality checks across Silver, Quarantine, and Gold layers."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from src.contracts import ENTITIES, PRIMARY_KEYS

GOLD_TABLES: tuple[str, ...] = (
    "dim_customers",
    "dim_products",
    "dim_date",
    "fct_orders",
    "fct_order_items",
)

GOLD_PRIMARY_KEYS: dict[str, str] = {
    "dim_customers": PRIMARY_KEYS["customers"],
    "dim_products": PRIMARY_KEYS["products"],
    "dim_date": "date_key",
    "fct_orders": PRIMARY_KEYS["orders"],
    "fct_order_items": PRIMARY_KEYS["order_items"],
}

QUARANTINE_RATE_THRESHOLD: float = 0.15
REVENUE_RECONCILIATION_TOLERANCE: float = 0.05


def _count_parquet_rows(base_dir: Path, entity: str) -> int:
    """Count total rows across Parquet file(s) for a given entity."""
    if not base_dir.exists():
        return 0

    direct_file = base_dir / f"{entity}.parquet"
    if direct_file.is_file():
        return int(pq.read_metadata(direct_file).num_rows)

    entity_dir = base_dir / entity
    if entity_dir.is_dir():
        return sum(
            int(pq.read_metadata(path).num_rows)
            for path in entity_dir.rglob("*.parquet")
            if path.is_file()
        )

    matching_files = [
        path for path in base_dir.glob(f"{entity}*.parquet") if path.is_file()
    ]
    return sum(int(pq.read_metadata(path).num_rows) for path in matching_files)


def _scalar_query(conn: sqlite3.Connection, sql: str) -> Any:
    """Execute a SQL query returning a single scalar value."""
    cursor = conn.execute(sql)
    row = cursor.fetchone()
    return row[0] if row is not None else None


def run_data_quality_checks(
    silver_dir: Path,
    quarantine_dir: Path,
    gold_db_path: Path,
    reports_dir: Path,
) -> dict[str, Any]:
    """Run automated data quality checks and persist dq_report.json.

    Args:
        silver_dir: Directory containing validated Silver Parquet datasets.
        quarantine_dir: Directory containing quarantined Parquet records.
        gold_db_path: Path to the Gold SQLite lakehouse database.
        reports_dir: Output directory where ``dq_report.json`` is written.

    Returns:
        Structured Data Quality report dictionary.
    """
    silver_path = Path(silver_dir)
    quarantine_path = Path(quarantine_dir)
    db_path = Path(gold_db_path)
    out_reports_dir = Path(reports_dir)
    out_reports_dir.mkdir(parents=True, exist_ok=True)

    if not db_path.is_file():
        raise FileNotFoundError(f"Gold SQLite database not found: {db_path}")

    silver_counts: dict[str, int] = {
        entity: _count_parquet_rows(silver_path, entity) for entity in ENTITIES
    }
    quarantine_counts: dict[str, int] = {
        entity: _count_parquet_rows(quarantine_path, entity) for entity in ENTITIES
    }

    checks: list[dict[str, Any]] = []
    gold_counts: dict[str, int] = {}

    with closing(sqlite3.connect(db_path)) as conn:
        existing_tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }

        # 1. Silver tables non-empty
        empty_silver = [e for e, count in silver_counts.items() if count <= 0]
        checks.append(
            {
                "name": "silver_tables_non_empty",
                "passed": len(empty_silver) == 0,
                "details": {
                    "counts": silver_counts,
                    "empty_entities": empty_silver,
                },
            }
        )

        # 2. Gold tables non-empty
        for table in GOLD_TABLES:
            if table in existing_tables:
                gold_counts[table] = int(
                    _scalar_query(conn, f'SELECT COUNT(*) FROM "{table}"') or 0
                )
            else:
                gold_counts[table] = 0
        empty_gold = [t for t, count in gold_counts.items() if count <= 0]
        checks.append(
            {
                "name": "gold_tables_non_empty",
                "passed": len(empty_gold) == 0,
                "details": {
                    "counts": gold_counts,
                    "empty_or_missing_tables": empty_gold,
                },
            }
        )

        # 3. Gold primary keys unique (and non-null)
        pk_duplicates: dict[str, int | None] = {}
        for table, pk_col in GOLD_PRIMARY_KEYS.items():
            if table not in existing_tables:
                pk_duplicates[table] = None
                continue
            dup_count = _scalar_query(
                conn,
                f'SELECT COUNT(*) - COUNT(DISTINCT "{pk_col}") FROM "{table}"',
            )
            pk_duplicates[table] = int(dup_count or 0)
        checks.append(
            {
                "name": "gold_primary_keys_unique",
                "passed": all(v == 0 for v in pk_duplicates.values()),
                "details": {"duplicate_or_null_pk_counts": pk_duplicates},
            }
        )

        # 4. Gold referential integrity
        fk_checks: tuple[tuple[str, str, str, str], ...] = (
            ("fct_orders", "customer_id", "dim_customers", "customer_id"),
            ("fct_orders", "order_date_key", "dim_date", "date_key"),
            ("fct_order_items", "order_id", "fct_orders", "order_id"),
            ("fct_order_items", "product_id", "dim_products", "product_id"),
            ("fct_order_items", "order_date_key", "dim_date", "date_key"),
        )
        orphan_counts: dict[str, int | None] = {}
        for child_tbl, fk_col, parent_tbl, pk_col in fk_checks:
            key = f"{child_tbl}.{fk_col}"
            if child_tbl not in existing_tables or parent_tbl not in existing_tables:
                orphan_counts[key] = None
                continue
            orphans = _scalar_query(
                conn,
                f'SELECT COUNT(*) FROM "{child_tbl}" c '
                f'LEFT JOIN "{parent_tbl}" p ON c."{fk_col}" = p."{pk_col}" '
                f'WHERE p."{pk_col}" IS NULL',
            )
            orphan_counts[key] = int(orphans or 0)
        checks.append(
            {
                "name": "gold_referential_integrity",
                "passed": all(v == 0 for v in orphan_counts.values()),
                "details": {"orphan_counts": orphan_counts},
            }
        )

        # 5. Gold non-negative metrics
        neg_orders: int | None = None
        invalid_items: int | None = None
        if "fct_orders" in existing_tables:
            neg_orders = int(
                _scalar_query(
                    conn,
                    "SELECT COUNT(*) FROM fct_orders WHERE net_amount IS NULL OR net_amount < 0",
                )
                or 0
            )
        if "fct_order_items" in existing_tables:
            invalid_items = int(
                _scalar_query(
                    conn,
                    "SELECT COUNT(*) FROM fct_order_items "
                    "WHERE quantity IS NULL OR quantity <= 0 OR line_net IS NULL OR line_net < 0",
                )
                or 0
            )
        checks.append(
            {
                "name": "gold_non_negative_metrics",
                "passed": neg_orders == 0 and invalid_items == 0,
                "details": {
                    "fct_orders_negative_net_amount": neg_orders,
                    "fct_order_items_invalid_quantity_or_line_net": invalid_items,
                },
            }
        )

        # 6. Quarantine rate within threshold (< 0.15)
        rate_details: dict[str, dict[str, Any]] = {}
        for entity in ENTITIES:
            valid = silver_counts[entity]
            quarantined = quarantine_counts[entity]
            total = valid + quarantined
            rate = (quarantined / total) if total > 0 else 0.0
            rate_details[entity] = {
                "valid": valid,
                "quarantined": quarantined,
                "rate": round(rate, 6),
                "passed": rate < QUARANTINE_RATE_THRESHOLD,
            }
        checks.append(
            {
                "name": "quarantine_rate_within_threshold",
                "passed": all(item["passed"] for item in rate_details.values()),
                "details": {
                    "threshold": QUARANTINE_RATE_THRESHOLD,
                    "entities": rate_details,
                },
            }
        )

        # 7. Revenue reconciliation
        orders_sum: float | None = None
        items_sum: float | None = None
        abs_diff: float | None = None
        reconciled = False
        if "fct_orders" in existing_tables and "fct_order_items" in existing_tables:
            raw_orders_sum = _scalar_query(
                conn, "SELECT SUM(net_amount) FROM fct_orders"
            )
            raw_items_sum = _scalar_query(
                conn, "SELECT SUM(line_net) FROM fct_order_items"
            )
            if raw_orders_sum is not None and raw_items_sum is not None:
                orders_sum = round(float(raw_orders_sum), 4)
                items_sum = round(float(raw_items_sum), 4)
                abs_diff = round(abs(orders_sum - items_sum), 6)
                reconciled = abs_diff <= REVENUE_RECONCILIATION_TOLERANCE
        checks.append(
            {
                "name": "revenue_reconciliation",
                "passed": reconciled,
                "details": {
                    "orders_net_amount_sum": orders_sum,
                    "order_items_line_net_sum": items_sum,
                    "abs_diff": abs_diff,
                    "tolerance": REVENUE_RECONCILIATION_TOLERANCE,
                },
            }
        )

    passed_count = sum(1 for check in checks if check["passed"])
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overall_passed": passed_count == len(checks),
        "summary": {
            "total_checks": len(checks),
            "passed": passed_count,
            "failed": len(checks) - passed_count,
            "silver_rows": silver_counts,
            "quarantined_rows": quarantine_counts,
            "gold_rows": gold_counts,
        },
        "checks": checks,
    }

    report_path = out_reports_dir / "dq_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
