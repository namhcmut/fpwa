"""Gold layer builder: Star Schema SQLite warehouse, analytical views, and Parquet exports."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path

import pandas as pd

GOLD_TABLES: tuple[str, ...] = (
    "dim_customers",
    "dim_products",
    "dim_date",
    "fct_orders",
    "fct_order_items",
)

GOLD_VIEWS: tuple[str, ...] = (
    "vw_daily_revenue",
    "vw_product_performance",
    "vw_customer_rfm",
    "vw_category_summary",
    "vw_cohort_retention",
    "vw_payment_method_summary",
)

_DIM_DATE_COLUMNS: list[str] = [
    "date_key",
    "full_date",
    "year",
    "month",
    "day",
    "day_of_week",
    "is_weekend",
]

_FCT_ORDERS_COLUMNS: list[str] = [
    "order_id",
    "customer_id",
    "order_date_key",
    "order_timestamp",
    "status",
    "payment_method",
    "shipping_fee",
    "gross_amount",
    "discount_amount",
    "net_amount",
]

_FCT_ORDER_ITEMS_COLUMNS: list[str] = [
    "order_item_id",
    "order_id",
    "product_id",
    "order_date_key",
    "quantity",
    "unit_price",
    "discount_pct",
    "line_gross",
    "line_discount",
    "line_net",
    "line_margin",
]


def _build_dim_customers(customers_df: pd.DataFrame) -> pd.DataFrame:
    """Select Gold customer dimension attributes."""
    cols = ["customer_id", "full_name", "email", "city", "segment", "signup_date"]
    return customers_df[cols].copy()


def _build_dim_products(products_df: pd.DataFrame) -> pd.DataFrame:
    """Build Gold product dimension with unit_margin."""
    dim_products = products_df[
        ["product_id", "product_name", "category", "unit_price", "cost_price"]
    ].copy()
    dim_products["unit_price"] = dim_products["unit_price"].astype(float).round(2)
    dim_products["cost_price"] = dim_products["cost_price"].astype(float).round(2)
    dim_products["unit_margin"] = (
        dim_products["unit_price"] - dim_products["cost_price"]
    ).round(2)
    return dim_products


def _build_dim_date(unique_dates: list[date]) -> pd.DataFrame:
    """Build Gold date dimension from sorted unique order dates."""
    if not unique_dates:
        return pd.DataFrame(columns=_DIM_DATE_COLUMNS)

    rows = [
        {
            "date_key": int(d.strftime("%Y%m%d")),
            "full_date": d.isoformat(),
            "year": d.year,
            "month": d.month,
            "day": d.day,
            "day_of_week": d.strftime("%A"),
            "is_weekend": 1 if d.weekday() >= 5 else 0,
        }
        for d in sorted(unique_dates)
    ]
    return pd.DataFrame(rows, columns=_DIM_DATE_COLUMNS)


def _build_fct_order_items(
    order_items_df: pd.DataFrame,
    order_date_map: dict[str, int],
    product_cost_map: dict[str, float],
) -> pd.DataFrame:
    """Build Gold order item fact table with reconciled line-level metrics."""
    if order_items_df.empty:
        return pd.DataFrame(columns=_FCT_ORDER_ITEMS_COLUMNS)

    fct_items = order_items_df[
        ["order_item_id", "order_id", "product_id", "quantity", "unit_price", "discount_pct"]
    ].copy()
    fct_items["order_date_key"] = fct_items["order_id"].map(order_date_map).astype(int)
    fct_items["quantity"] = fct_items["quantity"].astype(int)
    fct_items["unit_price"] = fct_items["unit_price"].astype(float)
    fct_items["discount_pct"] = fct_items["discount_pct"].astype(float)

    product_costs = fct_items["product_id"].map(product_cost_map).astype(float)
    qty = fct_items["quantity"]
    price = fct_items["unit_price"]
    disc_pct = fct_items["discount_pct"]

    fct_items["line_gross"] = (qty * price).round(2)
    fct_items["line_discount"] = (qty * price * disc_pct).round(2)
    fct_items["line_net"] = (fct_items["line_gross"] - fct_items["line_discount"]).round(2)
    fct_items["line_margin"] = (fct_items["line_net"] - (qty * product_costs)).round(2)

    return fct_items[_FCT_ORDER_ITEMS_COLUMNS]


def _build_fct_orders(
    orders_df: pd.DataFrame,
    order_date_keys: list[int],
    fct_order_items: pd.DataFrame,
) -> pd.DataFrame:
    """Build Gold orders fact table aggregated from fct_order_items."""
    if orders_df.empty:
        return pd.DataFrame(columns=_FCT_ORDERS_COLUMNS)

    fct_orders = orders_df[
        ["order_id", "customer_id", "order_timestamp", "status", "payment_method", "shipping_fee"]
    ].copy()
    fct_orders["order_date_key"] = order_date_keys
    fct_orders["shipping_fee"] = fct_orders["shipping_fee"].astype(float).round(2)

    if fct_order_items.empty:
        fct_orders["gross_amount"] = 0.0
        fct_orders["discount_amount"] = 0.0
        fct_orders["net_amount"] = 0.0
    else:
        order_totals = (
            fct_order_items.groupby("order_id", as_index=False)[
                ["line_gross", "line_discount", "line_net"]
            ]
            .sum()
            .rename(
                columns={
                    "line_gross": "gross_amount",
                    "line_discount": "discount_amount",
                    "line_net": "net_amount",
                }
            )
        )
        fct_orders = fct_orders.merge(order_totals, on="order_id", how="left")
        for col in ("gross_amount", "discount_amount", "net_amount"):
            fct_orders[col] = fct_orders[col].fillna(0.0).round(2)

    return fct_orders[_FCT_ORDERS_COLUMNS]


def build_gold_layer(
    silver_dir: Path,
    gold_db_path: Path,
    gold_parquet_dir: Path,
    sql_dir: Path,
) -> dict[str, int]:
    """Build the Gold Star Schema in SQLite and export all tables and views to Parquet."""
    gold_db_path.parent.mkdir(parents=True, exist_ok=True)
    gold_parquet_dir.mkdir(parents=True, exist_ok=True)

    customers_df = pd.read_parquet(silver_dir / "customers.parquet")
    products_df = pd.read_parquet(silver_dir / "products.parquet")
    orders_df = pd.read_parquet(silver_dir / "orders.parquet")
    order_items_df = pd.read_parquet(silver_dir / "order_items.parquet")

    parsed_dates = [
        datetime.fromisoformat(str(ts)).date()
        for ts in orders_df["order_timestamp"]
    ]
    order_date_keys = [int(d.strftime("%Y%m%d")) for d in parsed_dates]
    unique_dates = sorted(set(parsed_dates))

    dim_customers = _build_dim_customers(customers_df)
    dim_products = _build_dim_products(products_df)
    dim_date = _build_dim_date(unique_dates)

    order_date_map = dict(zip(orders_df["order_id"], order_date_keys))
    product_cost_map = dict(zip(products_df["product_id"], products_df["cost_price"]))

    fct_order_items = _build_fct_order_items(
        order_items_df, order_date_map, product_cost_map
    )
    fct_orders = _build_fct_orders(orders_df, order_date_keys, fct_order_items)

    tables_to_load: dict[str, pd.DataFrame] = {
        "dim_customers": dim_customers,
        "dim_products": dim_products,
        "dim_date": dim_date,
        "fct_orders": fct_orders,
        "fct_order_items": fct_order_items,
    }

    schema_sql = (sql_dir / "01_create_star_schema.sql").read_text(encoding="utf-8")
    views_sql = (sql_dir / "02_analytics_views.sql").read_text(encoding="utf-8")

    conn = sqlite3.connect(gold_db_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(schema_sql)
        conn.execute("PRAGMA foreign_keys = ON;")

        for table_name in GOLD_TABLES:
            tables_to_load[table_name].to_sql(
                table_name, conn, if_exists="append", index=False
            )
        conn.commit()

        conn.executescript(views_sql)

        for name in (*GOLD_TABLES, *GOLD_VIEWS):
            exported_df = pd.read_sql_query(f"SELECT * FROM {name}", conn)
            exported_df.to_parquet(gold_parquet_dir / f"{name}.parquet", index=False)
    finally:
        conn.close()

    return {table_name: len(df) for table_name, df in tables_to_load.items()}
