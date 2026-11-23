# TailorTrack

A Python CLI for a small tailoring workshop. It records alteration orders, reserves daily work capacity, tracks deposits and balances, and prevents unfinished or unpaid orders from being delivered. SQLite keeps the records between runs. No external Python packages or database server are required.

## Requirements and setup

Use Python 3.10+ with SQLite 3.37+ (STRICT tables). Development checks used Python 3.13 and SQLite 3.50. Run commands from this directory. On systems where the interpreter is named `python`, replace `python3` accordingly.

```bash
python3 --version
python3 -c 'import sqlite3; print(sqlite3.sqlite_version)'
python3 cli.py --help
python3 cli.py init
```

The default database is `tailortrack.db` beside `cli.py`. `init` preserves an already initialized database. It refuses nonempty databases without a recognized schema version. To choose another file, put `--db PATH` **before** the command. The parent directory must already exist. Only `init` creates a missing database. This local tool intentionally permits an explicitly selected database outside the project directory; it does not manage or delete directories.

```bash
python3 cli.py --db demo.db init
```

## Complete example

Use a fresh `demo.db` for the following sequence; IDs assume an empty database. `TODAY` uses the machine's local calendar date. The example is for bash/zsh; in another shell replace `"$TODAY"` with today's `YYYY-MM-DD` date. Run the sequence on the same day.

```bash
TODAY=$(python3 -c 'from datetime import date; print(date.today().isoformat())')
python3 cli.py --db demo.db customer add --name "Demo Customer" --phone "+90 555 000 0000"
python3 cli.py --db demo.db service add --name "Trouser hemming" --price 150.00 --minutes 30
python3 cli.py --db demo.db service add --name "Jacket adjustment" --price 400.00 --minutes 90
python3 cli.py --db demo.db workday --day "$TODAY" --capacity 240
python3 cli.py --db demo.db order create --customer 1 --due "$TODAY" --item 1:2 --item 2:1
python3 cli.py --db demo.db order schedule --id 1 --day "$TODAY"
python3 cli.py --db demo.db payment --order 1 --amount 200.00
python3 cli.py --db demo.db order status --id 1 --to in_progress
python3 cli.py --db demo.db order status --id 1 --to ready
python3 cli.py --db demo.db payment --order 1 --amount 500.00
python3 cli.py --db demo.db order status --id 1 --to delivered
python3 cli.py --db demo.db order show --id 1
python3 cli.py --db demo.db order list
python3 cli.py --db demo.db report workload
python3 cli.py --db demo.db report balances
python3 cli.py --db demo.db report overdue
```

Expected order total: **70000 kuruş (700 TRY)**, estimated work: **150 minutes**, balance after both payments: **0**. The day retains 150 allocated minutes and has 90 available minutes. Completed work does not create new capacity on that same day.

All successful results are JSON on stdout. Monetary fields ending in `_cents` are integer **kuruş**, not TRY; divide by 100 for TRY. Payment and service-price arguments accept TRY with a decimal point and up to two decimal places. Errors go to stderr: exit code 1 for application/database errors, 2 for invalid arguments, and 130 for Ctrl+C.

## CRUD and other commands

These additional examples follow the complete example above:

```bash
python3 cli.py --db demo.db customer list
python3 cli.py --db demo.db customer update --id 1 --phone "+90 555 000 0001"
python3 cli.py --db demo.db service list
python3 cli.py --db demo.db service update --id 1 --price 175.00 --minutes 35
python3 cli.py --db demo.db customer add --name "Temporary customer" --phone "123"
python3 cli.py --db demo.db customer delete --id 2
python3 cli.py --db demo.db service add --name "Temporary service" --price 10 --minutes 5
python3 cli.py --db demo.db service delete --id 3
python3 cli.py --db demo.db customer update --id 1 --active 0
python3 cli.py --db demo.db customer update --id 1 --active 1
python3 cli.py --db demo.db service update --id 2 --active 0
python3 cli.py --db demo.db service update --id 2 --active 1
python3 cli.py --db demo.db order create --customer 1 --due "$TODAY" --item 1:1
python3 cli.py --db demo.db order status --id 2 --to cancelled
python3 cli.py order create --help
```

Updates accept any of the fields shown by their `--help`, but require at least one change. Delete removes unused customer/service records. Foreign keys block deletion when history exists; deactivate them instead. Historical orders and payments are retained. Reschedule a pending order by running `order schedule` again. Configure or update a day's capacity with `workday`.

## Business policies

- One work station, up to 1440 capacity minutes per day. Each order must fit entirely within one configured day; multi-day jobs are outside this version.
- A new order has one or more distinct service lines. `--item SERVICE_ID:QUANTITY` can be repeated for different services. Quantity and duration must be positive integers, at most 1000000.
- Due dates cannot precede creation. A scheduled day must be today or later and no later than the due date. Dates must be real `YYYY-MM-DD` dates. The host's local date defines today.
- Inactive customers and services cannot be used in new orders. Existing orders remain valid.
- Each item snapshots the service name, price and duration. Later catalog edits do not rewrite the agreement for an existing order.
- Status flow: `pending → in_progress → ready → delivered`. Work starts only on its scheduled day. A missed pending order can be rescheduled within its due date; extending due dates is not implemented.
- Only an unpaid pending order can be cancelled. Cancellation releases its allocation. Refunds and cancellation after work starts are outside this version.
- Deposits and later payments must be positive and cannot exceed the outstanding balance. Payment arguments are limited to 10000000 TRY per payment.
- Delivery requires `ready` status and zero balance. This is an explicit workshop policy.
- Overdue means past the due date and neither delivered nor cancelled, so ready but uncollected orders appear too. Balances lists noncancelled orders with unpaid amounts.

## Database design

| Table | Stored facts |
| --- | --- |
| `customers` | Name, contact text, active flag |
| `services` | Unique service name, current price and estimated duration, active flag |
| `workdays` | Date and configured capacity |
| `orders` | Customer, creation/due dates, optional work day, workflow status |
| `order_items` | Service reference, historical service name/price/duration, quantity |
| `payments` | Order, amount in kuruş, payment date |

Customers have many orders; orders have many items and payments. Services occur in many order items. Each order can reference one workday. Totals are calculated instead of maintaining duplicate balance columns. Item snapshots deliberately preserve historical facts.

`schema.sql` declares STRICT tables, primary/foreign keys, UNIQUE and CHECK constraints. Every connection enables foreign keys. Indexes support workday/status, due-date/status, customer, and payment lookups. Schema version 1 is recorded with `PRAGMA user_version`; automatic migrations are not implemented.

All user values are SQL parameters. Dynamic table/column identifiers come from internal fixed choices. `JOIN`, `SUM`, and `COALESCE` combine records and calculate totals. Mutations use `BEGIN IMMEDIATE`, then explicit SQL `COMMIT` or `ROLLBACK` on a connection with `isolation_level=None`. This locks out competing writers **before** checking capacity or remaining balance. Invalid order lines roll back the entire order. Connections wait up to five seconds for locks and report database errors clearly. SQL constraints enforce structural rules; workflow, capacity and payment limits are enforced by the application transaction, not arbitrary direct SQL edits.

## Repository contents

| Path | Purpose |
| --- | --- |
| `cli.py` | Argument parsing, dispatch, JSON output, error handling |
| `tailortrack/__init__.py` | Python package marker |
| `tailortrack/core.py` | Validation, connections, transactions, business operations and reports |
| `tailortrack/schema.sql` | Six tables, constraints and indexes |
| `tests/test_workflow.py` | Isolated database tests, CLI checks and concurrent-writer checks |
| `contributions/` | Individual member responsibility records, named by name, ID and GitHub username |
| `README.md` | Setup, examples, architecture, policies and task allocation |
| `.gitignore` | Excludes generated databases, bytecode and OS metadata |

Generated databases are local runtime data and must not be committed. Submit the presentation separately. There is no dependency file because the application uses only the Python standard library.

## Testing

```bash
python3 -m unittest discover -s tests -v
```

Tests use temporary databases and do not change your workshop records. They cover persistence, atomic rollback, capacity, price snapshots, payment/state rules, invalid dates and amounts, SQL injection text, foreign keys, CLI errors, and concurrent operations.

Expected failures you can try after the complete example (each should return a clear error, with no traceback):

```bash
python3 cli.py --db demo.db order show --id 999
python3 cli.py --db demo.db service add --name "Invalid" --price -1 --minutes 30
python3 cli.py --db demo.db order create --customer 1 --due 2026-02-30 --item 1:1
python3 cli.py --db demo.db customer delete --id 1
```

## Task allocation

| Member | Student ID | GitHub | Responsibility |
| --- | --- | --- | --- |
| Bilgesu Karakurum | 2309111044 | bilgesuk | Scope, database design, CLI foundation and integration |
| Arda Duman | 2309111032 | ardaduman001 | Customer and service management |
| Ayşe Sude Şirin | 2309011078 | sudesirinn | Orders and capacity planning |
| Arian Haidary | 2409015555 | diabolic6767 | Payments and delivery workflow |
| Abderraouf Achour | 2409115742 | raouf0510 | Reporting and end-to-end verification |

## Scope and course connection

TailorTrack is a local operator tool, not a customer-facing web service. It has no login, online payments, refunds, garment measurements, inventory, automatic scheduling, backup command or multi-workstation scheduling. Phone is required contact text, not a verified telephone number. Protect the database with normal operating-system access controls.

Week 9 connections: persistent SQLite records, parameter binding, CRUD, foreign keys, joins, transaction rollback, data modeling, constraints and indexes. SQLite suits a local workshop tool with modest write contention. A network service with many independent users would need a separate deployment and authorization design.
