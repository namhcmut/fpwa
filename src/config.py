"""Centralized path configuration for the Medallion Lakehouse."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
BRONZE_DIR = DATA_DIR / "bronze"
SILVER_DIR = DATA_DIR / "silver"
QUARANTINE_DIR = DATA_DIR / "quarantine"
GOLD_DIR = DATA_DIR / "gold"
GOLD_PARQUET_DIR = GOLD_DIR / "parquet"
REPORTS_DIR = DATA_DIR / "reports"
GOLD_DB_PATH = GOLD_DIR / "lakehouse.db"
SQL_DIR = PROJECT_ROOT / "sql"


def ensure_directories(base_dir: Path | None = None) -> dict[str, Path]:
    """Create and return all Medallion layer directories.

    Args:
        base_dir: Optional root data directory override (useful for isolated tests).
            When None, uses the project's default ``DATA_DIR``.

    Returns:
        Dictionary mapping logical layer keys to resolved Path objects.
    """
    root = Path(base_dir) if base_dir is not None else DATA_DIR
    gold_dir = root / "gold"
    paths = {
        "data": root,
        "raw": root / "raw",
        "bronze": root / "bronze",
        "silver": root / "silver",
        "quarantine": root / "quarantine",
        "gold": gold_dir,
        "gold_parquet": gold_dir / "parquet",
        "reports": root / "reports",
        "gold_db": gold_dir / "lakehouse.db",
        "sql": SQL_DIR,
    }
    for key, path in paths.items():
        if key not in {"gold_db", "sql"}:
            path.mkdir(parents=True, exist_ok=True)
    return paths
