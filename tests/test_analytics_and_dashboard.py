"""Tests for new Gold analytics views, Streamlit dashboard cohort retention, and CI/Docker configs."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
import pytest
import yaml
from streamlit.testing.v1 import AppTest

from app.dashboard import _load_optional_sql_view, build_cohort_retention_matrix
from src.config import PROJECT_ROOT, SQL_DIR
from src.pipeline import run_pipeline

EXPECTED_COHORT_COLUMNS = [
    "cohort_week",
    "week_number",
    "cohort_size",
    "active_customers",
    "retention_rate_pct",
    "order_count",
    "cohort_revenue",
]

EXPECTED_PAYMENT_COLUMNS = [
    "payment_method",
    "total_orders",
    "completed_orders",
    "pending_orders",
    "cancelled_orders",
    "refunded_orders",
    "cancellation_rate_pct",
    "gross_revenue",
    "net_revenue",
    "shipping_revenue",
    "avg_order_value",
]


@pytest.fixture(scope="module")
def gold_pipeline_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Run the Medallion pipeline once per module for read-only Gold view & dashboard checks."""
    base_dir = tmp_path_factory.mktemp("lakehouse_m2")
    result = run_pipeline(base_dir=base_dir, seed=42, days=60)
    assert result["dq_report"]["overall_passed"] is True
    return base_dir


def _init_empty_gold_db(db_path: Path) -> sqlite3.Connection:
    """Create an empty SQLite Gold schema with all analytical views."""
    schema_sql = (SQL_DIR / "01_create_star_schema.sql").read_text(encoding="utf-8")
    views_sql = (SQL_DIR / "02_analytics_views.sql").read_text(encoding="utf-8")
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(schema_sql)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(views_sql)
    return conn


def test_vw_cohort_retention_columns_order_and_invariants(gold_pipeline_dir: Path) -> None:
    """vw_cohort_retention exposes exact columns, ascending order, and retention invariants."""
    db_path = gold_pipeline_dir / "gold" / "lakehouse.db"
    with closing(sqlite3.connect(db_path)) as conn:
        df = pd.read_sql_query("SELECT * FROM vw_cohort_retention", conn)

    assert list(df.columns) == EXPECTED_COHORT_COLUMNS
    assert not df.empty

    # Ascending order by (cohort_week, week_number)
    sorted_df = df.sort_values(["cohort_week", "week_number"], ascending=[True, True]).reset_index(
        drop=True
    )
    pd.testing.assert_frame_equal(df.reset_index(drop=True), sorted_df)

    # Every cohort must have week_number == 0 with 100% retention and active_customers == cohort_size
    week0 = df[df["week_number"] == 0]
    assert len(week0) == df["cohort_week"].nunique()
    assert (week0["retention_rate_pct"] == 100.0).all()
    assert (week0["active_customers"] == week0["cohort_size"]).all()

    # Global invariants
    assert (df["week_number"] >= 0).all()
    assert (df["cohort_size"] >= 1).all()
    assert (df["active_customers"] >= 0).all()
    assert (df["active_customers"] <= df["cohort_size"]).all()
    assert (df["retention_rate_pct"] >= 0.0).all()
    assert (df["retention_rate_pct"] <= 100.0).all()
    assert (df["order_count"] >= df["active_customers"]).all()


def test_vw_cohort_retention_excludes_cancelled_and_handles_empty(tmp_path: Path) -> None:
    """Cancelled orders are excluded from cohort assignment/metrics and empty fct_orders returns 0 rows."""
    db_path = tmp_path / "synthetic_gold.db"
    with closing(_init_empty_gold_db(db_path)) as conn:
        # Empty fct_orders returns 0 rows cleanly
        empty_df = pd.read_sql_query("SELECT * FROM vw_cohort_retention", conn)
        assert list(empty_df.columns) == EXPECTED_COHORT_COLUMNS
        assert empty_df.empty

        conn.executemany(
            "INSERT INTO dim_customers VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("C1", "Alice", "a@example.com", "NY", "Consumer", "2026-01-01"),
                ("C2", "Bob", "b@example.com", "LA", "Corporate", "2026-01-01"),
                ("C3", "Cara", "c@example.com", "SF", "Consumer", "2026-01-01"),
            ],
        )
        # 2026-10-05 (Monday) and 2026-10-12 (Monday, +1 week)
        conn.executemany(
            "INSERT INTO dim_date VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (20261005, "2026-10-05", 2026, 10, 5, "Monday", 0),
                (20261012, "2026-10-12", 2026, 10, 12, "Monday", 0),
            ],
        )
        # C1: cancelled in W0, completed in W1 -> cohort_week should be 2026-10-12 (week 0)
        # C2: completed in W0, cancelled in W1 -> cohort_week 2026-10-05, NOT active in W1
        # C3: only cancelled -> excluded entirely
        conn.executemany(
            "INSERT INTO fct_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("O1", "C1", 20261005, "2026-10-05T10:00:00", "cancelled", "credit_card", 5.0, 999.0, 0.0, 999.0),
                ("O2", "C1", 20261012, "2026-10-12T10:00:00", "completed", "credit_card", 5.0, 100.0, 0.0, 100.0),
                ("O3", "C2", 20261005, "2026-10-05T12:00:00", "completed", "paypal", 5.0, 50.0, 0.0, 50.0),
                ("O4", "C2", 20261012, "2026-10-12T12:00:00", "cancelled", "paypal", 5.0, 200.0, 0.0, 200.0),
                ("O5", "C3", 20261005, "2026-10-05T15:00:00", "cancelled", "debit_card", 5.0, 300.0, 0.0, 300.0),
            ],
        )
        conn.commit()

        df = pd.read_sql_query("SELECT * FROM vw_cohort_retention", conn)

    assert len(df) == 2
    assert list(df["cohort_week"]) == ["2026-10-05", "2026-10-12"]
    assert (df["week_number"] == 0).all()
    assert (df["cohort_size"] == 1).all()
    assert (df["active_customers"] == 1).all()
    assert (df["retention_rate_pct"] == 100.0).all()
    assert (df["order_count"] == 1).all()
    assert list(df["cohort_revenue"]) == [50.0, 100.0]


def test_vw_payment_method_summary_and_reconciliation(
    gold_pipeline_dir: Path, tmp_path: Path
) -> None:
    """vw_payment_method_summary matches schema, status sums, cancellation %, daily revenue, and empty DB."""
    db_path = gold_pipeline_dir / "gold" / "lakehouse.db"
    with closing(sqlite3.connect(db_path)) as conn:
        pay_df = pd.read_sql_query("SELECT * FROM vw_payment_method_summary", conn)
        daily_df = pd.read_sql_query("SELECT * FROM vw_daily_revenue", conn)

    assert list(pay_df.columns) == EXPECTED_PAYMENT_COLUMNS
    assert not pay_df.empty

    status_sum = (
        pay_df["completed_orders"]
        + pay_df["pending_orders"]
        + pay_df["cancelled_orders"]
        + pay_df["refunded_orders"]
    )
    assert (pay_df["total_orders"] == status_sum).all()

    expected_cancel_rate = (pay_df["cancelled_orders"] * 100.0 / pay_df["total_orders"]).round(2)
    assert pay_df["cancellation_rate_pct"].tolist() == pytest.approx(
        expected_cancel_rate.tolist(), abs=1e-9
    )

    assert float(pay_df["net_revenue"].sum()) == pytest.approx(
        float(daily_df["net_revenue"].sum()), abs=0.05
    )

    # Empty fct_orders returns 0 rows cleanly
    empty_db = tmp_path / "empty_gold.db"
    with closing(_init_empty_gold_db(empty_db)) as conn:
        empty_pay = pd.read_sql_query("SELECT * FROM vw_payment_method_summary", conn)
    assert list(empty_pay.columns) == EXPECTED_PAYMENT_COLUMNS
    assert empty_pay.empty


def test_build_cohort_retention_matrix_empty_and_out_of_order() -> None:
    """build_cohort_retention_matrix handles empty DataFrames, ascending sorting, and NaN gaps."""
    assert build_cohort_retention_matrix(pd.DataFrame()).empty

    fixture = pd.DataFrame(
        [
            {"cohort_week": "2026-10-12", "week_number": 1, "retention_rate_pct": 50.0},
            {"cohort_week": "2026-10-05", "week_number": 2, "retention_rate_pct": 25.0},
            {"cohort_week": "2026-10-12", "week_number": 0, "retention_rate_pct": 100.0},
            {"cohort_week": "2026-10-05", "week_number": 0, "retention_rate_pct": 100.0},
        ]
    )
    matrix = build_cohort_retention_matrix(fixture)

    assert matrix.shape == (2, 3)
    assert list(matrix.index) == ["2026-10-05", "2026-10-12"]
    assert list(matrix.columns) == [0, 1, 2]
    assert matrix.loc["2026-10-05", 0] == 100.0
    assert pd.isna(matrix.loc["2026-10-05", 1])
    assert matrix.loc["2026-10-05", 2] == 25.0
    assert matrix.loc["2026-10-12", 0] == 100.0
    assert matrix.loc["2026-10-12", 1] == 50.0
    assert pd.isna(matrix.loc["2026-10-12", 2])


def test_load_optional_sql_view_returns_empty_when_missing(tmp_path: Path) -> None:
    """_load_optional_sql_view gracefully returns an empty DataFrame if the view does not exist."""
    legacy_db = tmp_path / "legacy_lakehouse.db"
    with closing(sqlite3.connect(legacy_db)) as conn:
        conn.execute("CREATE TABLE dummy (id INTEGER PRIMARY KEY)")
        conn.commit()

    df = _load_optional_sql_view(
        str(legacy_db),
        legacy_db.stat().st_mtime,
        "vw_non_existent_view",
    )
    assert isinstance(df, pd.DataFrame)
    assert df.empty


def test_dashboard_apptest_renders_all_tabs_with_valid_data(
    gold_pipeline_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AppTest renders app/dashboard.py cleanly with 5 tabs including Cohort Retention."""
    monkeypatch.setattr("src.config.GOLD_DB_PATH", gold_pipeline_dir / "gold" / "lakehouse.db")
    monkeypatch.setattr("src.config.REPORTS_DIR", gold_pipeline_dir / "reports")

    at = AppTest.from_file(str(PROJECT_ROOT / "app" / "dashboard.py")).run(timeout=30)

    assert not at.exception
    tab_labels = [tab.label for tab in at.tabs]
    assert len(tab_labels) == 5
    assert "Cohort Retention" in tab_labels
    assert tab_labels == [
        "Executive Overview",
        "Products & Categories",
        "Customer Segments & RFM",
        "Cohort Retention",
        "Data Quality & Observability",
    ]


def test_dashboard_apptest_missing_db_shows_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AppTest stops gracefully with a warning when GOLD_DB_PATH does not exist."""
    missing_db = tmp_path / "missing" / "lakehouse.db"
    monkeypatch.setattr("src.config.GOLD_DB_PATH", missing_db)
    monkeypatch.setattr("src.config.REPORTS_DIR", tmp_path / "reports")

    at = AppTest.from_file(str(PROJECT_ROOT / "app" / "dashboard.py")).run(timeout=30)

    assert not at.exception
    assert len(at.warning) >= 1
    assert "Gold database not found" in at.warning[0].value


def test_ci_and_container_configs_valid() -> None:
    """CI workflow and Docker files exist and satisfy deployment & test contracts."""
    ci_path = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"
    dockerfile_path = PROJECT_ROOT / "Dockerfile"
    compose_path = PROJECT_ROOT / "docker-compose.yml"
    dockerignore_path = PROJECT_ROOT / ".dockerignore"

    for path in (ci_path, dockerfile_path, compose_path, dockerignore_path):
        assert path.is_file(), f"Missing required file: {path}"

    ci_data = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    assert isinstance(ci_data, dict)
    # PyYAML 1.1 parses unquoted `on:` as boolean True
    on_config = ci_data.get("on", ci_data.get(True))
    assert isinstance(on_config, dict)
    assert "push" in on_config
    assert "pull_request" in on_config

    ci_text = ci_path.read_text(encoding="utf-8")
    assert "pytest" in ci_text
    assert "src.pipeline" in ci_text

    dockerfile_text = dockerfile_path.read_text(encoding="utf-8")
    assert "EXPOSE 8501" in dockerfile_text
    assert "app/dashboard.py" in dockerfile_text

    compose_data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    assert isinstance(compose_data, dict)
    services = compose_data.get("services", {})
    assert "dashboard" in services
    dashboard_svc = services["dashboard"]
    assert any("8501:8501" in str(p) for p in dashboard_svc.get("ports", []))
    assert any("/app/data" in str(v) for v in dashboard_svc.get("volumes", []))
