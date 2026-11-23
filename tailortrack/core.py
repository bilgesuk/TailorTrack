"""Business rules and parameterized SQLite operations."""
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sqlite3
import re


class AppError(Exception):
    """An expected error that can be shown without a traceback."""


def positive(value):
    try:
        number = int(value)
    except (ValueError, TypeError):
        raise AppError('Expected a positive integer.') from None
    if str(number) != str(value) or not 1 <= number <= 1_000_000:
        raise AppError('Enter an integer between 1 and 1000000.')
    return number


def money(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", value):
        raise AppError("Use a positive TRY amount with at most two decimals, e.g. 125.50.")
    try:
        amount = Decimal(value)
        if not amount.is_finite() or not 0 < amount <= 10_000_000:
            raise AppError('Amount must be positive and at most 10000000 TRY.')
        cents = amount * 100
        if cents != cents.to_integral_value():
            raise AppError('Amount must have at most two decimal places.')
        return int(cents)
    except (InvalidOperation, ValueError):
        raise AppError('Enter a valid amount, for example 125.50.') from None


def day(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
        return value
    except (ValueError, TypeError):
        raise AppError('Date must be a real date in YYYY-MM-DD format.') from None


def clean(value, label):
    value = value.strip()
    if not value or len(value) > 120 or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise AppError(f'{label} must contain 1–120 characters without control characters.')
    return value


def connect(path, initialize=False):
    path = Path(path).expanduser().resolve()
    if not initialize and not path.is_file():
        raise AppError('Database not found. Run init first.')
    db = sqlite3.connect(path, isolation_level=None, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version not in (0, 1):
        db.close()
        raise AppError('Unsupported database schema version.')
    if initialize and version == 0:
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table'").fetchone():
            db.close()
            raise AppError('Refusing to initialize a nonempty, unrecognized database.')
        schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf-8')
        try:
            db.executescript('BEGIN IMMEDIATE;\n' + schema + '\nPRAGMA user_version=1;\nCOMMIT;')
        except BaseException:
            if db.in_transaction:
                db.execute('ROLLBACK')
            db.close()
            raise
    elif version != 1:
        db.close()
        raise AppError('Uninitialized database. Run init first.')
    return db


@contextmanager
def transaction(db):
    # Lock before checking capacity/payment balances so concurrent writers cannot
    # both pass the same check. Use explicit SQL transaction boundaries throughout.
    db.execute('BEGIN IMMEDIATE')
    try:
        yield
        db.execute('COMMIT')
    except BaseException:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise


def record(db, table, identifier):
    # Table names come only from internal code, never from raw user input.
    if table not in {'customers', 'services', 'orders'}:
        raise AppError('Unknown record type.')
    row = db.execute(f'SELECT * FROM {table} WHERE id=?', (positive(identifier),)).fetchone()
    if row is None:
        raise AppError(f'{table}: record {identifier} does not exist.')
    return row


def catalog(db, kind, action, **values):
    table = {'customer': 'customers', 'service': 'services'}[kind]
    if action == 'list':
        return [dict(r) for r in db.execute(f'SELECT * FROM {table} ORDER BY id')]
    with transaction(db):
        if action == 'add':
            name = clean(values['name'], 'Name')
            if kind == 'customer':
                cur = db.execute('INSERT INTO customers(name,phone) VALUES (?,?)',
                                 (name, clean(values['phone'], 'Phone')))
            else:
                cur = db.execute('INSERT INTO services(name,price_cents,minutes) VALUES (?,?,?)',
                                 (name, money(values['price']), positive(values['minutes'])))
            return {'id': cur.lastrowid}
        identifier = values['id']
        record(db, table, identifier)
        if action == 'delete':
            db.execute(f'DELETE FROM {table} WHERE id=?', (identifier,))
            return {'deleted': identifier}
        updates = {}
        for field in ('name', 'phone', 'active', 'price', 'minutes'):
            value = values.get(field)
            if value is None:
                continue
            if field in ('name', 'phone'):
                updates[field] = clean(value, field)
            elif field == 'price':
                updates['price_cents'] = money(value)
            elif field == 'minutes':
                updates[field] = positive(value)
            else:
                updates[field] = int(value)
        if not updates:
            raise AppError('Provide at least one field to update.')
        assignments = ','.join(f'{key}=?' for key in updates)
        db.execute(f'UPDATE {table} SET {assignments} WHERE id=?', (*updates.values(), identifier))
        return {'updated': identifier}


def order_totals(db, identifier):
    row = db.execute('''SELECT COALESCE(SUM(quantity*unit_price_cents),0) AS total_cents,
        COALESCE(SUM(quantity*unit_minutes),0) AS total_minutes
        FROM order_items WHERE order_id=?''', (identifier,)).fetchone()
    paid = db.execute('SELECT COALESCE(SUM(amount_cents),0) FROM payments WHERE order_id=?',
                      (identifier,)).fetchone()[0]
    return {**dict(row), 'paid_cents': paid, 'balance_cents': row['total_cents']-paid}


def workload(db, work_day, exclude=0):
    return db.execute('''SELECT COALESCE(SUM(i.quantity*i.unit_minutes),0)
        FROM orders o JOIN order_items i ON i.order_id=o.id
        WHERE o.work_day=? AND o.status!='cancelled' AND o.id!=?''',
        (work_day, exclude)).fetchone()[0]


def set_workday(db, work_day, capacity):
    work_day, capacity = day(work_day), positive(capacity)
    if capacity > 1440:
        raise AppError('Daily capacity cannot exceed 1440 minutes (one work station).')
    with transaction(db):
        if capacity < workload(db, work_day):
            raise AppError('Capacity cannot be lower than already allocated work.')
        db.execute('''INSERT INTO workdays VALUES (?,?) ON CONFLICT(day)
            DO UPDATE SET capacity_minutes=excluded.capacity_minutes''', (work_day, capacity))
    return {'day': work_day, 'capacity_minutes': capacity}


def create_order(db, customer_id, due_date, items):
    due_date = day(due_date)
    today = date.today().isoformat()
    if due_date < today:
        raise AppError('Due date cannot be in the past.')
    with transaction(db):
        if not record(db, 'customers', customer_id)['active']:
            raise AppError('Customer is inactive.')
        identifier = db.execute('INSERT INTO orders(customer_id,due_date,created_on) VALUES (?,?,?)',
                                (customer_id, due_date, today)).lastrowid
        seen = set()
        for item in items:
            parts = item.split(':')
            if len(parts) != 2:
                raise AppError('Each item must be SERVICE_ID:QUANTITY.')
            service_id, quantity = map(positive, parts)
            if service_id in seen:
                raise AppError('Combine repeated services into one quantity.')
            seen.add(service_id)
            service = record(db, 'services', service_id)
            if not service['active']:
                raise AppError('Service is inactive.')
            db.execute('''INSERT INTO order_items(order_id,service_id,service_name,quantity,
                unit_price_cents,unit_minutes) VALUES (?,?,?,?,?,?)''',
                (identifier, service_id, service['name'], quantity, service['price_cents'], service['minutes']))
        if not seen:
            raise AppError('An order needs at least one item.')
    return {'id': identifier, **order_totals(db, identifier)}


def schedule(db, identifier, work_day):
    work_day = day(work_day)
    with transaction(db):
        order = record(db, 'orders', identifier)
        if order['status'] != 'pending':
            raise AppError('Only pending orders can be scheduled or rescheduled.')
        if not date.today().isoformat() <= work_day <= order['due_date']:
            raise AppError('Work day must be between today and the due date.')
        capacity = db.execute('SELECT capacity_minutes FROM workdays WHERE day=?', (work_day,)).fetchone()
        if capacity is None:
            raise AppError('Configure this work day first.')
        needed = order_totals(db, identifier)['total_minutes']
        available = capacity[0] - workload(db, work_day, identifier)
        if needed > available:
            raise AppError(f'Not enough capacity: need {needed}, available {available} minutes.')
        db.execute('UPDATE orders SET work_day=? WHERE id=?', (work_day, identifier))
    return {'scheduled': identifier, 'day': work_day}


def change_status(db, identifier, target):
    transitions = {'pending': {'in_progress', 'cancelled'}, 'in_progress': {'ready'}, 'ready': {'delivered'}}
    with transaction(db):
        order = record(db, 'orders', identifier)
        if target not in transitions.get(order['status'], set()):
            raise AppError(f"Cannot change {order['status']} to {target}.")
        if target == 'in_progress' and order['work_day'] != date.today().isoformat():
            raise AppError('Work can start only on its scheduled day.')
        totals = order_totals(db, identifier)
        if target == 'delivered' and totals['balance_cents']:
            raise AppError('Full payment is required before delivery.')
        if target == 'cancelled' and totals['paid_cents']:
            raise AppError('Paid orders cannot be cancelled; refunds are outside this version.')
        db.execute('UPDATE orders SET status=? WHERE id=?', (target, identifier))
    return {'id': identifier, 'status': target}


def pay(db, identifier, amount):
    cents = money(amount)
    with transaction(db):
        order = record(db, 'orders', identifier)
        if order['status'] in ('cancelled', 'delivered'):
            raise AppError('This order does not accept payments.')
        if cents > order_totals(db, identifier)['balance_cents']:
            raise AppError('Payment exceeds the outstanding balance.')
        payment_id = db.execute('INSERT INTO payments(order_id,amount_cents,paid_on) VALUES (?,?,?)',
                                (identifier, cents, date.today().isoformat())).lastrowid
    return {'payment_id': payment_id, **order_totals(db, identifier)}


def list_orders(db):
    return [{**dict(row), **order_totals(db, row['id'])} for row in db.execute('''
        SELECT o.*, c.name AS customer FROM orders o JOIN customers c ON c.id=o.customer_id ORDER BY o.id''')]


def report(db, kind):
    if kind == 'workload':
        return [{**dict(r), 'allocated_minutes': workload(db, r['day']),
                 'available_minutes': r['capacity_minutes']-workload(db, r['day'])}
                for r in db.execute('SELECT * FROM workdays ORDER BY day')]
    rows = list_orders(db)
    if kind == 'overdue':
        return [r for r in rows if r['due_date'] < date.today().isoformat()
                and r['status'] not in ('delivered', 'cancelled')]
    return [r for r in rows if r['status'] != 'cancelled' and r['balance_cents'] > 0]
