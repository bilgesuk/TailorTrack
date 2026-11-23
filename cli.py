#!/usr/bin/env python3
"""Argument-based interface; all displayed monetary totals are integer kuruş."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys
from tailortrack import core


def parser():
    p = argparse.ArgumentParser(description='TailorTrack — local tailoring workshop management')
    p.add_argument('--db', default=str(Path(__file__).with_name('tailortrack.db')), help='SQLite database path')
    commands = p.add_subparsers(dest='command', required=True)
    commands.add_parser('init', help='Initialize the database without deleting existing data')
    for kind in ('customer', 'service'):
        group = commands.add_parser(kind).add_subparsers(dest='action', required=True)
        for action in ('add', 'list', 'update', 'delete'):
            cmd = group.add_parser(action)
            if action in ('update', 'delete'):
                cmd.add_argument('--id', required=True, type=int)
            if action in ('add', 'update'):
                cmd.add_argument('--name', required=action == 'add')
                if kind == 'customer':
                    cmd.add_argument('--phone', required=action == 'add')
                else:
                    cmd.add_argument('--price', required=action == 'add', help='TRY, e.g. 125.50')
                    cmd.add_argument('--minutes', required=action == 'add')
                if action == 'update':
                    cmd.add_argument('--active', choices=('0', '1'))
    work = commands.add_parser('workday')
    work.add_argument('--day', required=True)
    work.add_argument('--capacity', required=True, help='Minutes available at one work station')
    order = commands.add_parser('order').add_subparsers(dest='action', required=True)
    create = order.add_parser('create')
    create.add_argument('--customer', type=int, required=True)
    create.add_argument('--due', required=True)
    create.add_argument('--item', action='append', required=True, help='SERVICE_ID:QUANTITY; repeat for multiple services')
    order.add_parser('list')
    show = order.add_parser('show')
    show.add_argument('--id', type=int, required=True)
    schedule = order.add_parser('schedule')
    schedule.add_argument('--id', type=int, required=True)
    schedule.add_argument('--day', required=True)
    status = order.add_parser('status')
    status.add_argument('--id', type=int, required=True)
    status.add_argument('--to', choices=('in_progress', 'ready', 'delivered', 'cancelled'), required=True)
    payment = commands.add_parser('payment')
    payment.add_argument('--order', type=int, required=True)
    payment.add_argument('--amount', required=True)
    reports = commands.add_parser('report')
    reports.add_argument('kind', choices=('overdue', 'balances', 'workload'))
    return p


def dispatch(db, args):
    if args.command == 'init':
        return {'message': 'Database is ready.'}
    if args.command in ('customer', 'service'):
        values = vars(args).copy()
        for key in ('command', 'action', 'db'):
            values.pop(key)
        return core.catalog(db, args.command, args.action, **values)
    if args.command == 'workday':
        return core.set_workday(db, args.day, args.capacity)
    if args.command == 'payment':
        return core.pay(db, args.order, args.amount)
    if args.command == 'report':
        return core.report(db, args.kind)
    if args.action == 'create':
        return core.create_order(db, args.customer, args.due, args.item)
    if args.action == 'list':
        return core.list_orders(db)
    if args.action == 'schedule':
        return core.schedule(db, args.id, args.day)
    if args.action == 'status':
        return core.change_status(db, args.id, args.to)
    row = dict(core.record(db, 'orders', args.id))
    row.update(core.order_totals(db, args.id))
    row['items'] = [dict(r) for r in db.execute('SELECT * FROM order_items WHERE order_id=? ORDER BY id', (args.id,))]
    row['payments'] = [dict(r) for r in db.execute('SELECT * FROM payments WHERE order_id=? ORDER BY id', (args.id,))]
    return row


def main(argv=None):
    db = None
    try:
        args = parser().parse_args(argv)
        db = core.connect(args.db, initialize=args.command == 'init')
        print(json.dumps(dispatch(db, args), ensure_ascii=False, indent=2))
        return 0
    except core.AppError as error:
        print(f'Error: {error}', file=sys.stderr)
        return 1
    except sqlite3.IntegrityError:
        print('Error: Duplicate or invalid data, or this record has history. Deactivate records with history instead of deleting them.', file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError) as error:
        print(f'Error: Cannot access the database: {error}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('Cancelled.', file=sys.stderr)
        return 130
    finally:
        if db is not None:
            db.close()


if __name__ == '__main__':
    sys.exit(main())
