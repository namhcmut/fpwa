"""Deterministic synthetic raw data generator with controlled dirty-record injection."""

from __future__ import annotations

import csv
import json
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from src.contracts import VALID_ORDER_STATUSES, VALID_SEGMENTS

ANCHOR_END_DATE = date(2026, 12, 1)

_FIRST_NAMES: tuple[str, ...] = (
    "Alice",
    "Bob",
    "Clara",
    "David",
    "Elena",
    "Frank",
    "Grace",
    "Henry",
    "Iris",
    "Jack",
    "Karen",
    "Liam",
    "Maya",
    "Noah",
    "Olivia",
    "Peter",
    "Quinn",
    "Rachel",
    "Samuel",
    "Tina",
)

_LAST_NAMES: tuple[str, ...] = (
    "Anderson",
    "Brooks",
    "Carter",
    "Diaz",
    "Evans",
    "Foster",
    "Garcia",
    "Hayes",
    "Ingram",
    "Jenkins",
    "Keller",
    "Lopez",
    "Miller",
    "Nguyen",
    "Owens",
    "Patel",
    "Reed",
    "Silva",
    "Turner",
    "Walker",
)

_CITIES: tuple[str, ...] = (
    "New York",
    "San Francisco",
    "Chicago",
    "Austin",
    "Seattle",
    "Boston",
    "Denver",
    "Atlanta",
    "Miami",
    "Portland",
)

_EMAIL_DOMAINS: tuple[str, ...] = (
    "example.com",
    "shopmail.io",
    "acme.org",
    "retailhub.net",
)

_CATEGORIES: tuple[str, ...] = (
    "Electronics",
    "Home & Kitchen",
    "Office",
    "Accessories",
    "Fitness",
)

_PRODUCT_ADJECTIVES: tuple[str, ...] = (
    "Pro",
    "Compact",
    "Wireless",
    "Smart",
    "Ergonomic",
    "Portable",
    "Ultra",
    "Classic",
)

_PRODUCT_NOUNS: tuple[str, ...] = (
    "Keyboard",
    "Mouse",
    "Monitor Stand",
    "Desk Lamp",
    "Headphones",
    "Water Bottle",
    "Backpack",
    "USB Hub",
    "Charger",
    "Notebook",
)

_PAYMENT_METHODS: tuple[str, ...] = (
    "credit_card",
    "debit_card",
    "bank_transfer",
    "paypal",
)

_DISCOUNT_CHOICES: tuple[float, ...] = (0.0, 0.0, 0.0, 0.05, 0.1, 0.15, 0.2)


def _dirty_budgets(count: int) -> tuple[int, int, int]:
    """Compute bounded (duplicates, invalid, whitespace_or_casing) counts."""
    if count <= 0:
        return (0, 0, 0)
    if count >= 25:
        n_dups = max(1, round(count * 0.01))
        n_invalid = max(2, round(count * 0.02))
        n_ws = max(1, round(count * 0.02))
    elif count >= 15:
        n_dups = 1
        n_invalid = 1
        n_ws = 1
    elif count >= 8:
        n_dups = 0
        n_invalid = 1
        n_ws = 1
    else:
        n_dups = 0
        n_invalid = 0
        n_ws = 0
    return (n_dups, n_invalid, n_ws)


def _generate_customers(
    rng: random.Random,
    n_customers: int,
    end_date: date,
    window_days: int,
) -> tuple[list[dict[str, str]], list[str]]:
    """Build clean customer rows plus controlled duplicates, casing, and invalid rows."""
    clean_rows: list[dict[str, str]] = []
    signup_span = max(window_days + 180, 180)
    for idx in range(1, n_customers + 1):
        first = rng.choice(_FIRST_NAMES)
        last = rng.choice(_LAST_NAMES)
        customer_id = f"CUST-{idx:05d}"
        full_name = f"{first} {last}"
        domain = rng.choice(_EMAIL_DOMAINS)
        email = f"{first.lower()}.{last.lower()}.{idx}@{domain}"
        city = rng.choice(_CITIES)
        segment = rng.choices(VALID_SEGMENTS, weights=(0.6, 0.25, 0.15), k=1)[0]
        signup_offset = rng.randint(1, signup_span)
        signup_date = (end_date - timedelta(days=signup_offset)).isoformat()
        clean_rows.append(
            {
                "customer_id": customer_id,
                "full_name": full_name,
                "email": email,
                "city": city,
                "segment": segment,
                "signup_date": signup_date,
            }
        )

    valid_ids = [row["customer_id"] for row in clean_rows]
    n_dups, n_invalid, n_ws = _dirty_budgets(n_customers)

    # Inject whitespace/casing variations that Silver should normalize and keep.
    if n_ws > 0 and clean_rows:
        ws_indices = rng.sample(range(len(clean_rows)), k=min(n_ws, len(clean_rows)))
        segment_variants = ("smb", "  SMB  ", " enterprise ", "  Consumer  ")
        for pos, row_idx in enumerate(ws_indices):
            clean_rows[row_idx]["segment"] = segment_variants[pos % len(segment_variants)]
            clean_rows[row_idx]["city"] = f"  {clean_rows[row_idx]['city']}  "

    rows = list(clean_rows)

    # Duplicate primary keys from valid rows.
    for _ in range(n_dups):
        if clean_rows:
            rows.append(dict(rng.choice(clean_rows)))

    # Invalid customer records that Silver must quarantine.
    bad_emails = ("", "malformed-email", "bad email@example.com", "no-tld@domain")
    for idx in range(n_invalid):
        rows.append(
            {
                "customer_id": f"CUST-BAD-{idx + 1:03d}",
                "full_name": f"{rng.choice(_FIRST_NAMES)} {rng.choice(_LAST_NAMES)}",
                "email": bad_emails[idx % len(bad_emails)],
                "city": rng.choice(_CITIES),
                "segment": rng.choice(VALID_SEGMENTS),
                "signup_date": (end_date - timedelta(days=rng.randint(1, 90))).isoformat(),
            }
        )

    rng.shuffle(rows)
    return rows, valid_ids


def _generate_products(
    rng: random.Random,
    n_products: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build clean product rows plus controlled duplicates, whitespace, and invalid rows."""
    clean_rows: list[dict[str, Any]] = []
    for idx in range(1, n_products + 1):
        product_id = f"PROD-{idx:04d}"
        adj = _PRODUCT_ADJECTIVES[(idx - 1) % len(_PRODUCT_ADJECTIVES)]
        noun = _PRODUCT_NOUNS[(idx - 1) % len(_PRODUCT_NOUNS)]
        product_name = f"{adj} {noun} {idx}"
        category = _CATEGORIES[(idx - 1) % len(_CATEGORIES)]
        unit_price = round(rng.uniform(12.0, 350.0), 2)
        margin_ratio = rng.uniform(0.4, 0.75)
        cost_price = round(max(1.0, unit_price * margin_ratio), 2)
        if cost_price >= unit_price:
            cost_price = round(unit_price * 0.7, 2)
        clean_rows.append(
            {
                "product_id": product_id,
                "product_name": product_name,
                "category": category,
                "unit_price": unit_price,
                "cost_price": cost_price,
            }
        )

    valid_catalog = [dict(row) for row in clean_rows]
    n_dups, n_invalid, n_ws = _dirty_budgets(n_products)

    if n_ws > 0 and clean_rows:
        ws_indices = rng.sample(range(len(clean_rows)), k=min(n_ws, len(clean_rows)))
        for row_idx in ws_indices:
            clean_rows[row_idx]["category"] = f"  {clean_rows[row_idx]['category']}  "
            clean_rows[row_idx]["product_name"] = f" {clean_rows[row_idx]['product_name']} "

    rows = list(clean_rows)

    for _ in range(n_dups):
        if clean_rows:
            rows.append(dict(rng.choice(clean_rows)))

    for idx in range(n_invalid):
        if idx % 2 == 0:
            # cost_price > unit_price
            rows.append(
                {
                    "product_id": f"PROD-BAD-{idx + 1:03d}",
                    "product_name": f"Broken Margin Item {idx + 1}",
                    "category": rng.choice(_CATEGORIES),
                    "unit_price": 25.00,
                    "cost_price": 45.00,
                }
            )
        else:
            # negative unit_price
            rows.append(
                {
                    "product_id": f"PROD-BAD-{idx + 1:03d}",
                    "product_name": f"Negative Price Item {idx + 1}",
                    "category": rng.choice(_CATEGORIES),
                    "unit_price": -19.99,
                    "cost_price": 10.00,
                }
            )

    rng.shuffle(rows)
    return rows, valid_catalog


def _generate_orders_and_items(
    rng: random.Random,
    n_orders: int,
    customer_ids: list[str],
    products: list[dict[str, Any]],
    end_date: date,
    window_days: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build orders and 1-4 items per valid order, with controlled dirty records."""
    start_date = end_date - timedelta(days=max(window_days, 1) - 1)
    clean_orders: list[dict[str, Any]] = []
    clean_items: list[dict[str, Any]] = []
    item_seq = 1

    for idx in range(1, n_orders + 1):
        order_id = f"ORD-{idx:06d}"
        customer_id = rng.choice(customer_ids)
        day_offset = rng.randint(0, max(window_days - 1, 0))
        order_day = start_date + timedelta(days=day_offset)
        order_ts = datetime.combine(
            order_day,
            time(
                hour=rng.randint(0, 23),
                minute=rng.randint(0, 59),
                second=rng.randint(0, 59),
            ),
        ).isoformat()
        status = rng.choices(
            VALID_ORDER_STATUSES,
            weights=(0.72, 0.13, 0.10, 0.05),
            k=1,
        )[0]
        payment_method = rng.choice(_PAYMENT_METHODS)
        shipping_fee = round(rng.choice((0.0, 4.99, 7.99, 12.99, 19.99)), 2)

        clean_orders.append(
            {
                "order_id": order_id,
                "customer_id": customer_id,
                "order_timestamp": order_ts,
                "status": status,
                "payment_method": payment_method,
                "shipping_fee": shipping_fee,
            }
        )

        if products:
            n_items_for_order = rng.randint(1, 4)
            for _ in range(n_items_for_order):
                product = rng.choice(products)
                clean_items.append(
                    {
                        "order_item_id": f"ITEM-{item_seq:06d}",
                        "order_id": order_id,
                        "product_id": product["product_id"],
                        "quantity": rng.randint(1, 5),
                        "unit_price": product["unit_price"],
                        "discount_pct": rng.choice(_DISCOUNT_CHOICES),
                    }
                )
                item_seq += 1

    valid_order_ids = [row["order_id"] for row in clean_orders]

    # Orders dirty injection
    o_dups, o_invalid, o_ws = _dirty_budgets(n_orders)
    if o_ws > 0 and clean_orders:
        ws_indices = rng.sample(range(len(clean_orders)), k=min(o_ws, len(clean_orders)))
        status_variants = ("  Completed  ", " PENDING ", "  cancelled", "Refunded  ")
        for pos, row_idx in enumerate(ws_indices):
            clean_orders[row_idx]["status"] = status_variants[pos % len(status_variants)]

    order_rows = list(clean_orders)
    for _ in range(o_dups):
        if clean_orders:
            order_rows.append(dict(rng.choice(clean_orders)))

    for idx in range(o_invalid):
        ts = datetime.combine(end_date - timedelta(days=rng.randint(0, max(window_days - 1, 0))), time(12, 0, 0)).isoformat()
        if idx % 2 == 0:
            # Invalid status
            order_rows.append(
                {
                    "order_id": f"ORD-BAD-{idx + 1:04d}",
                    "customer_id": rng.choice(customer_ids) if customer_ids else "CUST-00001",
                    "order_timestamp": ts,
                    "status": "unknown_err",
                    "payment_method": rng.choice(_PAYMENT_METHODS),
                    "shipping_fee": 5.99,
                }
            )
        else:
            # Orphan customer_id
            order_rows.append(
                {
                    "order_id": f"ORD-BAD-{idx + 1:04d}",
                    "customer_id": "CUST-999999",
                    "order_timestamp": ts,
                    "status": "completed",
                    "payment_method": rng.choice(_PAYMENT_METHODS),
                    "shipping_fee": 5.99,
                }
            )

    rng.shuffle(order_rows)

    # Order items dirty injection
    i_dups, i_invalid, i_ws = _dirty_budgets(len(clean_items))
    if i_ws > 0 and clean_items:
        ws_indices = rng.sample(range(len(clean_items)), k=min(i_ws, len(clean_items)))
        for row_idx in ws_indices:
            clean_items[row_idx]["product_id"] = f"  {clean_items[row_idx]['product_id']}  "

    item_rows = list(clean_items)
    for _ in range(i_dups):
        if clean_items:
            item_rows.append(dict(rng.choice(clean_items)))

    for idx in range(i_invalid):
        target_order_id = rng.choice(valid_order_ids) if valid_order_ids else "ORD-000001"
        target_product = rng.choice(products) if products else {"product_id": "PROD-0001", "unit_price": 25.0}
        mode = idx % 3
        if mode == 0:
            # Negative quantity
            item_rows.append(
                {
                    "order_item_id": f"ITEM-BAD-{idx + 1:04d}",
                    "order_id": target_order_id,
                    "product_id": target_product["product_id"],
                    "quantity": -2,
                    "unit_price": target_product["unit_price"],
                    "discount_pct": 0.0,
                }
            )
        elif mode == 1:
            # discount_pct > 0.8
            item_rows.append(
                {
                    "order_item_id": f"ITEM-BAD-{idx + 1:04d}",
                    "order_id": target_order_id,
                    "product_id": target_product["product_id"],
                    "quantity": 1,
                    "unit_price": target_product["unit_price"],
                    "discount_pct": 0.95,
                }
            )
        else:
            # Orphan product_id
            item_rows.append(
                {
                    "order_item_id": f"ITEM-BAD-{idx + 1:04d}",
                    "order_id": target_order_id,
                    "product_id": "PROD-999999",
                    "quantity": 1,
                    "unit_price": target_product["unit_price"],
                    "discount_pct": 0.0,
                }
            )

    rng.shuffle(item_rows)
    return order_rows, item_rows


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    """Write rows to CSV using explicit UTF-8 encoding."""
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    """Write rows to JSON Lines using explicit UTF-8 encoding."""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def generate_raw_dataset(
    raw_dir: Path,
    seed: int = 42,
    days: int = 60,
    n_customers: int = 200,
    n_products: int = 40,
    n_orders: int = 800,
) -> dict[str, int]:
    """Generate deterministic raw e-commerce CSV and JSONL files with realistic dirty records.

    Args:
        raw_dir: Target directory where raw files are written.
        seed: Random seed ensuring reproducible output across runs.
        days: Number of historical days ending at ``ANCHOR_END_DATE`` for orders.
        n_customers: Number of base valid customers to generate.
        n_products: Number of base valid products to generate.
        n_orders: Number of base valid orders to generate.

    Returns:
        Mapping from entity name (``customers``, ``products``, ``orders``,
        ``order_items``) to total raw rows written.
    """
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    window_days = max(days, 1)

    customers, valid_customer_ids = _generate_customers(
        rng=rng,
        n_customers=n_customers,
        end_date=ANCHOR_END_DATE,
        window_days=window_days,
    )
    products, valid_catalog = _generate_products(
        rng=rng,
        n_products=n_products,
    )
    orders, order_items = _generate_orders_and_items(
        rng=rng,
        n_orders=n_orders,
        customer_ids=valid_customer_ids,
        products=valid_catalog,
        end_date=ANCHOR_END_DATE,
        window_days=window_days,
    )

    _write_csv(
        raw_dir / "customers.csv",
        fieldnames=[
            "customer_id",
            "full_name",
            "email",
            "city",
            "segment",
            "signup_date",
        ],
        rows=customers,
    )
    _write_csv(
        raw_dir / "products.csv",
        fieldnames=[
            "product_id",
            "product_name",
            "category",
            "unit_price",
            "cost_price",
        ],
        rows=products,
    )
    _write_jsonl(raw_dir / "orders.jsonl", orders)
    _write_jsonl(raw_dir / "order_items.jsonl", order_items)

    return {
        "customers": len(customers),
        "products": len(products),
        "orders": len(orders),
        "order_items": len(order_items),
    }
