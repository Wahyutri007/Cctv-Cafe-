"""Uji navigasi CCTV/POS satu halaman dengan database sementara dan tanpa webcam."""
import copy
import json
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import multi_camera
from dashboard_runtime import MonitorManager
from dashboard_server import CONFIG, create_app


def main():
    with tempfile.TemporaryDirectory(prefix='cafe_shell_browser_') as temporary:
        directory = Path(temporary)
        settings = dict(CONFIG, AUTO_START=False, PREFERENCES_FILE=directory / 'dashboard.json')
        manager = MonitorManager(multi_camera.camera_configs(dict(multi_camera.CONFIG,
                                 DATA_DIR=directory / 'data', OUTPUT_DIR=directory / 'output')), settings)
        zone = {'source_size':[1280,720], 'tables':[{'name':'A','points':[[.1,.1],[.5,.1],[.5,.5],[.1,.5]]}]}
        for _, worker in manager.camera_items():
            worker.zones_path.parent.mkdir(parents=True, exist_ok=True)
            worker.zones_path.write_text(json.dumps(zone), encoding='utf-8')
        app = create_app(manager, settings)
        # These statuses exist only on the isolated test server.
        tables = {'tables': [
            {'id':'cam0/A','name':'A','floor':'Area uji','status':'ready','reason':'Pemeriksaan uji bersih.'},
            {'id':'cam0/B','name':'B','floor':'Area uji','status':'occupied','reason':'Orang terdeteksi.'},
            {'id':'cam0/C','name':'C','floor':'Area uji','status':'unknown','reason':'Area permukaan meja belum diatur.'}]}
        app.state.pos.table_provider = lambda: copy.deepcopy(tables)
        listener = socket.create_server(('127.0.0.1', 0))
        base = f'http://127.0.0.1:{listener.getsockname()[1]}'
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
                page = browser.new_page(viewport={'width':1440,'height':900})
                errors = []
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base + '/#pantauan', wait_until='domcontentloaded')
                page.wait_for_function("document.querySelector('#total-tables').textContent !== '—'")
                page.evaluate("window.shellToken='same-document'")
                nav = page.locator('#workspace-navigation')
                nav.get_by_role('link', name='Cek meja kosong', exact=True).click()
                page.wait_for_selector('#availability-host[data-loaded="true"]')
                expect(page.locator('.display-camera')).to_have_count(2)
                assert page.locator('#display-cameras').evaluate('(node)=>getComputedStyle(node).display') == 'grid'
                page.get_by_role('button', name='POS', exact=True).click()
                nav.get_by_role('link', name='Kasir', exact=True).click()
                page.wait_for_selector('#pos-host[data-loaded="true"]')
                expect(page.locator('#table-select')).to_be_enabled()
                expect(page.locator('#table-select option')).to_have_count(4)
                expect(page.locator('#table-select option:disabled')).to_have_count(2)
                page.locator('#table-diagnostics summary').click()
                expect(page.locator('#table-diagnostic-list')).to_contain_text('Area permukaan meja belum diatur.')
                page.evaluate("window.addEventListener('cafe:edit-zones', e=>window.zoneCamera=e.detail.cameraId)")
                page.get_by_role('button', name='Atur zona meja C di Area uji', exact=True).click()
                assert page.evaluate('window.zoneCamera') == 'cam0'
                nav.get_by_role('link', name='Kelola menu', exact=True).click()
                page.locator('#product-name').fill('Uji POS gabungan')
                page.locator('#product-price').fill('12000')
                page.locator('#save-product').click()
                expect(page.locator('.manage-item')).to_have_count(1)
                nav.get_by_role('link', name='Kasir', exact=True).click()
                add = page.get_by_role('button', name='Tambahkan Uji POS gabungan, Rp 12.000')
                # Locale spacing may be nonbreaking.
                add = page.locator('.menu-item')
                add.click(); add.click()
                page.locator('#table-select').select_option('cam0/A')
                expect(page.locator('#cart-total')).to_contain_text('24.000')
                page.get_by_role('button', name='CCTV', exact=True).click()
                nav.get_by_role('link', name='Pantauan', exact=True).click()
                expect(page.locator('#pos-host')).to_be_hidden()
                page.get_by_role('button', name='POS', exact=True).click()
                nav.get_by_role('link', name='Kasir', exact=True).click()
                expect(page.locator('#cart-total')).to_contain_text('24.000')
                expect(page.locator('#table-select')).to_have_value('cam0/A')
                assert page.evaluate('window.shellToken') == 'same-document'
                assert page.locator('.sidebar').count() == 1
                duplicates = page.evaluate("() => {const ids=[...document.querySelectorAll('[id]')].map(n=>n.id);return ids.filter((id,i)=>ids.indexOf(id)!==i)}")
                assert not duplicates, duplicates
                page.locator('#save-order').click()
                expect(page.locator('#order-dialog')).to_be_visible()
                page.emulate_media(media='print')
                assert page.locator('#main').evaluate('(node)=>getComputedStyle(node).display') == 'none'
                assert page.locator('#order-dialog').evaluate('(node)=>getComputedStyle(node).display') != 'none'
                page.emulate_media(media='screen')
                page.locator('#close-order').click()
                for width in (375, 768, 1024, 1918):
                    page.set_viewport_size({'width':width,'height':900})
                    for route in ('pantauan','kasir','ketersediaan','menu'):
                        page.goto(base + '/#' + route, wait_until='domcontentloaded')
                        if route in ('kasir','menu'):
                            page.wait_for_selector('#pos-host[data-loaded="true"]')
                        elif route == 'ketersediaan':
                            page.wait_for_selector('#availability-host[data-loaded="true"]')
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (width, route)
                    if width == 375:
                        page.locator('#toggle-navigation').click()
                        expect(nav).to_be_visible()
                        page.get_by_role('button', name='CCTV', exact=True).click()
                        nav.get_by_role('link', name='Cek meja kosong', exact=True).click()
                        expect(nav).to_be_hidden()
                        page.wait_for_selector('#availability-host[data-loaded="true"]')
                page.goto(base + '/pos', wait_until='domcontentloaded')
                assert page.url == base + '/#kasir', page.url
                page.goto(base + '/display', wait_until='domcontentloaded')
                assert page.url == base + '/#ketersediaan', page.url
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            listener.close()
    print('Lulus: submenu satu dokumen, draft tetap, semua meja+alasan, hanya siap dipilih, cetak,4lebar,URLlama, tanpaJSerror. Data produksi tidak diubah.')


if __name__ == '__main__':
    main()
