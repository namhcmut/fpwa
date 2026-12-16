"""Streamlit + Plotly BI Dashboard for the E-Commerce Medallion Lakehouse."""

from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import GOLD_DB_PATH, REPORTS_DIR
from src.contracts import ENTITIES

st.set_page_config(
    page_title="E-Commerce Medallion Lakehouse",
    layout="wide",
)


@st.cache_data(ttl=60)
def _load_sql_view(db_path_str: str, db_mtime: float, view_name: str) -> pd.DataFrame:
    """Query a Gold SQLite view or table into a DataFrame."""
    _ = db_mtime  # Used to invalidate cache when lakehouse.db updates.
    with closing(sqlite3.connect(db_path_str)) as conn:
        return pd.read_sql_query(f'SELECT * FROM "{view_name}"', conn)


@st.cache_data(ttl=60)
def _load_optional_sql_view(db_path_str: str, db_mtime: float, view_name: str) -> pd.DataFrame:
    """Query an optional Gold SQLite view, returning an empty DataFrame if missing."""
    _ = db_mtime  # Used to invalidate cache when lakehouse.db updates.
    try:
        with closing(sqlite3.connect(db_path_str)) as conn:
            return pd.read_sql_query(f'SELECT * FROM "{view_name}"', conn)
    except sqlite3.OperationalError:
        return pd.DataFrame()
    except pd.errors.DatabaseError as exc:
        if isinstance(exc.__cause__, sqlite3.OperationalError):
            return pd.DataFrame()
        raise


def build_cohort_retention_matrix(cohort_df: pd.DataFrame) -> pd.DataFrame:
    """Pivot cohort retention rows into a sorted cohort_week x week_number matrix."""
    if cohort_df.empty:
        return pd.DataFrame()

    working = cohort_df.copy()
    working["cohort_week"] = working["cohort_week"].astype(str)
    working["week_number"] = working["week_number"].astype(int)
    working["retention_rate_pct"] = working["retention_rate_pct"].astype(float)

    matrix = working.pivot_table(
        index="cohort_week",
        columns="week_number",
        values="retention_rate_pct",
        aggfunc="mean",
    )
    matrix = matrix.sort_index(axis=0, ascending=True)
    matrix = matrix.reindex(sorted(matrix.columns), axis=1)
    return matrix


def _load_dq_report(report_path: Path) -> dict[str, Any] | None:
    """Read dq_report.json using UTF-8 if present."""
    if not report_path.is_file():
        return None
    return json.loads(report_path.read_text(encoding="utf-8"))


def _render_executive_overview(
    daily_df: pd.DataFrame,
    category_df: pd.DataFrame,
    payment_df: pd.DataFrame | None = None,
) -> None:
    """Render Tab 1: Executive Overview KPIs, daily revenue trend, and payment mix."""
    total_net_revenue = float(daily_df["net_revenue"].sum()) if not daily_df.empty else 0.0
    total_orders = int(daily_df["order_count"].sum()) if not daily_df.empty else 0
    avg_order_value = (total_net_revenue / total_orders) if total_orders > 0 else 0.0
    total_gross_margin = (
        float(category_df["total_margin"].sum()) if not category_df.empty else 0.0
    )
    item_revenue = (
        float(category_df["total_revenue"].sum()) if not category_df.empty else 0.0
    )
    margin_pct = (total_gross_margin / item_revenue * 100.0) if item_revenue > 0 else 0.0

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total Net Revenue", f"${total_net_revenue:,.2f}")
    col2.metric("Total Orders", f"{total_orders:,}")
    col3.metric("Avg Order Value", f"${avg_order_value:,.2f}")
    col4.metric(
        "Gross Margin",
        f"${total_gross_margin:,.2f}",
        delta=f"{margin_pct:.1f}% margin rate",
    )

    st.subheader("Daily Revenue Trend")
    if daily_df.empty:
        st.info("No daily revenue rows available.")
    else:
        chart_df = daily_df.sort_values("full_date")
        fig_rev = px.area(
            chart_df,
            x="full_date",
            y="net_revenue",
            labels={"full_date": "Order Date", "net_revenue": "Net Revenue ($)"},
            hover_data=["order_count", "gross_revenue", "discount_amount", "completed_revenue"],
            title="Daily Net Revenue (Non-Cancelled Orders)",
        )
        fig_rev.update_traces(line_width=2.5)
        fig_rev.update_layout(hovermode="x unified", margin=dict(l=20, r=20, t=50, b=20))
        st.plotly_chart(fig_rev, use_container_width=True)

        fig_orders = px.bar(
            chart_df,
            x="full_date",
            y="order_count",
            labels={"full_date": "Order Date", "order_count": "Order Count"},
            title="Daily Order Volume",
        )
        fig_orders.update_layout(margin=dict(l=20, r=20, t=50, b=20))
        st.plotly_chart(fig_orders, use_container_width=True)

    if payment_df is not None and not payment_df.empty:
        st.subheader("Payment Method Performance")
        fig_pay = px.bar(
            payment_df.sort_values("net_revenue", ascending=False),
            x="payment_method",
            y="net_revenue",
            color="payment_method",
            text_auto="$.2s",
            hover_data=["total_orders", "cancellation_rate_pct", "avg_order_value"],
            labels={"payment_method": "Payment Method", "net_revenue": "Net Revenue ($)"},
            title="Net Revenue by Payment Method",
        )
        fig_pay.update_layout(showlegend=False, margin=dict(l=20, r=20, t=50, b=20))
        st.plotly_chart(fig_pay, use_container_width=True)
        st.dataframe(payment_df, use_container_width=True, hide_index=True)


def _render_products_and_categories(
    category_df: pd.DataFrame,
    product_df: pd.DataFrame,
) -> None:
    """Render Tab 2: Category revenue/margin charts and top products table."""
    st.subheader("Category Revenue & Gross Margin")
    if category_df.empty:
        st.info("No category summary data available.")
    else:
        col_left, col_right = st.columns(2)
        with col_left:
            melted = category_df.melt(
                id_vars=["category"],
                value_vars=["total_revenue", "total_margin"],
                var_name="metric",
                value_name="amount",
            )
            melted["metric"] = melted["metric"].replace(
                {"total_revenue": "Net Revenue", "total_margin": "Gross Margin"}
            )
            fig_cat = px.bar(
                melted,
                x="category",
                y="amount",
                color="metric",
                barmode="group",
                labels={"category": "Category", "amount": "USD ($)", "metric": "Metric"},
                title="Revenue vs. Margin by Category",
            )
            fig_cat.update_layout(margin=dict(l=20, r=20, t=50, b=20))
            st.plotly_chart(fig_cat, use_container_width=True)

        with col_right:
            fig_tree = px.treemap(
                category_df,
                path=["category"],
                values="total_revenue",
                color="margin_pct",
                color_continuous_scale="Teal",
                hover_data=["units_sold", "total_margin", "product_count"],
                title="Category Revenue Share (Colored by Margin %)",
            )
            fig_tree.update_layout(margin=dict(l=20, r=20, t=50, b=20))
            st.plotly_chart(fig_tree, use_container_width=True)

        st.dataframe(category_df, use_container_width=True, hide_index=True)

    st.subheader("Top Performing Products")
    if product_df.empty:
        st.info("No product performance data available.")
        return

    categories = ["All"] + sorted(product_df["category"].dropna().unique().tolist())
    selected_cat = st.selectbox("Filter by Category", categories, key="prod_cat_filter")
    filtered_products = (
        product_df
        if selected_cat == "All"
        else product_df[product_df["category"] == selected_cat]
    )
    top_products = filtered_products.sort_values("total_line_net", ascending=False)
    st.dataframe(top_products, use_container_width=True, hide_index=True)


def _render_customer_segments(rfm_df: pd.DataFrame) -> None:
    """Render Tab 3: Customer Segment breakdown and top RFM customers."""
    if rfm_df.empty:
        st.info("No customer RFM data available.")
        return

    segment_summary = (
        rfm_df.groupby("segment", as_index=False)
        .agg(
            customers=("customer_id", "count"),
            total_orders=("total_orders", "sum"),
            total_spend=("total_spend", "sum"),
            avg_order_value=("avg_order_value", "mean"),
        )
        .sort_values("total_spend", ascending=False)
    )
    segment_summary["avg_order_value"] = segment_summary["avg_order_value"].round(2)

    st.subheader("Segment Breakdown")
    col_left, col_right = st.columns(2)
    with col_left:
        fig_seg_spend = px.bar(
            segment_summary,
            x="segment",
            y="total_spend",
            color="segment",
            text_auto="$.2s",
            labels={"segment": "Customer Segment", "total_spend": "Total Spend ($)"},
            title="Total Spend by Customer Segment",
        )
        fig_seg_spend.update_layout(showlegend=False, margin=dict(l=20, r=20, t=50, b=20))
        st.plotly_chart(fig_seg_spend, use_container_width=True)

    with col_right:
        fig_seg_share = px.pie(
            segment_summary,
            names="segment",
            values="customers",
            hole=0.45,
            title="Customer Count by Segment",
        )
        fig_seg_share.update_layout(margin=dict(l=20, r=20, t=50, b=20))
        st.plotly_chart(fig_seg_share, use_container_width=True)

    st.dataframe(segment_summary, use_container_width=True, hide_index=True)

    st.subheader("Top Customers (RFM)")
    segments = ["All"] + sorted(rfm_df["segment"].dropna().unique().tolist())
    selected_seg = st.selectbox("Filter by Segment", segments, key="cust_seg_filter")
    filtered_customers = (
        rfm_df if selected_seg == "All" else rfm_df[rfm_df["segment"] == selected_seg]
    )
    top_customers = filtered_customers.sort_values("total_spend", ascending=False).head(50)
    st.dataframe(top_customers, use_container_width=True, hide_index=True)


def _render_cohort_retention(cohort_df: pd.DataFrame) -> None:
    """Render Tab 4: Weekly customer cohort retention heatmap and table."""
    st.subheader("Weekly Customer Cohort Retention")
    if cohort_df.empty:
        st.info(
            "No cohort retention data available. "
            "Run `python -m src.pipeline run --seed 42 --days 60` to populate `vw_cohort_retention`."
        )
        return

    total_cohorts = int(cohort_df["cohort_week"].nunique())
    week0_df = cohort_df[cohort_df["week_number"] == 0]
    acquired_customers = int(week0_df["cohort_size"].sum()) if not week0_df.empty else 0
    week1_df = cohort_df[cohort_df["week_number"] == 1]
    avg_week1_retention = (
        f"{float(week1_df['retention_rate_pct'].mean()):.1f}%"
        if not week1_df.empty
        else "N/A"
    )

    col1, col2, col3 = st.columns(3)
    col1.metric("Total Cohorts", f"{total_cohorts:,}")
    col2.metric("Acquired Customers", f"{acquired_customers:,}")
    col3.metric("Avg Week-1 Retention %", avg_week1_retention)

    matrix = build_cohort_retention_matrix(cohort_df)
    if not matrix.empty:
        x_labels = [f"Week {col}" for col in matrix.columns]
        y_labels = [str(idx) for idx in matrix.index]
        fig_heatmap = px.imshow(
            matrix.values,
            x=x_labels,
            y=y_labels,
            zmin=0,
            zmax=100,
            text_auto=".1f",
            color_continuous_scale="Blues",
            aspect="auto",
            labels={
                "x": "Weeks Since First Order",
                "y": "Cohort Week",
                "color": "Retention (%)",
            },
            title="Weekly Customer Cohort Retention Rate (%)",
        )
        fig_heatmap.update_layout(margin=dict(l=20, r=20, t=50, b=20))
        st.plotly_chart(fig_heatmap, use_container_width=True)

    st.subheader("Cohort Retention Details")
    st.dataframe(cohort_df, use_container_width=True, hide_index=True)


def _render_data_quality(dq_report: dict[str, Any] | None) -> None:
    """Render Tab 5: Data Quality check results and Silver vs. Quarantine counts."""
    if dq_report is None:
        st.warning(
            f"Data quality report not found at `{REPORTS_DIR / 'dq_report.json'}`. "
            "Run `python -m src.pipeline check` to generate it."
        )
        return

    overall_passed = bool(dq_report.get("overall_passed", False))
    summary = dq_report.get("summary", {})

    if overall_passed:
        st.success("All automated Data Quality checks PASSED.")
    else:
        st.error("One or more Data Quality checks FAILED.")

    silver_rows = summary.get("silver_rows", {})
    quarantined_rows = summary.get("quarantined_rows", {})
    total_silver = (
        sum(silver_rows.values()) if isinstance(silver_rows, dict) else int(silver_rows or 0)
    )
    total_quarantined = (
        sum(quarantined_rows.values())
        if isinstance(quarantined_rows, dict)
        else int(quarantined_rows or 0)
    )

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total Checks", int(summary.get("total_checks", 0)))
    col2.metric("Passed", int(summary.get("passed", 0)))
    col3.metric("Failed", int(summary.get("failed", 0)))
    col4.metric("Silver / Quarantined", f"{total_silver:,} / {total_quarantined:,}")
    st.caption(f"Report generated at: `{dq_report.get('generated_at', 'unknown')}`")

    st.subheader("Automated Check Details")
    checks = dq_report.get("checks", [])
    if checks:
        checks_df = pd.DataFrame(
            [
                {
                    "Check": c.get("name"),
                    "Status": "PASS" if c.get("passed") else "FAIL",
                    "Details": json.dumps(c.get("details", {})),
                }
                for c in checks
            ]
        )
        st.dataframe(checks_df, use_container_width=True, hide_index=True)

    st.subheader("Silver vs. Quarantine Counts per Entity")
    if isinstance(silver_rows, dict) and isinstance(quarantined_rows, dict):
        entity_rows = []
        for entity in ENTITIES:
            valid = int(silver_rows.get(entity, 0))
            quarantined = int(quarantined_rows.get(entity, 0))
            total = valid + quarantined
            q_rate = (quarantined / total * 100.0) if total > 0 else 0.0
            entity_rows.append(
                {
                    "entity": entity,
                    "silver_rows": valid,
                    "quarantined_rows": quarantined,
                    "quarantine_rate_pct": round(q_rate, 2),
                }
            )
        entity_df = pd.DataFrame(entity_rows)

        melted = entity_df.melt(
            id_vars=["entity"],
            value_vars=["silver_rows", "quarantined_rows"],
            var_name="layer",
            value_name="row_count",
        )
        melted["layer"] = melted["layer"].replace(
            {"silver_rows": "Silver (Valid)", "quarantined_rows": "Quarantine (Invalid)"}
        )
        fig_sq = px.bar(
            melted,
            x="entity",
            y="row_count",
            color="layer",
            barmode="group",
            labels={"entity": "Entity", "row_count": "Rows", "layer": "Status"},
            title="Silver Valid vs. Quarantined Records by Entity",
        )
        fig_sq.update_layout(margin=dict(l=20, r=20, t=50, b=20))
        st.plotly_chart(fig_sq, use_container_width=True)
        st.dataframe(entity_df, use_container_width=True, hide_index=True)

    gold_rows = summary.get("gold_rows", {})
    if isinstance(gold_rows, dict) and gold_rows:
        st.subheader("Gold Layer Table Row Counts")
        gold_df = pd.DataFrame(
            [{"table": tbl, "row_count": cnt} for tbl, cnt in gold_rows.items()]
        )
        st.dataframe(gold_df, use_container_width=True, hide_index=True)


def main() -> None:
    """Render the Streamlit Lakehouse Dashboard."""
    st.title("E-Commerce Medallion Data Lakehouse")
    st.caption("Local Bronze -> Silver -> Gold analytics & automated data quality observability")

    if not GOLD_DB_PATH.is_file():
        st.warning(f"Gold database not found at `{GOLD_DB_PATH}`.")
        st.info(
            "Run the Medallion pipeline first to generate data and build the Gold layer:\n\n"
            "```bash\npython -m src.pipeline run --seed 42 --days 60\n```"
        )
        st.stop()

    db_mtime = GOLD_DB_PATH.stat().st_mtime
    db_path_str = str(GOLD_DB_PATH)

    daily_df = _load_sql_view(db_path_str, db_mtime, "vw_daily_revenue")
    category_df = _load_sql_view(db_path_str, db_mtime, "vw_category_summary")
    product_df = _load_sql_view(db_path_str, db_mtime, "vw_product_performance")
    rfm_df = _load_sql_view(db_path_str, db_mtime, "vw_customer_rfm")
    cohort_df = _load_optional_sql_view(db_path_str, db_mtime, "vw_cohort_retention")
    payment_df = _load_optional_sql_view(db_path_str, db_mtime, "vw_payment_method_summary")
    dq_report = _load_dq_report(REPORTS_DIR / "dq_report.json")

    tab1, tab2, tab3, tab4, tab5 = st.tabs(
        [
            "Executive Overview",
            "Products & Categories",
            "Customer Segments & RFM",
            "Cohort Retention",
            "Data Quality & Observability",
        ]
    )

    with tab1:
        _render_executive_overview(daily_df, category_df, payment_df)

    with tab2:
        _render_products_and_categories(category_df, product_df)

    with tab3:
        _render_customer_segments(rfm_df)

    with tab4:
        _render_cohort_retention(cohort_df)

    with tab5:
        _render_data_quality(dq_report)


if __name__ == "__main__":
    main()
