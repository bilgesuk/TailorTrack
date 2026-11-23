"""Rule-focused tests with isolated on-disk SQLite databases."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from tailortrack import core

ROOT = Path(__file__).resolve().parents[1]


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'test.db'
        self.db = core.connect(self.path, initialize=True)
        self.today = date.today().isoformat()
        core.catalog(self.db, 'customer', 'add', name='Ada', phone='+90 555 000 0000')
        core.catalog(self.db, 'service', 'add', name='Hem', price='100.50', minutes='30')

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def order(self, items=None):
        return core.create_order(self.db, 1, self.today, items or ['1:2'])['id']

    def test_full_workflow_and_persistence(self):
        identifier = self.order()
        core.set_workday(self.db, self.today, 60)
        core.schedule(self.db, identifier, self.today)
        core.change_status(self.db, identifier, 'in_progress')
        core.change_status(self.db, identifier, 'ready')
        with self.assertRaises(core.AppError):
            core.change_status(self.db, identifier, 'delivered')
        core.pay(self.db, identifier, '50')
        core.pay(self.db, identifier, '151')
        core.change_status(self.db, identifier, 'delivered')
        self.db.close()
        self.db = core.connect(self.path)
        self.assertEqual(core.record(self.db, 'orders', identifier)['status'], 'delivered')
        self.assertEqual(core.order_totals(self.db, identifier)['balance_cents'], 0)

    def test_failed_order_rolls_back_all_rows(self):
        with self.assertRaises(core.AppError):
            self.order(['1:1', '999:1'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM orders').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM order_items').fetchone()[0], 0)

    def test_capacity_failure_preserves_existing_schedule(self):
        first, second = self.order(), self.order()
        core.set_workday(self.db, self.today, 60)
        core.schedule(self.db, first, self.today)
        with self.assertRaises(core.AppError):
            core.schedule(self.db, second, self.today)
        with self.assertRaises(core.AppError):
            core.set_workday(self.db, self.today, 59)
        self.assertIsNone(core.record(self.db, 'orders', second)['work_day'])
        core.change_status(self.db, first, 'cancelled')
        core.schedule(self.db, second, self.today)
        self.assertEqual(core.workload(self.db, self.today), 60)

    def test_price_and_duration_are_snapshots(self):
        identifier = self.order()
        core.catalog(self.db, 'service', 'update', id=1, price='999', minutes='99')
        self.assertEqual(core.order_totals(self.db, identifier)['total_cents'], 20100)
        self.assertEqual(core.order_totals(self.db, identifier)['total_minutes'], 60)

    def test_payment_and_state_guards(self):
        identifier = self.order()
        with self.assertRaises(core.AppError):
            core.pay(self.db, identifier, '201.01')
        with self.assertRaises(core.AppError):
            core.change_status(self.db, identifier, 'ready')
        core.pay(self.db, identifier, '10')
        with self.assertRaises(core.AppError):
            core.change_status(self.db, identifier, 'cancelled')
        self.assertEqual(core.order_totals(self.db, identifier)['paid_cents'], 1000)

    def test_history_and_foreign_keys(self):
        self.order()
        with self.assertRaises(sqlite3.IntegrityError):
            core.catalog(self.db, 'customer', 'delete', id=1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("INSERT INTO payments(order_id,amount_cents,paid_on) VALUES (999,1,?)", (self.today,))
        core.catalog(self.db, 'customer', 'update', id=1, active='0')
        with self.assertRaises(core.AppError):
            self.order()

    def test_bad_inputs(self):
        for amount in ('NaN', 'Infinity', '-1', '0', '1.001', 'abc'):
            with self.subTest(amount=amount), self.assertRaises(core.AppError):
                core.money(amount)
        for value in ('2026-02-30', '01/12/2026', '20261201'):
            with self.subTest(date=value), self.assertRaises(core.AppError):
                core.day(value)
        with self.assertRaises(core.AppError):
            core.create_order(self.db, 1, (date.today()-timedelta(days=1)).isoformat(), ['1:1'])

    def test_sql_text_is_only_data(self):
        text = "Robert'); DROP TABLE customers;--"
        result = core.catalog(self.db, 'customer', 'add', name=text, phone='123')
        self.assertEqual(core.record(self.db, 'customers', result['id'])['name'], text)
        self.assertEqual(len(core.catalog(self.db, 'customer', 'list')), 2)

    def race(self, operations):
        barrier = Barrier(len(operations))
        def run(operation):
            db = core.connect(self.path)
            try:
                barrier.wait(timeout=10)
                operation(db)
                return 'ok'
            except core.AppError:
                return 'rejected'
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=len(operations)) as pool:
            return list(pool.map(run, operations))

    def test_concurrent_capacity(self):
        first, second = self.order(), self.order()
        core.set_workday(self.db, self.today, 60)
        results = self.race([
            lambda db: core.schedule(db, first, self.today),
            lambda db: core.schedule(db, second, self.today)])
        self.assertCountEqual(results, ['ok', 'rejected'])
        self.assertEqual(core.workload(self.db, self.today), 60)

    def test_concurrent_payments(self):
        identifier = self.order()
        results = self.race([lambda db: core.pay(db, identifier, '150'),
                             lambda db: core.pay(db, identifier, '150')])
        self.assertCountEqual(results, ['ok', 'rejected'])
        self.assertEqual(core.order_totals(self.db, identifier)['balance_cents'], 5100)

    def test_reports_include_overdue_ready_orders(self):
        identifier = self.order()
        yesterday = (date.today()-timedelta(days=1)).isoformat()
        # Fixture simulates a record created yesterday without waiting a day.
        self.db.execute("UPDATE orders SET created_on=?,due_date=?,status='ready' WHERE id=?",
                        (yesterday, yesterday, identifier))
        self.assertEqual(core.report(self.db, 'overdue')[0]['id'], identifier)
        self.assertEqual(core.report(self.db, 'balances')[0]['balance_cents'], 20100)
        core.pay(self.db, identifier, '201')
        core.change_status(self.db, identifier, 'delivered')
        self.assertEqual(core.report(self.db, 'overdue'), [])
        self.assertEqual(core.report(self.db, 'balances'), [])

    def test_decimal_precision_is_not_silently_rounded(self):
        for value in ('1.00000000000000000000000000001', '1e2', '0.001'):
            with self.subTest(value=value), self.assertRaises(core.AppError):
                core.money(value)

    def test_cli_errors_and_success(self):
        for args, code in [(['order','show','--id','999'], 1),
                           (['payment','--order','1','--amount','NaN'], 1),
                           (['customer','list'], 0),
                           (['customer','add'], 2)]:
            run = subprocess.run([sys.executable, str(ROOT/'cli.py'), '--db', str(self.path), *args],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, code, run.stderr)
            self.assertNotIn('Traceback', run.stderr)
        run = subprocess.run([sys.executable, str(ROOT/'cli.py'), '--db', str(self.path.parent/'missing.db'),
                              'customer','list'], capture_output=True, text=True)
        self.assertEqual(run.returncode, 1)
        self.assertFalse((self.path.parent/'missing.db').exists())


if __name__ == '__main__':
    unittest.main()
