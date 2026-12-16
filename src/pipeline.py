"""End-to-end Medallion Lakehouse orchestrator and Click CLI."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import click

from src.bronze import ingest_to_bronze
from src.config import ensure_directories
from src.generator import generate_raw_dataset
from src.gold import build_gold_layer
from src.quality import run_data_quality_checks
from src.silver import transform_to_silver


def run_pipeline(
    base_dir: Path | None = None,
    seed: int = 42,
    days: int = 60,
) -> dict[str, Any]:
    """Execute all 5 Medallion pipeline stages end-to-end.

    Args:
        base_dir: Optional root data directory override (isolated runs/tests).
        seed: Random seed for synthetic dataset generation.
        days: Number of historical days to generate.

    Returns:
        Dictionary with ``batch_id`` and outputs from every pipeline stage.
    """
    paths = ensure_directories(base_dir)
    batch_id = f"batch-seed{seed}-d{days}"

    raw_counts = generate_raw_dataset(
        raw_dir=paths["raw"],
        seed=seed,
        days=days,
    )
    bronze_counts = ingest_to_bronze(
        raw_dir=paths["raw"],
        bronze_dir=paths["bronze"],
        batch_id=batch_id,
    )
    silver_stats = transform_to_silver(
        bronze_dir=paths["bronze"],
        silver_dir=paths["silver"],
        quarantine_dir=paths["quarantine"],
    )
    gold_counts = build_gold_layer(
        silver_dir=paths["silver"],
        gold_db_path=paths["gold_db"],
        gold_parquet_dir=paths["gold_parquet"],
        sql_dir=paths["sql"],
    )
    dq_report = run_data_quality_checks(
        silver_dir=paths["silver"],
        quarantine_dir=paths["quarantine"],
        gold_db_path=paths["gold_db"],
        reports_dir=paths["reports"],
    )

    return {
        "batch_id": batch_id,
        "raw_counts": raw_counts,
        "bronze_counts": bronze_counts,
        "silver_stats": silver_stats,
        "gold_counts": gold_counts,
        "dq_report": dq_report,
    }


def _print_dq_summary(dq_report: dict[str, Any]) -> None:
    """Print a concise Data Quality check summary to stdout."""
    summary = dq_report["summary"]
    status_label = "PASSED" if dq_report["overall_passed"] else "FAILED"
    click.echo(
        f"[Quality] Overall: {status_label} "
        f"({summary['passed']}/{summary['total_checks']} checks passed)"
    )
    for check in dq_report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        click.echo(f"  - [{mark}] {check['name']}")


@click.group()
def cli() -> None:
    """E-Commerce Medallion Data Lakehouse CLI."""


@cli.command()
@click.option("--seed", default=42, show_default=True, type=int, help="PRNG seed.")
@click.option("--days", default=60, show_default=True, type=int, help="Lookback days.")
@click.option(
    "--data-dir",
    default=None,
    type=click.Path(path_type=Path),
    help="Optional data root directory override.",
)
def run(seed: int, days: int, data_dir: Path | None) -> None:
    """Run the full Medallion pipeline (generate -> bronze -> silver -> gold -> quality)."""
    result = run_pipeline(base_dir=data_dir, seed=seed, days=days)

    click.echo(f"Batch ID: {result['batch_id']}")
    click.echo(f"[1/5 Generate] Raw counts:    {result['raw_counts']}")
    click.echo(f"[2/5 Bronze]   Ingested rows: {result['bronze_counts']}")
    click.echo(f"[3/5 Silver]   Stats:         {result['silver_stats']}")
    click.echo(f"[4/5 Gold]     Table counts:  {result['gold_counts']}")
    click.echo("[5/5 Quality]  Running checks...")
    _print_dq_summary(result["dq_report"])

    if not result["dq_report"]["overall_passed"]:
        sys.exit(1)


@cli.command()
@click.option(
    "--data-dir",
    default=None,
    type=click.Path(path_type=Path),
    help="Optional data root directory override.",
)
def check(data_dir: Path | None) -> None:
    """Run automated data quality checks against existing Silver and Gold data."""
    paths = ensure_directories(data_dir)
    try:
        dq_report = run_data_quality_checks(
            silver_dir=paths["silver"],
            quarantine_dir=paths["quarantine"],
            gold_db_path=paths["gold_db"],
            reports_dir=paths["reports"],
        )
    except FileNotFoundError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(1)

    _print_dq_summary(dq_report)
    if not dq_report["overall_passed"]:
        sys.exit(1)


if __name__ == "__main__":
    cli()
