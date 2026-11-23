CREATE TABLE IF NOT EXISTS customers (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL CHECK(length(trim(name)) > 0),
 phone TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
) STRICT;
CREATE TABLE IF NOT EXISTS services (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE CHECK(length(trim(name)) > 0),
 price_cents INTEGER NOT NULL CHECK(price_cents > 0),
 minutes INTEGER NOT NULL CHECK(minutes > 0),
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
) STRICT;
CREATE TABLE IF NOT EXISTS workdays (
 day TEXT PRIMARY KEY, capacity_minutes INTEGER NOT NULL CHECK(capacity_minutes > 0)
) STRICT;
CREATE TABLE IF NOT EXISTS orders (
 id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
 due_date TEXT NOT NULL, work_day TEXT REFERENCES workdays(day),
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','in_progress','ready','delivered','cancelled')),
 created_on TEXT NOT NULL, CHECK(due_date >= created_on), CHECK(work_day IS NULL OR work_day <= due_date)
) STRICT;
CREATE TABLE IF NOT EXISTS order_items (
 id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id),
 service_id INTEGER NOT NULL REFERENCES services(id), service_name TEXT NOT NULL,
 quantity INTEGER NOT NULL CHECK(quantity > 0),
 unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents > 0),
 unit_minutes INTEGER NOT NULL CHECK(unit_minutes > 0), UNIQUE(order_id,service_id)
) STRICT;
CREATE TABLE IF NOT EXISTS payments (
 id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id),
 amount_cents INTEGER NOT NULL CHECK(amount_cents > 0), paid_on TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS idx_orders_work_day ON orders(work_day,status);
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id);
CREATE INDEX IF NOT EXISTS idx_orders_due ON orders(due_date,status);
CREATE INDEX IF NOT EXISTS idx_payments_order ON payments(order_id);
