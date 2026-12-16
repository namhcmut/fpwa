"""Tests for automated Data Quality checks and end-to-end pipeline idempotency."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from src.pipeline import run_pipeline
from src.quality import run_data_quality_checks


def test_run_data_quality_checks_passes_on_valid_data(tmp_path: Path) -> None:
    """Data quality checks pass on a clean pipeline run and persist dq_report.json."""
    result = run_pipeline(base_dir=tmp_path, seed=42, days=30)
    dq_report = result["dq_report"]

    assert dq_report["overall_passed"] is True
    assert dq_report["summary"]["total_checks"] == 7
    assert dq_report["summary"]["passed"] == 7
    assert dq_report["summary"]["failed"] == 0
    assert all(check["passed"] for check in dq_report["checks"])

    report_path = tmp_path / "reports" / "dq_report.json"
    assert report_path.is_file()
    persisted = json.loads(report_path.read_text(encoding="utf-8"))
    assert persisted["overall_passed"] is True
    assert persisted["summary"] == dq_report["summary"]


def test_run_data_quality_checks_fails_on_quarantine_threshold_breach(tmp_path: Path) -> None:
    """DQ check fails when quarantine rate exceeds the 0.15 threshold."""
    run_pipeline(base_dir=tmp_path, seed=42, days=30)

    quarantine_customers = tmp_path / "quarantine" / "customers_quarantine.parquet"
    existing_q = pd.read_parquet(quarantine_customers)
    # Inflate quarantined customers far beyond 15% of total customers
    inflated_q = pd.concat([existing_q] * 30, ignore_index=True)
    inflated_q.to_parquet(quarantine_customers, index=False)

    report = run_data_quality_checks(
        silver_dir=tmp_path / "silver",
        quarantine_dir=tmp_path / "quarantine",
        gold_db_path=tmp_path / "gold" / "lakehouse.db",
        reports_dir=tmp_path / "reports",
    )

    assert report["overall_passed"] is False
    checks_by_name = {c["name"]: c for c in report["checks"]}
    assert checks_by_name["quarantine_rate_within_threshold"]["passed"] is False
    assert checks_by_name["quarantine_rate_within_threshold"]["details"]["entities"]["customers"]["rate"] >= 0.15


def test_run_data_quality_checks_fails_on_broken_revenue_reconciliation_and_negative_metrics(
    tmp_path: Path,
) -> None:
    """DQ checks catch revenue mismatches and negative net_amount in Gold SQLite."""
    run_pipeline(base_dir=tmp_path, seed=42, days=30)
    gold_db_path = tmp_path / "gold" / "lakehouse.db"

    with closing(sqlite3.connect(gold_db_path)) as conn:
        conn.execute(
            "UPDATE fct_orders SET net_amount = -50.00 WHERE rowid = (SELECT MIN(rowid) FROM fct_orders)"
        )
        conn.commit()

    report = run_data_quality_checks(
        silver_dir=tmp_path / "silver",
        quarantine_dir=tmp_path / "quarantine",
        gold_db_path=gold_db_path,
        reports_dir=tmp_path / "reports",
    )

    assert report["overall_passed"] is False
    checks_by_name = {c["name"]: c for c in report["checks"]}
    assert checks_by_name["gold_non_negative_metrics"]["passed"] is False
    assert checks_by_name["revenue_reconciliation"]["passed"] is False


def test_run_pipeline_e2e_and_idempotent_reruns(tmp_path: Path) -> None:
    """Running the full pipeline twice consecutively in tmp_path produces identical counts."""
    first = run_pipeline(base_dir=tmp_path, seed=42, days=60)
    second = run_pipeline(base_dir=tmp_path, seed=42, days=60)

    assert first["batch_id"] == second["batch_id"] == "batch-seed42-d60"
    assert first["raw_counts"] == second["raw_counts"]
    assert first["bronze_counts"] == second["bronze_counts"]
    assert first["silver_stats"] == second["silver_stats"]
    assert first["gold_counts"] == second["gold_counts"]

    assert first["dq_report"]["overall_passed"] is True
    assert second["dq_report"]["overall_passed"] is True
    assert first["dq_report"]["summary"]["gold_rows"] == second["dq_report"]["summary"]["gold_rows"]
