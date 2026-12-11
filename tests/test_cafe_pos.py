"""Transaksi POS memakai database sementara; tidak menambah data produksi."""
import copy
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cafe_pos import PosStore, register_pos


class PosTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'pos.sqlite3'
        self.display = {"tables": [{"id": "cam1/A", "name": "A", "floor": "Lantai 1", "status": "ready", "ready_at": 100},
                                   {"id": "cam2/B", "name": "B", "floor": "Lantai 2", "status": "away"}], "cameras": []}
        self.provider = lambda: copy.deepcopy(self.display)
        app = FastAPI()
        self.store = register_pos(app, SimpleNamespace(display_status=self.provider), {"POS_DB_FILE": self.path, "PREFERENCES_FILE": self.path.parent / 'prefs.json'})
        self.client = TestClient(app)
        self.product = self.client.post('/api/pos/products', json={"name": "Uji menu", "category": "Uji", "price": 18000}).json()

    def tearDown(self):
        self.client.close()
        self.directory.cleanup()

    def payload(self, service='dine_in', **changes):
        value = {"request_id": uuid4().hex, "service": service, "table_id": "cam1/A" if service == 'dine_in' else None,
                 "expected_total": 36000, "items": [{"product_id": self.product['id'], "quantity": 2}]}
        value.update(changes)
        return value

    def order(self, service='dine_in'):
        response = self.client.post('/api/pos/orders', json=self.payload(service))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_initial_database_has_no_seeded_products_or_orders(self):
        other = PosStore(self.path.parent / 'empty.sqlite3', self.provider)
        self.assertEqual(other.products(), [])
        self.assertEqual(other.orders()['total'], 0)

    def test_only_ready_unreserved_tables_and_reservation_hands_over_to_cctv(self):
        self.assertEqual([t['id'] for t in self.client.get('/api/pos/tables').json()['tables']], ['cam1/A'])
        order = self.order()
        self.assertEqual(self.client.get('/api/pos/tables').json()['tables'], [])
        enriched = self.store.display(self.provider())
        self.assertEqual(enriched['tables'][0]['status'], 'unknown')
        self.assertIsNone(enriched['tables'][0]['ready_at'])
        self.display['tables'][0]['status'] = 'occupied'
        self.assertEqual(self.client.get('/api/pos/tables').json()['tables'], [])
        self.display['tables'][0]['status'] = 'away'
        self.assertEqual(self.client.get('/api/pos/tables').json()['tables'], [])
        self.display['tables'][0]['status'] = 'ready'
        self.assertEqual(len(self.client.get('/api/pos/tables').json()['tables']), 1)
        self.assertEqual(self.store.order(order['id'])['total'], 36000)

    def test_stale_dropdown_is_rechecked_when_order_is_saved(self):
        self.client.get('/api/pos/tables')
        for status in ['occupied', 'away', 'dirty', 'unknown']:
            self.display['tables'][0]['status'] = status
            self.assertEqual(self.client.post('/api/pos/orders', json=self.payload()).status_code, 409)
        self.assertEqual(self.store.orders()['total'], 0)

    def test_monitor_and_visitor_share_readiness_and_pos_hold(self):
        monitor = {'cameras': [{'id': 'cam1', 'tables': [
            {'name': 'A', 'status': 'free', 'readiness': {'status': 'ready', 'label': 'Siap digunakan', 'ready_at': 100}},
            {'name': 'C', 'status': 'free', 'readiness': {'status': 'unknown', 'label': 'Belum dapat dipastikan', 'ready_at': None,
                                                      'reason': 'Area permukaan meja belum diatur.'}}]}]}
        self.order()
        result = self.store.monitor_status(monitor)['cameras'][0]['tables']
        offered = self.store.display(self.provider())['tables'][0]
        self.assertEqual(result[0]['readiness']['status'], offered['status'])
        self.assertEqual(result[0]['readiness']['reason'], offered['reason'])
        self.assertEqual(result[1]['readiness']['status'], 'unknown')
        self.assertEqual(result[1]['status'], 'free')  # Occupancy alone does not offer a table.

    def test_atomic_reservation_allows_one_of_two_cashiers(self):
        from cafe_pos import OrderChoice, PosError
        choices = [OrderChoice(**self.payload()) for _ in range(2)]
        def create(choice):
            try:
                return self.store.create_order(choice)['id']
            except PosError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(create, choices))
        self.assertEqual(sum(result is not None for result in outcomes), 1)
        self.assertEqual(self.store.orders()['total'], 1)

    def test_retry_returns_same_order_even_after_customer_sits(self):
        payload = self.payload()
        first = self.client.post('/api/pos/orders', json=payload).json()
        self.display['tables'][0]['status'] = 'occupied'
        second = self.client.post('/api/pos/orders', json=payload).json()
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(self.store.orders()['total'], 1)
        payload['customer'] = 'Berbeda'
        self.assertEqual(self.client.post('/api/pos/orders', json=payload).status_code, 409)

    def test_prices_are_server_owned_and_history_survives_product_edit_delete_restart(self):
        order = self.order('takeaway')
        self.client.put(f"/api/pos/products/{self.product['id']}", json={"name": "Nama baru", "price": 21000})
        self.assertEqual(self.client.post('/api/pos/orders', json=self.payload('takeaway')).status_code, 409)
        self.client.delete(f"/api/pos/products/{self.product['id']}")
        reopened = PosStore(self.path, self.provider)
        self.assertEqual(reopened.products(), [])
        saved = reopened.order(order['id'])
        self.assertEqual((saved['items'][0]['name'], saved['items'][0]['price'], saved['total']), ('Uji menu', 18000, 36000))

    def test_unavailable_menu_and_invalid_money_are_rejected(self):
        self.assertEqual(self.client.post('/api/pos/products', json={"name": 'A', "price": 0.5}).status_code, 422)
        self.assertEqual(self.client.post('/api/pos/products', json={"name": ' ', "price": 1}).status_code, 422)
        self.client.put(f"/api/pos/products/{self.product['id']}", json={"name": 'A', "price": 18000, "available": False})
        self.assertEqual(self.client.post('/api/pos/orders', json=self.payload('takeaway')).status_code, 409)
        payload = self.payload('takeaway'); payload['items'][0]['quantity'] = True
        self.assertEqual(self.client.post('/api/pos/orders', json=payload).status_code, 422)

    def test_cash_payment_change_idempotence_and_completion(self):
        order = self.order()
        url = f"/api/pos/orders/{order['id']}"
        self.assertEqual(self.client.post(url + '/complete').status_code, 409)
        self.assertEqual(self.client.post(url + '/pay', json={"method": "cash", "received": 30000}).status_code, 422)
        payment = {"method": "cash", "received": 50000}
        paid = self.client.post(url + '/pay', json=payment).json()
        self.assertTrue(paid['paid']); self.assertEqual(paid['change_amount'], 14000)
        self.assertEqual(self.client.post(url + '/pay', json=payment).json()['paid_at'], paid['paid_at'])
        self.assertEqual(self.client.post(url + '/pay', json={"method": "cash", "received": 60000}).status_code, 409)
        self.assertEqual(self.client.post(url + '/cancel', json={"reason": "Salah"}).status_code, 409)
        self.assertEqual(self.client.post(url + '/complete').json()['state'], 'completed')
        self.assertEqual(len(self.client.get('/api/pos/tables').json()['tables']), 1)
        self.assertEqual(self.store.orders()['summary'], {"sales": 36000, "paid_orders": 1, "unpaid_orders": 0})

    def test_noncash_requires_exact_total_and_cancel_unpaid_releases_table(self):
        order = self.order()
        url = f"/api/pos/orders/{order['id']}"
        self.assertEqual(self.client.post(url + '/pay', json={"method": "noncash", "received": 50000}).status_code, 422)
        cancelled = self.client.post(url + '/cancel', json={"reason": "Pelanggan batal"}).json()
        self.assertEqual(cancelled['state'], 'cancelled')
        self.assertEqual(len(self.client.get('/api/pos/tables').json()['tables']), 1)
        self.assertEqual(self.client.post(url + '/pay', json={"method": "noncash", "received": 36000}).status_code, 409)
        second = self.order('takeaway')
        self.assertTrue(self.client.post(f"/api/pos/orders/{second['id']}/pay", json={"method": "noncash", "received": 36000}).json()['paid'])

    def test_service_validation_and_pagination(self):
        self.assertEqual(self.client.post('/api/pos/orders', json=self.payload(table_id=None)).status_code, 422)
        self.assertEqual(self.client.post('/api/pos/orders', json=self.payload('takeaway', table_id='cam1/A')).status_code, 422)
        for _ in range(21):
            self.order('takeaway')
        page1 = self.client.get('/api/pos/orders').json()
        page2 = self.client.get('/api/pos/orders?page=2').json()
        self.assertEqual((len(page1['orders']), len(page2['orders']), page1['pages']), (20, 1, 2))
        self.assertGreater(page1['orders'][-1]['ticket'], page2['orders'][0]['ticket'])


if __name__ == '__main__':
    unittest.main()
