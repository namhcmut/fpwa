-- Gold Layer Analytical Views (SQLite)
-- Idempotent: drops and recreates each analytical view.

DROP VIEW IF EXISTS vw_daily_revenue;
CREATE VIEW vw_daily_revenue AS
SELECT
    d.date_key,
    d.full_date,
    COUNT(CASE WHEN o.status != 'cancelled' THEN 1 END) AS order_count,
    ROUND(COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN o.gross_amount ELSE 0.0 END), 0.0), 2) AS gross_revenue,
    ROUND(COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN o.discount_amount ELSE 0.0 END), 0.0), 2) AS discount_amount,
    ROUND(COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN o.net_amount ELSE 0.0 END), 0.0), 2) AS net_revenue,
    ROUND(COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN o.shipping_fee ELSE 0.0 END), 0.0), 2) AS shipping_fee,
    ROUND(COALESCE(SUM(CASE WHEN o.status = 'completed' THEN o.net_amount ELSE 0.0 END), 0.0), 2) AS completed_revenue
FROM dim_date d
JOIN fct_orders o ON d.date_key = o.order_date_key
GROUP BY d.date_key, d.full_date
ORDER BY d.date_key;

DROP VIEW IF EXISTS vw_product_performance;
CREATE VIEW vw_product_performance AS
SELECT
    p.product_id,
    p.product_name,
    p.category,
    COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN oi.quantity ELSE 0 END), 0) AS units_sold,
    ROUND(COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN oi.line_net ELSE 0.0 END), 0.0), 2) AS total_line_net,
    ROUND(COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN oi.line_margin ELSE 0.0 END), 0.0), 2) AS total_margin,
    COUNT(DISTINCT CASE WHEN o.status != 'cancelled' THEN oi.order_id END) AS order_count
FROM dim_products p
LEFT JOIN fct_order_items oi ON p.product_id = oi.product_id
LEFT JOIN fct_orders o ON oi.order_id = o.order_id
GROUP BY p.product_id, p.product_name, p.category
ORDER BY total_line_net DESC, p.product_id ASC;

DROP VIEW IF EXISTS vw_customer_rfm;
CREATE VIEW vw_customer_rfm AS
SELECT
    c.customer_id,
    c.full_name,
    c.segment,
    c.city,
    COUNT(CASE WHEN o.status != 'cancelled' THEN 1 END) AS total_orders,
    ROUND(COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN o.net_amount ELSE 0.0 END), 0.0), 2) AS total_spend,
    ROUND(
        COALESCE(
            AVG(CASE WHEN o.status != 'cancelled' THEN o.net_amount END),
            0.0
        ),
        2
    ) AS avg_order_value,
    MAX(CASE WHEN o.status != 'cancelled' THEN d.full_date END) AS last_order_date
FROM dim_customers c
LEFT JOIN fct_orders o ON c.customer_id = o.customer_id
LEFT JOIN dim_date d ON o.order_date_key = d.date_key
GROUP BY c.customer_id, c.full_name, c.segment, c.city
ORDER BY total_spend DESC, c.customer_id ASC;

DROP VIEW IF EXISTS vw_category_summary;
CREATE VIEW vw_category_summary AS
SELECT
    p.category,
    COUNT(DISTINCT p.product_id) AS product_count,
    COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN oi.quantity ELSE 0 END), 0) AS units_sold,
    ROUND(COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN oi.line_net ELSE 0.0 END), 0.0), 2) AS total_revenue,
    ROUND(COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN oi.line_margin ELSE 0.0 END), 0.0), 2) AS total_margin,
    ROUND(
        CASE
            WHEN COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN oi.line_net ELSE 0.0 END), 0.0) > 0
            THEN (
                COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN oi.line_margin ELSE 0.0 END), 0.0)
                / COALESCE(SUM(CASE WHEN o.status != 'cancelled' THEN oi.line_net ELSE 0.0 END), 0.0)
            ) * 100.0
            ELSE 0.0
        END,
        2
    ) AS margin_pct
FROM dim_products p
LEFT JOIN fct_order_items oi ON p.product_id = oi.product_id
LEFT JOIN fct_orders o ON oi.order_id = o.order_id
GROUP BY p.category
ORDER BY total_revenue DESC, p.category ASC;

DROP VIEW IF EXISTS vw_cohort_retention;
CREATE VIEW vw_cohort_retention AS
WITH first_orders AS (
    SELECT
        o.customer_id,
        date(MIN(d.full_date), 'weekday 0', '-6 days') AS cohort_week
    FROM fct_orders o
    JOIN dim_date d ON o.order_date_key = d.date_key
    WHERE o.status != 'cancelled'
    GROUP BY o.customer_id
),
cohort_sizes AS (
    SELECT
        cohort_week,
        COUNT(DISTINCT customer_id) AS cohort_size
    FROM first_orders
    GROUP BY cohort_week
),
activity AS (
    SELECT
        fo.cohort_week,
        CAST(
            ROUND(
                (julianday(date(d.full_date, 'weekday 0', '-6 days')) - julianday(fo.cohort_week)) / 7.0
            ) AS INTEGER
        ) AS week_number,
        COUNT(DISTINCT o.customer_id) AS active_customers,
        COUNT(DISTINCT o.order_id) AS order_count,
        ROUND(COALESCE(SUM(o.net_amount), 0.0), 2) AS cohort_revenue
    FROM fct_orders o
    JOIN dim_date d ON o.order_date_key = d.date_key
    JOIN first_orders fo ON o.customer_id = fo.customer_id
    WHERE o.status != 'cancelled'
    GROUP BY
        fo.cohort_week,
        CAST(
            ROUND(
                (julianday(date(d.full_date, 'weekday 0', '-6 days')) - julianday(fo.cohort_week)) / 7.0
            ) AS INTEGER
        )
)
SELECT
    a.cohort_week,
    a.week_number,
    cs.cohort_size,
    a.active_customers,
    ROUND(
        CASE
            WHEN cs.cohort_size > 0
            THEN CAST(a.active_customers AS REAL) * 100.0 / cs.cohort_size
            ELSE 0.0
        END,
        2
    ) AS retention_rate_pct,
    a.order_count,
    a.cohort_revenue
FROM activity a
JOIN cohort_sizes cs ON a.cohort_week = cs.cohort_week
ORDER BY a.cohort_week ASC, a.week_number ASC;

DROP VIEW IF EXISTS vw_payment_method_summary;
CREATE VIEW vw_payment_method_summary AS
SELECT
    payment_method,
    COUNT(*) AS total_orders,
    COUNT(CASE WHEN status = 'completed' THEN 1 END) AS completed_orders,
    COUNT(CASE WHEN status = 'pending' THEN 1 END) AS pending_orders,
    COUNT(CASE WHEN status = 'cancelled' THEN 1 END) AS cancelled_orders,
    COUNT(CASE WHEN status = 'refunded' THEN 1 END) AS refunded_orders,
    ROUND(
        CASE
            WHEN COUNT(*) > 0
            THEN (COUNT(CASE WHEN status = 'cancelled' THEN 1 END) * 100.0) / COUNT(*)
            ELSE 0.0
        END,
        2
    ) AS cancellation_rate_pct,
    ROUND(COALESCE(SUM(CASE WHEN status != 'cancelled' THEN gross_amount ELSE 0.0 END), 0.0), 2) AS gross_revenue,
    ROUND(COALESCE(SUM(CASE WHEN status != 'cancelled' THEN net_amount ELSE 0.0 END), 0.0), 2) AS net_revenue,
    ROUND(COALESCE(SUM(CASE WHEN status != 'cancelled' THEN shipping_fee ELSE 0.0 END), 0.0), 2) AS shipping_revenue,
    ROUND(COALESCE(AVG(CASE WHEN status != 'cancelled' THEN net_amount END), 0.0), 2) AS avg_order_value
FROM fct_orders
GROUP BY payment_method
ORDER BY net_revenue DESC, payment_method ASC;
