-- Gold Layer Star Schema DDL (SQLite)
-- Idempotent: drops tables in reverse dependency order before recreating.

DROP TABLE IF EXISTS fct_order_items;
DROP TABLE IF EXISTS fct_orders;
DROP TABLE IF EXISTS dim_date;
DROP TABLE IF EXISTS dim_products;
DROP TABLE IF EXISTS dim_customers;

CREATE TABLE dim_customers (
    customer_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL,
    city TEXT NOT NULL,
    segment TEXT NOT NULL,
    signup_date TEXT NOT NULL
);

CREATE TABLE dim_products (
    product_id TEXT PRIMARY KEY,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    unit_price REAL NOT NULL,
    cost_price REAL NOT NULL,
    unit_margin REAL NOT NULL
);

CREATE TABLE dim_date (
    date_key INTEGER PRIMARY KEY,
    full_date TEXT NOT NULL,
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    day INTEGER NOT NULL,
    day_of_week TEXT NOT NULL,
    is_weekend INTEGER NOT NULL
);

CREATE TABLE fct_orders (
    order_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    order_date_key INTEGER NOT NULL,
    order_timestamp TEXT NOT NULL,
    status TEXT NOT NULL,
    payment_method TEXT NOT NULL,
    shipping_fee REAL NOT NULL,
    gross_amount REAL NOT NULL,
    discount_amount REAL NOT NULL,
    net_amount REAL NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES dim_customers (customer_id),
    FOREIGN KEY (order_date_key) REFERENCES dim_date (date_key)
);

CREATE TABLE fct_order_items (
    order_item_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    order_date_key INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price REAL NOT NULL,
    discount_pct REAL NOT NULL,
    line_gross REAL NOT NULL,
    line_discount REAL NOT NULL,
    line_net REAL NOT NULL,
    line_margin REAL NOT NULL,
    FOREIGN KEY (order_id) REFERENCES fct_orders (order_id),
    FOREIGN KEY (product_id) REFERENCES dim_products (product_id),
    FOREIGN KEY (order_date_key) REFERENCES dim_date (date_key)
);

CREATE INDEX idx_fct_orders_customer_id ON fct_orders (customer_id);
CREATE INDEX idx_fct_orders_order_date_key ON fct_orders (order_date_key);
CREATE INDEX idx_fct_order_items_order_id ON fct_order_items (order_id);
CREATE INDEX idx_fct_order_items_product_id ON fct_order_items (product_id);
CREATE INDEX idx_fct_order_items_order_date_key ON fct_order_items (order_date_key);
