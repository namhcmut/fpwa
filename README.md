# E-Commerce Modern Local Data Lakehouse (Medallion Architecture)

An end-to-end **Data Engineering** portfolio project implementing a deterministic, idempotent **Medallion Lakehouse (Raw → Bronze → Silver → Gold)** with Pydantic v2 Data Contracts, dead-letter Quarantine tables, SQLite Star Schema + Analytical Views, automated Data Quality gates, and a Streamlit + Plotly BI dashboard.

> Built and audited using **Antigravity Multi-Agent** workflows (Contract-First Coordinator, parallel specialist Subagents, and a `run_workflow` Python DAG audit).

## Architecture

```mermaid
flowchart LR
    RAW["Raw Layer<br/>customers.csv, products.csv<br/>orders.jsonl, order_items.jsonl"] --> BRONZE["Bronze Layer (Parquet)<br/>Schema-on-read + _batch_id<br/>+ _ingestion_manifest.json"]
    BRONZE --> SILVER["Silver Layer (Parquet)<br/>Standardized, Deduplicated<br/>Pydantic v2 + FK Validated"]
    BRONZE --> QUARANTINE["Quarantine (Parquet)<br/>Bad rows + _rejection_reason"]
    SILVER --> GOLD["Gold Layer<br/>SQLite Star Schema + Views<br/>+ Gold Parquet Exports"]
    GOLD --> DQ["Automated DQ Gate<br/>7 Checks -> dq_report.json"]
    GOLD --> BI["Streamlit + Plotly<br/>Executive & DQ Dashboard"]
    DQ --> BI
```

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Contracts & Validation** | Python 3.13, Pydantic v2 |
| **Storage & Compute** | Apache Parquet (`pyarrow`), Pandas, SQLite (`PRAGMA foreign_keys = ON`) |
| **Data Modeling** | Star Schema (`dim_customers`, `dim_products`, `dim_date`, `fct_orders`, `fct_order_items`) + 6 Analytical Views |
| **Orchestration & CLI** | `click` (`python -m src.pipeline run` / `check`) |
| **Testing & Quality** | `pytest`, Automated 7-check DQ Engine |
| **BI & Observability** | Streamlit + Plotly |
| **Deployment & CI** | Docker, Docker Compose, GitHub Actions CI |

## Star Schema & Analytical Views

- **Dimensions**: `dim_customers`, `dim_products` (with `unit_margin`), `dim_date` (`date_key` YYYYMMDD)
- **Facts**: `fct_orders` (`gross_amount`, `discount_amount`, `net_amount`), `fct_order_items` (`line_gross`, `line_discount`, `line_net`, `line_margin`)
- **Views** (`sql/02_analytics_views.sql`):
  - `vw_daily_revenue`
  - `vw_product_performance`
  - `vw_customer_rfm`
  - `vw_category_summary`
  - `vw_cohort_retention`
  - `vw_payment_method_summary`

## Sample Run Results (`--seed 42 --days 60`)

- **Bronze ingested**: `206` customers, `43` products, `824` orders, `2,053` order items
- **Silver valid / Quarantine / Duplicates removed**:
  - `customers`: `200` valid | `4` quarantined | `2` duplicates removed
  - `products`: `40` valid | `2` quarantined | `1` duplicate removed
  - `orders`: `800` valid | `16` quarantined | `8` duplicates removed
  - `order_items`: `1,993` valid | `40` quarantined | `20` duplicates removed
- **Gold Star Schema**: `dim_customers (200)`, `dim_products (40)`, `dim_date (60)`, `fct_orders (800)`, `fct_order_items (1,993)`
- **Data Quality Gate**: **7/7 checks passed** (`overall_passed: true`), revenue reconciliation exact (`870,815.01` vs `870,815.01`, diff `0.0`).

## Quickstart

```powershell
# 1. Run the full Medallion pipeline + Data Quality gate
python -m src.pipeline run --seed 42 --days 60

# 2. Re-run Data Quality checks on existing Gold/Silver layers
python -m src.pipeline check

# 3. Run automated tests
pytest -v

# 4. Launch the interactive Streamlit dashboard locally
streamlit run app/dashboard.py

# 5. Or build & run everything in Docker Compose (http://localhost:8501)
docker compose up --build
```

## Project Structure

```text
├── .github/workflows/ci.yml      # GitHub Actions CI (pytest + pipeline run/check)
├── Dockerfile                    # Container image for pipeline bootstrap + Streamlit
├── docker-compose.yml            # Single-command dashboard deployment (port 8501)
├── app/dashboard.py              # Streamlit + Plotly BI & DQ observability app
├── docs/multi_agent_playbook.md  # Guide to the Multi-Agent patterns used to build this repo
├── sql/
│   ├── 01_create_star_schema.sql # Idempotent Star Schema DDL
│   └── 02_analytics_views.sql    # 6 BI analytical views
├── src/
│   ├── config.py                 # Centralized paths & isolated test directory helper
│   ├── contracts.py              # Pydantic v2 Data Contracts (Single Source of Truth)
│   ├── generator.py              # Deterministic synthetic e-commerce generator (+ dirty data)
│   ├── bronze.py                 # Raw -> Bronze Parquet + manifest
│   ├── silver.py                 # Clean, deduplicate, validate, quarantine
│   ├── gold.py                   # Star Schema builder + Gold Parquet export
│   ├── quality.py                # 7 automated Data Quality checks
│   └── pipeline.py               # Click CLI orchestrator
├── tests/                        # Isolated pytest suite using tmp_path
└── workflows/portfolio_audit.py  # Antigravity run_workflow parallel code & SQL audit DAG
```
