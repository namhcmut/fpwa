"""Silver layer transformation: cleansing, deduplication, validation, and quarantine."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import BaseModel, ValidationError

from src.contracts import (
    CONTRACT_MODELS,
    ENTITIES,
    PRIMARY_KEYS,
    VALID_SEGMENTS,
)

_SEGMENT_LOOKUP: dict[str, str] = {seg.lower(): seg for seg in VALID_SEGMENTS}
_METADATA_COLUMNS: tuple[str, ...] = ("_batch_id", "_ingested_at")


def _clean_value(value: Any) -> Any:
    """Convert pandas NA/NaN values to None and strip strings."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        return value.strip()
    return value


def _standardize_dataframe(df: pd.DataFrame, entity: str) -> pd.DataFrame:
    """Strip string columns and normalize entity-specific categorical fields."""
    standardized = df.copy()

    for col in standardized.columns:
        if pd.api.types.is_string_dtype(standardized[col]) or standardized[col].dtype == object:
            standardized[col] = standardized[col].map(
                lambda v: v.strip() if isinstance(v, str) else v
            )

    if entity == "customers" and "segment" in standardized.columns:
        standardized["segment"] = standardized["segment"].map(
            lambda v: _SEGMENT_LOOKUP.get(v.lower(), v) if isinstance(v, str) else v
        )

    if entity == "orders" and "status" in standardized.columns:
        standardized["status"] = standardized["status"].map(
            lambda v: v.lower() if isinstance(v, str) else v
        )

    return standardized


def _deduplicate_dataframe(df: pd.DataFrame, primary_key: str) -> tuple[pd.DataFrame, int]:
    """Deduplicate rows by primary key, retaining the latest _ingested_at record."""
    if df.empty:
        return df.reset_index(drop=True), 0

    before_count = len(df)
    working = df.copy()

    if "_ingested_at" in working.columns:
        working["_sort_ingested_at"] = pd.to_datetime(
            working["_ingested_at"], errors="coerce", utc=True
        )
        working = working.sort_values(
            by="_sort_ingested_at",
            ascending=True,
            na_position="first",
            kind="mergesort",
        )
        working = working.drop(columns=["_sort_ingested_at"])

    deduped = working.drop_duplicates(subset=[primary_key], keep="last").reset_index(drop=True)
    duplicates_removed = before_count - len(deduped)
    return deduped, duplicates_removed


def _check_referential_integrity(
    entity: str,
    validated: BaseModel,
    valid_ids: dict[str, set[str]],
) -> str | None:
    """Verify foreign keys against already-validated Silver primary keys."""
    data = validated.model_dump()
    if entity == "orders":
        customer_id = data["customer_id"]
        if customer_id not in valid_ids["customers"]:
            return f"orphan_fk: customer_id '{customer_id}' not found in silver customers"
    elif entity == "order_items":
        missing: list[str] = []
        order_id = data["order_id"]
        product_id = data["product_id"]
        if order_id not in valid_ids["orders"]:
            missing.append(f"order_id '{order_id}' not found in silver orders")
        if product_id not in valid_ids["products"]:
            missing.append(f"product_id '{product_id}' not found in silver products")
        if missing:
            return "orphan_fk: " + "; ".join(missing)
    return None


def _build_empty_silver_df(entity: str, meta_cols: list[str]) -> pd.DataFrame:
    """Create an empty DataFrame matching the Silver contract schema."""
    model = CONTRACT_MODELS[entity]
    dtype_map: dict[str, str] = {}
    for field_name, field_info in model.model_fields.items():
        annotation = field_info.annotation
        if annotation is int:
            dtype_map[field_name] = "int64"
        elif annotation is float:
            dtype_map[field_name] = "float64"
        else:
            dtype_map[field_name] = "object"
    for col in meta_cols:
        dtype_map[col] = "object"
    return pd.DataFrame({col: pd.Series(dtype=dtype) for col, dtype in dtype_map.items()})


def _format_validation_error(exc: ValidationError) -> str:
    """Produce a concise single-line rejection reason from a Pydantic ValidationError."""
    parts = [
        f"{'.'.join(str(loc) for loc in err['loc'])}: {err['msg']}"
        for err in exc.errors()
    ]
    return "schema_validation: " + "; ".join(parts)


def transform_to_silver(
    bronze_dir: Path,
    silver_dir: Path,
    quarantine_dir: Path,
) -> dict[str, dict[str, int]]:
    """Transform Bronze Parquet tables into validated Silver and Quarantine Parquets."""
    silver_dir.mkdir(parents=True, exist_ok=True)
    quarantine_dir.mkdir(parents=True, exist_ok=True)

    stats: dict[str, dict[str, int]] = {}
    valid_ids: dict[str, set[str]] = {entity: set() for entity in ENTITIES}

    for entity in ENTITIES:
        bronze_path = bronze_dir / f"{entity}.parquet"
        raw_df = pd.read_parquet(bronze_path)

        standardized_df = _standardize_dataframe(raw_df, entity)
        primary_key = PRIMARY_KEYS[entity]
        deduped_df, duplicates_removed = _deduplicate_dataframe(standardized_df, primary_key)

        model_cls = CONTRACT_MODELS[entity]
        model_fields = list(model_cls.model_fields.keys())
        meta_cols = [col for col in _METADATA_COLUMNS if col in deduped_df.columns]

        valid_rows: list[dict[str, Any]] = []
        rejected_positions: list[int] = []
        rejection_reasons: list[str] = []

        records = deduped_df.to_dict(orient="records")
        for idx, raw_record in enumerate(records):
            payload = {
                field: _clean_value(raw_record.get(field))
                for field in model_fields
            }
            try:
                validated = model_cls.model_validate(payload)
            except ValidationError as exc:
                rejected_positions.append(idx)
                rejection_reasons.append(_format_validation_error(exc))
                continue

            fk_error = _check_referential_integrity(entity, validated, valid_ids)
            if fk_error is not None:
                rejected_positions.append(idx)
                rejection_reasons.append(fk_error)
                continue

            valid_record = validated.model_dump()
            for meta_col in meta_cols:
                valid_record[meta_col] = _clean_value(raw_record.get(meta_col))
            valid_rows.append(valid_record)
            valid_ids[entity].add(str(valid_record[primary_key]))

        if valid_rows:
            silver_df = pd.DataFrame(valid_rows)
        else:
            silver_df = _build_empty_silver_df(entity, meta_cols)

        quarantine_df = deduped_df.iloc[rejected_positions].copy()
        quarantine_df["_rejection_reason"] = pd.Series(
            rejection_reasons, index=quarantine_df.index, dtype="object"
        )

        silver_df.to_parquet(silver_dir / f"{entity}.parquet", index=False)
        quarantine_df.to_parquet(
            quarantine_dir / f"{entity}_quarantine.parquet", index=False
        )

        stats[entity] = {
            "valid": len(valid_rows),
            "quarantined": len(rejected_positions),
            "duplicates_removed": duplicates_removed,
        }

    return stats
