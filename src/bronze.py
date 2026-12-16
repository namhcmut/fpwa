"""Bronze layer ingestion: schema-on-read loading from raw files to Parquet."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from src.contracts import CONTRACT_MODELS, ENTITIES

_CSV_ENTITIES: frozenset[str] = frozenset({"customers", "products"})
_JSONL_ENTITIES: frozenset[str] = frozenset({"orders", "order_items"})


def _read_csv_raw(file_path: Path) -> pd.DataFrame:
    """Read a raw CSV file safely as strings without coercing empty cells to NaN."""
    return pd.read_csv(
        file_path,
        dtype=str,
        keep_default_na=False,
        encoding="utf-8",
    )


def _coerce_mixed_object_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize object columns with heterogeneous types to strings for Parquet stability."""
    for col in df.columns:
        if df[col].dtype == object:
            non_null_types = {type(val) for val in df[col] if not pd.isna(val)}
            if len(non_null_types) > 1:
                df[col] = df[col].map(lambda val: None if pd.isna(val) else str(val))
    return df


def _read_jsonl_raw(file_path: Path, entity: str) -> pd.DataFrame:
    """Read a raw JSON Lines file safely, preserving raw scalar strings and dirty rows."""
    records: list[dict[str, Any]] = []
    with file_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                records.append(json.loads(stripped))

    if not records:
        columns = list(CONTRACT_MODELS[entity].model_fields.keys())
        return pd.DataFrame(columns=columns)

    df = pd.DataFrame(records)
    return _coerce_mixed_object_columns(df)


def ingest_to_bronze(
    raw_dir: Path,
    bronze_dir: Path,
    batch_id: str,
) -> dict[str, int]:
    """Ingest raw CSV/JSONL files into Bronze Parquet tables with batch metadata.

    Args:
        raw_dir: Directory containing raw entity files.
        bronze_dir: Destination directory for Bronze Parquet files and manifest.
        batch_id: Identifier for the current ingestion batch.

    Returns:
        Mapping from entity name to total ingested Bronze row count.
    """
    raw_dir = Path(raw_dir)
    bronze_dir = Path(bronze_dir)
    bronze_dir.mkdir(parents=True, exist_ok=True)

    ingested_at = datetime.now(timezone.utc).isoformat()
    row_counts: dict[str, int] = {}

    for entity in ENTITIES:
        if entity in _CSV_ENTITIES:
            source_path = raw_dir / f"{entity}.csv"
            if not source_path.exists():
                raise FileNotFoundError(f"Missing raw CSV file: {source_path}")
            df = _read_csv_raw(source_path)
        elif entity in _JSONL_ENTITIES:
            source_path = raw_dir / f"{entity}.jsonl"
            if not source_path.exists():
                raise FileNotFoundError(f"Missing raw JSONL file: {source_path}")
            df = _read_jsonl_raw(source_path, entity=entity)
        else:
            raise ValueError(f"Unsupported entity configured: {entity!r}")

        df["_batch_id"] = batch_id
        df["_ingested_at"] = ingested_at

        target_path = bronze_dir / f"{entity}.parquet"
        df.to_parquet(target_path, index=False, engine="pyarrow")
        row_counts[entity] = len(df)

    manifest = {
        "batch_id": batch_id,
        "ingested_at": ingested_at,
        "row_counts": row_counts,
    }
    manifest_path = bronze_dir / "_ingestion_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return row_counts
