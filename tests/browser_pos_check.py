"""Uji POS end-to-end pada server dan SQLite sementara, tanpa data produksi."""
import copy
import json
import re
import socket
import sys
import tempfile
import threading
import time
from uuid import uuid4
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cafe_pos import register_pos


def main():
    root = Path(__file__).resolve().parents[1]
    checks = []
    with tempfile.TemporaryDirectory(prefix='cafe_pos_browser_') as temporary:
        source = {"tables": [{"id": "cam-test/T1", "name": "T1", "floor": "Lantai uji", "status": "ready"},
                             {"id": "cam-test/T2", "name": "T2", "floor": "Lantai uji", "status": "dirty"}], "cameras": []}
        app = FastAPI()
        store = register_pos(app, SimpleNamespace(display_status=lambda: copy.deepcopy(source)),
                             {"PREFERENCES_FILE": Path(temporary) / 'preferences.json'})
        @app.get('/pos')
        def index():
            return FileResponse(root / 'web' / 'pos.html')
        app.mount('/static', StaticFiles(directory=root / 'web'))
        listener = socket.create_server(('127.0.0.1', 0))
        url = f'http://127.0.0.1:{listener.getsockname()[1]}'
        server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
        thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
        thread.start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(channel='chrome', headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.on('dialog', lambda dialog: dialog.accept())
                page.goto(url + '/pos', wait_until='networkidle')
                expect(page.locator('#catalog-empty')).to_be_visible()
                expect(page.locator('#save-order')).to_be_disabled()
                page.get_by_role('link', name='Tambah menu pertama', exact=True).click()
                page.locator('#product-name').fill('Uji Latte')
                page.locator('#product-category').fill('Kopi')
                page.locator('#product-price').fill('18000')
                page.locator('#save-product').click()
                expect(page.locator('.manage-item')).to_have_count(1)
                page.get_by_role('link', name='Kasir', exact=True).click()
                category = page.locator('#category-filters button').last
                expect(category).to_be_visible()
                category.focus(); category.press('Enter')
                expect(page.get_by_role('button', name='Kopi', exact=True)).to_be_focused()
                add = page.get_by_role('button', name=re.compile('Tambahkan Uji Latte'))
                add.click(); add.click()
                expect(page.locator('#cart-total')).to_contain_text('36.000')
                expect(page.locator('#table-select option')).to_have_count(3)
                expect(page.locator('#table-select option:disabled')).to_have_count(1)
                expect(page.locator('#table-select option:disabled')).to_contain_text('Perlu dibersihkan')
                page.locator('#table-select').select_option('cam-test/T1')
                page.locator('#customer-name').fill('Pelanggan uji')
                # Commit then lose the response: retry must retrieve the original order.
                def lose_response(route):
                    route.fetch()
                    route.abort()
                page.route('**/api/pos/orders', lose_response)
                page.locator('#save-order').click()
                expect(page.locator('#save-order')).to_have_text('Coba simpan kembali')
                assert store.orders()['total'] == 1
                page.unroute('**/api/pos/orders', lose_response)
                page.reload(wait_until='networkidle')
                expect(page.locator('#save-order')).to_have_text('Coba simpan kembali')
                page.locator('#save-order').click()
                expect(page.locator('#order-dialog')).to_be_visible()
                assert store.orders()['total'] == 1
                checks.append('Draft pulih dan POST yang hilang balasannya tidak menggandakan pesanan.')
                page.locator('#payment-received').fill('50000')
                expect(page.locator('#payment-change')).to_contain_text('14.000')
                page.locator('#pay-order').click()
                expect(page.locator('#receipt-payment')).to_contain_text('Lunas')
                page.emulate_media(media='print')
                assert page.locator('main').evaluate('(el) => getComputedStyle(el).display') == 'none'
                assert page.locator('#order-dialog').evaluate('(el) => getComputedStyle(el).display') != 'none'
                page.emulate_media(media='screen')
                page.locator('#complete-order').click()
                expect(page.locator('#complete-order')).to_be_hidden()
                page.locator('#close-order').click()
                checks.append('Tunai, kembalian, penyelesaian, dan layout cetak struk lulus.')
                page.get_by_role('link', name='Pesanan', exact=True).click()
                expect(page.locator('.order-row')).to_have_count(1)
                expect(page.locator('#today-sales')).to_contain_text('36.000')
                expect(page.locator('.order-row')).to_contain_text('Selesai')
                row = page.locator('.order-row'); row.focus()
                original_focus = page.evaluate('document.activeElement.dataset.focusKey')
                page.evaluate('() => loadOrders()')
                assert page.evaluate('document.activeElement.dataset.focusKey') == original_focus
                response = page.request.post(url + '/api/pos/orders', data={
                    'request_id': uuid4().hex, 'service': 'takeaway', 'expected_total':36000,
                    'items':[{'product_id':store.products()[0]['id'], 'quantity':2}]})
                assert response.ok
                page.evaluate('() => loadOrders()')
                assert page.evaluate('document.activeElement.dataset.focusKey') == original_focus
                page.get_by_role('link', name='Kelola menu', exact=True).click()
                edit = page.get_by_role('button', name='Edit Uji Latte', exact=True)
                edit.focus(); page.evaluate('() => loadProducts()')
                assert page.evaluate('document.activeElement.dataset.focusKey').startswith('edit:')
                changed = page.request.put(url + f"/api/pos/products/{store.products()[0]['id']}",
                                          data={'name':'Uji Latte','category':'Kopi','price':19000,'available':True})
                assert changed.ok
                page.evaluate('() => loadProducts()')
                assert page.evaluate('document.activeElement.dataset.focusKey').startswith('edit:')
                checks.append('Fokus keyboard tetap pada kategori, Edit, dan pesanan ketika daftar diperbarui atau berubah.')
                page.get_by_role('button', name='Edit Uji Latte', exact=True).click()
                page.locator('#product-price').fill('20000'); page.locator('#save-product').click()
                expect(page.locator('.manage-item')).to_contain_text('20.000')
                old = store.orders()['orders'][0]
                assert old['items'][0]['price'] == 18000
                page.get_by_role('link', name='Kasir', exact=True).click()
                page.get_by_role('button', name=re.compile('Tambahkan Uji Latte')).click()
                page.locator('#table-select').select_option('cam-test/T1')
                before_unavailable = store.orders()['total']
                source['tables'][0]['status'] = 'occupied'
                page.locator('#save-order').click()
                expect(page.locator('#checkout-error')).to_contain_text(re.compile('tidak lagi siap|sudah tidak tersedia'))
                expect(page.locator('#order-dialog')).to_be_hidden()
                assert store.orders()['total'] == before_unavailable
                checks.append('CCTV diperiksa ulang saat simpan; harga historis tidak berubah setelah edit menu.')
                page.locator('[name="service"][value="takeaway"]').check()
                expect(page.locator('#table-field')).to_be_hidden()
                page.locator('#save-order').click()
                expect(page.locator('#order-dialog')).to_be_visible()
                page.locator('#cancel-order').click(); page.locator('#cancel-reason').fill('Uji pembatalan')
                page.locator('#confirm-cancel').click()
                expect(page.locator('#receipt-payment')).to_contain_text('Dibatalkan')
                page.locator('#close-order').click()
                checks.append('Bungkus tanpa meja dan pembatalan beralasan lulus.')
                for width in (375, 768, 1024, 1440, 1918):
                    page.set_viewport_size({'width': width, 'height': 900})
                    for section in ('kasir', 'menu', 'pesanan'):
                        page.goto(url + '/pos#' + section, wait_until='networkidle')
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (width, section)
                page.locator('.order-row').first.focus()
                page.evaluate("() => { document.querySelector('#order-filter').value='completed'; return loadOrders(); }")
                assert page.evaluate('document.activeElement.id') == 'order-filter'
                page.get_by_role('link', name='Kelola menu', exact=True).click()
                page.get_by_role('button', name='Edit Uji Latte', exact=True).focus()
                removed = page.request.delete(url + f"/api/pos/products/{store.products()[0]['id']}")
                assert removed.ok
                page.evaluate('() => loadProducts()')
                assert page.evaluate('document.activeElement.id') == 'manage-search'
                added = page.request.post(url + '/api/pos/products', data={'name':'Uji hapus fokus','price':100})
                assert added.ok
                page.evaluate('() => loadProducts()')
                remove = page.get_by_role('button', name='Hapus Uji hapus fokus', exact=True)
                remove.focus(); remove.press('Enter')
                expect(page.locator('.manage-item')).to_have_count(0)
                expect(page.locator('#manage-search')).to_be_focused()
                checks.append('Kontrol yang hilang memindahkan fokus ke pencarian/filter, termasuk Hapus melalui keyboard.')
                assert not errors, errors
                checks.append('Lima lebar375–1918px, tiga bagian, tanpa overflow atau JavaScript error.')
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            listener.close()
    print(json.dumps({'checks': checks, 'production_data_modified': False}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
