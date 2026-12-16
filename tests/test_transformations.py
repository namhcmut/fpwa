"""Tests for Silver transformations (normalization, dedup, quarantine) and Gold Star Schema."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
import pytest

from src.bronze import ingest_to_bronze
from src.config import SQL_DIR
from src.contracts import ENTITIES, PRIMARY_KEYS, VALID_ORDER_STATUSES, VALID_SEGMENTS
from src.generator import generate_raw_dataset
from src.gold import GOLD_TABLES, GOLD_VIEWS, build_gold_layer
from src.silver import transform_to_silver


def test_transform_to_silver_normalization_dedup_and_quarantine(tmp_path: Path) -> None:
    """Silver normalizes strings/casing, deduplicates PKs, quarantines bad rows with reasons, and has zero PK overlap."""
    raw_dir = tmp_path / "raw"
    bronze_dir = tmp_path / "bronze"
    silver_dir = tmp_path / "silver"
    quarantine_dir = tmp_path / "quarantine"

    raw_counts = generate_raw_dataset(raw_dir, seed=42, days=30, n_customers=80, n_products=30, n_orders=200)
    bronze_counts = ingest_to_bronze(raw_dir=raw_dir, bronze_dir=bronze_dir, batch_id="test-silver")
    assert bronze_counts == raw_counts

    stats = transform_to_silver(bronze_dir=bronze_dir, silver_dir=silver_dir, quarantine_dir=quarantine_dir)
    assert set(stats.keys()) == set(ENTITIES)

    for entity in ENTITIES:
        pk = PRIMARY_KEYS[entity]
        silver_df = pd.read_parquet(silver_dir / f"{entity}.parquet")
        quarantine_df = pd.read_parquet(quarantine_dir / f"{entity}_quarantine.parquet")

        entity_stat = stats[entity]
        assert entity_stat["valid"] == len(silver_df)
        assert entity_stat["quarantined"] == len(quarantine_df)
        assert entity_stat["duplicates_removed"] >= 1
        assert (
            entity_stat["valid"] + entity_stat["quarantined"] + entity_stat["duplicates_removed"]
            == bronze_counts[entity]
        )

        # Unique primary keys in Silver
        assert silver_df[pk].is_unique

        # Zero overlap of primary keys between Silver and Quarantine
        silver_pks = set(silver_df[pk].astype(str))
        quarantine_pks = set(quarantine_df[pk].astype(str))
        assert silver_pks.isdisjoint(quarantine_pks), f"PK overlap found for {entity}"

        # Quarantine contains non-empty _rejection_reason
        assert "_rejection_reason" in quarantine_df.columns
        assert len(quarantine_df) > 0
        assert quarantine_df["_rejection_reason"].notna().all()
        assert (quarantine_df["_rejection_reason"].astype(str).str.len() > 0).all()

    # Check normalization on Silver customers, products, orders, order_items
    silver_customers = pd.read_parquet(silver_dir / "customers.parquet")
    assert set(silver_customers["segment"]).issubset(set(VALID_SEGMENTS))
    assert (silver_customers["city"] == silver_customers["city"].str.strip()).all()
    assert (silver_customers["email"] == silver_customers["email"].str.lower()).all()

    silver_products = pd.read_parquet(silver_dir / "products.parquet")
    assert (silver_products["category"] == silver_products["category"].str.strip()).all()
    assert (silver_products["product_name"] == silver_products["product_name"].str.strip()).all()

    silver_orders = pd.read_parquet(silver_dir / "orders.parquet")
    assert set(silver_orders["status"]).issubset(set(VALID_ORDER_STATUSES))

    silver_items = pd.read_parquet(silver_dir / "order_items.parquet")
    assert (silver_items["product_id"] == silver_items["product_id"].str.strip()).all()

    # Check both schema_validation and orphan_fk rejection reasons appear in quarantine
    q_customers = pd.read_parquet(quarantine_dir / "customers_quarantine.parquet")
    assert q_customers["_rejection_reason"].str.startswith("schema_validation:").any()

    q_orders = pd.read_parquet(quarantine_dir / "orders_quarantine.parquet")
    assert q_orders["_rejection_reason"].str.startswith("schema_validation:").any()
    assert q_orders["_rejection_reason"].str.startswith("orphan_fk:").any()

    q_items = pd.read_parquet(quarantine_dir / "order_items_quarantine.parquet")
    assert q_items["_rejection_reason"].str.startswith("schema_validation:").any()
    assert q_items["_rejection_reason"].str.startswith("orphan_fk:").any()


def test_silver_dedup_retains_latest_ingested_at(tmp_path: Path) -> None:
    """When duplicate PKs exist across timestamps, Silver retains the latest _ingested_at record."""
    bronze_dir = tmp_path / "bronze"
    silver_dir = tmp_path / "silver"
    quarantine_dir = tmp_path / "quarantine"
    bronze_dir.mkdir(parents=True)

    pd.DataFrame(
        [
            {
                "customer_id": "CUST-00001",
                "full_name": "Alice Old",
                "email": "alice@example.com",
                "city": "Boston",
                "segment": "Consumer",
                "signup_date": "2026-01-01",
                "_batch_id": "b1",
                "_ingested_at": "2026-10-01T00:00:00+00:00",
            },
            {
                "customer_id": "CUST-00001",
                "full_name": "Alice New",
                "email": "alice@example.com",
                "city": "  Seattle  ",
                "segment": "enterprise",
                "signup_date": "2026-01-01",
                "_batch_id": "b2",
                "_ingested_at": "2026-10-02T00:00:00+00:00",
            },
        ]
    ).to_parquet(bronze_dir / "customers.parquet", index=False)

    pd.DataFrame(
        [
            {
                "product_id": "PROD-0001",
                "product_name": "Laptop",
                "category": "Electronics",
                "unit_price": 100.0,
                "cost_price": 60.0,
                "_batch_id": "b1",
                "_ingested_at": "2026-10-01T00:00:00+00:00",
            }
        ]
    ).to_parquet(bronze_dir / "products.parquet", index=False)

    pd.DataFrame(
        [
            {
                "order_id": "ORD-000001",
                "customer_id": "CUST-00001",
                "order_timestamp": "2026-11-01T10:00:00",
                "status": "  Completed ",
                "payment_method": "credit_card",
                "shipping_fee": 5.0,
                "_batch_id": "b1",
                "_ingested_at": "2026-10-01T00:00:00+00:00",
            }
        ]
    ).to_parquet(bronze_dir / "orders.parquet", index=False)

    pd.DataFrame(
        [
            {
                "order_item_id": "ITEM-000001",
                "order_id": "ORD-000001",
                "product_id": "PROD-0001",
                "quantity": 2,
                "unit_price": 100.0,
                "discount_pct": 0.1,
                "_batch_id": "b1",
                "_ingested_at": "2026-10-01T00:00:00+00:00",
            }
        ]
    ).to_parquet(bronze_dir / "order_items.parquet", index=False)

    stats = transform_to_silver(bronze_dir, silver_dir, quarantine_dir)
    assert stats["customers"]["duplicates_removed"] == 1
    assert stats["customers"]["valid"] == 1

    silver_cust = pd.read_parquet(silver_dir / "customers.parquet")
    assert silver_cust.loc[0, "full_name"] == "Alice New"
    assert silver_cust.loc[0, "city"] == "Seattle"
    assert silver_cust.loc[0, "segment"] == "Enterprise"


def test_build_gold_layer_star_schema_views_reconciliation_and_parquet(tmp_path: Path) -> None:
    """Gold layer builds 5 SQLite tables, 4 analytical views, reconciles revenue, and exports Parquets."""
    raw_dir = tmp_path / "raw"
    bronze_dir = tmp_path / "bronze"
    silver_dir = tmp_path / "silver"
    quarantine_dir = tmp_path / "quarantine"
    gold_db_path = tmp_path / "gold" / "lakehouse.db"
    gold_parquet_dir = tmp_path / "gold" / "parquet"

    generate_raw_dataset(raw_dir, seed=42, days=30, n_customers=60, n_products=25, n_orders=150)
    ingest_to_bronze(raw_dir=raw_dir, bronze_dir=bronze_dir, batch_id="test-gold")
    transform_to_silver(bronze_dir=bronze_dir, silver_dir=silver_dir, quarantine_dir=quarantine_dir)

    gold_counts = build_gold_layer(
        silver_dir=silver_dir,
        gold_db_path=gold_db_path,
        gold_parquet_dir=gold_parquet_dir,
        sql_dir=SQL_DIR,
    )

    assert set(gold_counts.keys()) == set(GOLD_TABLES)
    assert all(count > 0 for count in gold_counts.values())
    assert gold_db_path.is_file()

    with closing(sqlite3.connect(gold_db_path)) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        views = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='view'").fetchall()
        }
        assert set(GOLD_TABLES).issubset(tables)
        assert set(GOLD_VIEWS) == views

        # Revenue reconciliation between fct_orders and fct_order_items
        orders_net = conn.execute("SELECT SUM(net_amount) FROM fct_orders").fetchone()[0]
        items_net = conn.execute("SELECT SUM(line_net) FROM fct_order_items").fetchone()[0]
        assert orders_net == pytest.approx(items_net, abs=0.05)

        orders_gross = conn.execute("SELECT SUM(gross_amount) FROM fct_orders").fetchone()[0]
        items_gross = conn.execute("SELECT SUM(line_gross) FROM fct_order_items").fetchone()[0]
        assert orders_gross == pytest.approx(items_gross, abs=0.05)

        # Verify every exported Parquet matches SQLite table/view row counts
        for obj_name in (*GOLD_TABLES, *GOLD_VIEWS):
            parquet_path = gold_parquet_dir / f"{obj_name}.parquet"
            assert parquet_path.is_file(), f"Missing Gold Parquet export: {obj_name}"
            pq_df = pd.read_parquet(parquet_path)
            sql_df = pd.read_sql_query(f'SELECT * FROM "{obj_name}"', conn)
            assert len(pq_df) == len(sql_df)
            assert list(pq_df.columns) == list(sql_df.columns)
