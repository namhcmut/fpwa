# Multi-Agent Playbook: Học qua Dự án Data Engineering Portfolio

Tài liệu này tóm tắt chính xác **những gì chúng ta vừa thực hành** để xây dựng dự án **Modern Local Data Lakehouse** bằng các cơ chế Multi-Agent trong Antigravity.

---

## 1. Kiến trúc phối hợp đã áp dụng

### Pha 1 — Contract-First Coordinator (Agent chính)
Trước khi gọi bất kỳ subagent nào, Agent chính đóng vai **Coordinator / Tech Lead** để tạo "Single Source of Truth":
- `src/config.py`: quy ước tên các tầng (`raw`, `bronze`, `silver`, `quarantine`, `gold`, `reports`) và hàm `ensure_directories(base_dir)` giúp test chạy cô lập trên `tmp_path`.
- `src/contracts.py`: định nghĩa cứng schema Pydantic v2 (`CustomerRecord`, `ProductRecord`, `OrderRecord`, `OrderItemRecord`), `ENTITIES`, và `PRIMARY_KEYS`.

> **Bài học cốt lõi:** Trong multi-agent, nếu không khóa **Data Contract** và **phân quyền file (file ownership)** trước khi chạy song song, các agent rất dễ đặt lệch tên cột, lệch kiểu dữ liệu hoặc ghi đè file của nhau.

---

### Pha 2 — Parallel Specialist Subagents (`define_subagent` + `invoke_subagent`)
Chúng ta định nghĩa 3 vai trò chuyên biệt và chạy đồng thời ở background:

1. **`de-ingestion-engineer`** (sở hữu `src/generator.py`, `src/bronze.py`)
   - Tạo dữ liệu giả lập có chủ đích chứa ~3–7% dữ liệu bẩn (trùng PK, sai email, `cost_price > unit_price`, orphan FK).
   - Nạp Raw -> Bronze Parquet kèm `_batch_id`, `_ingested_at`, `_ingestion_manifest.json`.
2. **`de-transform-engineer`** (sở hữu `src/silver.py`, `src/gold.py`, `sql/*.sql`)
   - Chuẩn hóa, khử trùng theo `_ingested_at`, kiểm tra Pydantic + FK, đẩy dòng lỗi sang `data/quarantine/*_quarantine.parquet`.
   - Dựng Star Schema SQLite (`dim_*`, `fct_*`) + 4 views phân tích + xuất Gold Parquet.
3. **`de-quality-app-engineer`** (sở hữu `src/quality.py`, `src/pipeline.py`, `app/dashboard.py`)
   - Viết 7 bài kiểm tra chất lượng dữ liệu tự động (`dq_report.json`), CLI `click`, và dashboard Streamlit + Plotly.

Sau đó, subagent thứ 4 **`de-qa-tester`** kiểm thử độc lập bằng `pytest` trên `tmp_path` và chạy lặp pipeline 2 lần để chứng minh tính **idempotent**.

> **Khi nào dùng Subagents:** Khi công việc chia tự nhiên thành 2–5 đầu việc độc lập theo vai trò, hoặc khi bạn muốn giữ context của agent chính gọn sạch. Nếu cần chỉnh sửa một agent đã làm xong, dùng `send_message` để nhắn tiếp cho đúng `conversationId` đó thay vì tạo lại từ đầu.

---

### Pha 3 — Dynamic Workflow (`run_workflow` Python DAG)
File `workflows/portfolio_audit.py` minh họa mô hình **DAG lập trình bằng Python**, cực kỳ gần gũi với Airflow/Prefect:

- `phase("Discover")`: quét 8 file Python & SQL mục tiêu.
- `phase("Parallel Code & SQL Audit")`: dùng `parallel(existing_files, make_audit_agent)` để fan-out đồng thời **8 agent `model="flash"`**. Mỗi agent bị ép trả về đúng `AUDIT_SCHEMA` (JSON: `file`, `score`, `strengths`, `issues`).
- `phase("Aggregate Report")`: gom toàn bộ kết quả JSON, tính điểm trung bình (`7.5/10`) và liệt kê vấn đề.

**Những lỗi thực tế được phát hiện ngay từ lần audit này:**
1. `src/bronze.py`: `_coerce_mixed_object_columns` dùng `val is not None` nên bỏ sót `float('nan')` trong JSONL bị thiếu key -> sửa thành `pd.isna(val)`.
2. `src/gold.py`: kết nối SQLite chưa bật `PRAGMA foreign_keys = ON;` -> đã bổ sung.
3. `src/quality.py`: truy vấn `net_amount < 0` có thể bỏ lọt giá trị `NULL` -> đã thêm `IS NULL OR`.

> **Khi nào dùng `run_workflow`:** Khi bạn cần fan-out qua N file/bảng/tác vụ lặp lại có cấu trúc, cần ép output theo **JSON Schema** làm contract, và muốn tiết kiệm chi phí bằng `model="flash"` cho các nhánh song song.

---

## 2. Bài tập thực hành tiếp theo cho bạn: Agent Team (`/teamwork`)

Dự án hiện tại đã sẵn sàng để bạn tự tay trải nghiệm cơ chế thứ 3 (**Swarm / Agent Team**). Bạn có thể mở một tin nhắn mới và thử gõ:

```text
/teamwork Hãy nâng cấp dự án Lakehouse này để sẵn sàng deploy thực tế:
1) Thêm Dockerfile + docker-compose.yml chạy Streamlit dashboard
2) Thêm GitHub Actions CI (.github/workflows/ci.yml) chạy pytest và pipeline check
3) Thêm 2 SQL views mới hoặc biểu đồ cohort retention trong app/dashboard.py
```

Khi chạy `/teamwork`, bạn sẽ thấy các worker tự phối hợp với nhau trên **bảng tin chung (shared message board)** và làm việc trên workspace riêng (`share`) trước khi gộp lại.
