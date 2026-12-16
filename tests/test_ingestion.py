"""Unit and integration tests for raw data generation and Bronze layer ingestion."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.bronze import ingest_to_bronze
from src.contracts import ENTITIES, PRIMARY_KEYS
from src.generator import generate_raw_dataset


def test_generate_raw_dataset_determinism(tmp_path: Path) -> None:
    """Two runs with the same seed produce byte-identical raw files and counts."""
    dir_a = tmp_path / "run_a"
    dir_b = tmp_path / "run_b"

    counts_a = generate_raw_dataset(dir_a, seed=42, days=30, n_customers=60, n_products=20, n_orders=120)
    counts_b = generate_raw_dataset(dir_b, seed=42, days=30, n_customers=60, n_products=20, n_orders=120)

    assert counts_a == counts_b
    assert set(counts_a.keys()) == set(ENTITIES)

    expected_files = ("customers.csv", "products.csv", "orders.jsonl", "order_items.jsonl")
    for filename in expected_files:
        content_a = (dir_a / filename).read_text(encoding="utf-8")
        content_b = (dir_b / filename).read_text(encoding="utf-8")
        assert content_a == content_b, f"Mismatch in deterministic output for {filename}"


def test_generate_raw_dataset_formats_utf8_and_dirty_data(tmp_path: Path) -> None:
    """Raw outputs use valid UTF-8 CSV/JSONL formats and inject controlled dirty records."""
    raw_dir = tmp_path / "raw"
    counts = generate_raw_dataset(raw_dir, seed=42, days=60, n_customers=100, n_products=30, n_orders=250)

    # Validate CSV files (UTF-8, expected headers, row counts)
    with (raw_dir / "customers.csv").open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == ["customer_id", "full_name", "email", "city", "segment", "signup_date"]
        customers = list(reader)
    assert len(customers) == counts["customers"]

    with (raw_dir / "products.csv").open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == ["product_id", "product_name", "category", "unit_price", "cost_price"]
        products = list(reader)
    assert len(products) == counts["products"]

    # Validate JSONL files (UTF-8, valid JSON per line, row counts)
    orders = [
        json.loads(line)
        for line in (raw_dir / "orders.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(orders) == counts["orders"]

    order_items = [
        json.loads(line)
        for line in (raw_dir / "order_items.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(order_items) == counts["order_items"]

    # Verify dirty anomalies are present
    customer_ids = [r["customer_id"] for r in customers]
    assert len(customer_ids) > len(set(customer_ids)), "Expected duplicate customer_ids"
    assert any(r["customer_id"].startswith("CUST-BAD-") for r in customers)
    assert any(r["city"] != r["city"].strip() or r["segment"] != r["segment"].strip() for r in customers)

    assert any(r["product_id"].startswith("PROD-BAD-") for r in products)
    assert any(r["order_id"].startswith("ORD-BAD-") for r in orders)
    assert any(r["order_item_id"].startswith("ITEM-BAD-") for r in order_items)


def test_ingest_to_bronze_metadata_manifest_and_idempotency(tmp_path: Path) -> None:
    """Bronze ingestion adds batch metadata, writes manifest, and overwrites idempotently."""
    raw_dir = tmp_path / "raw"
    bronze_dir = tmp_path / "bronze"

    raw_counts = generate_raw_dataset(raw_dir, seed=7, days=20, n_customers=40, n_products=15, n_orders=80)

    first_counts = ingest_to_bronze(raw_dir=raw_dir, bronze_dir=bronze_dir, batch_id="batch-001")
    assert first_counts == raw_counts

    manifest_path = bronze_dir / "_ingestion_manifest.json"
    assert manifest_path.is_file()
    manifest_1 = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest_1["batch_id"] == "batch-001"
    assert manifest_1["row_counts"] == raw_counts
    # Validate ISO 8601 timestamp
    datetime.fromisoformat(manifest_1["ingested_at"])

    for entity in ENTITIES:
        df = pd.read_parquet(bronze_dir / f"{entity}.parquet")
        assert len(df) == raw_counts[entity]
        assert "_batch_id" in df.columns
        assert "_ingested_at" in df.columns
        assert (df["_batch_id"] == "batch-001").all()
        assert df["_ingested_at"].notna().all()
        assert PRIMARY_KEYS[entity] in df.columns

    # Re-ingest into the same bronze_dir with a new batch_id to verify idempotent overwrite
    second_counts = ingest_to_bronze(raw_dir=raw_dir, bronze_dir=bronze_dir, batch_id="batch-002")
    assert second_counts == raw_counts

    manifest_2 = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest_2["batch_id"] == "batch-002"
    assert manifest_2["row_counts"] == raw_counts

    for entity in ENTITIES:
        df_after = pd.read_parquet(bronze_dir / f"{entity}.parquet")
        assert len(df_after) == raw_counts[entity]
        assert (df_after["_batch_id"] == "batch-002").all()
