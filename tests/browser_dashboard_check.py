"""Pemeriksaan browser pada kamera nyata; tangkapan layar selalu menutupi gambar kamera."""
import argparse
import ctypes
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--out", type=Path, default=Path(".impeccable/review"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    report = {"checks": [], "screenshots_redacted": True, "js_errors": [], "viewports": []}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page.on("pageerror", lambda error: report["js_errors"].append(str(error)))

        def status():
            response = page.request.get(args.url + "/api/status")
            assert response.ok
            return {camera["id"]: camera for camera in response.json()["cameras"]}

        def wait_for(condition, message, timeout=30):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                result = status()
                if condition(result):
                    return result
                time.sleep(0.15)
            raise AssertionError(message)

        page.goto(args.url, wait_until="domcontentloaded")
        page.wait_for_selector(".table-row")
        wait_for(lambda cameras: all(camera["phase"] == "online" for camera in cameras.values()), "Dua kamera belum aktif.")
        page.wait_for_function("document.querySelector('.camera-card:not([hidden]) img').naturalWidth > 0")
        assert page.locator(".table-row").count() >= 2
        report["checks"].append("Dua kamera aktif dengan gambar webcam asli dan daftar meja.")

        page.locator(".table-row").filter(has=page.locator(".table-meta", has_text="Kamera 2")).first.click()
        page.wait_for_selector(".focus-caption:not([hidden])")
        assert page.locator(".camera-card:not([hidden]) h3").inner_text() == "Kamera 2"
        assert page.locator(".video-overlay polygon").count() == 1
        report["checks"].append("Pilihan meja membuka kamera yang sesuai dan menyorot poligon.")

        page.locator("#view-toggle").click()
        assert page.locator(".camera-card:not([hidden])").count() == 2
        page.locator(".camera-card").nth(0).locator(".pause-control").click()
        wait_for(lambda cameras: cameras["cam0"]["paused"] and not cameras["cam1"]["paused"], "Jeda satu kamera tidak terpisah.")
        page.locator("#all-primary").click()
        wait_for(lambda cameras: all(camera["paused"] for camera in cameras.values()), "Jeda semua tidak konsisten.")
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator(".table-row.is-paused .table-meta").first.wait_for(state="visible")
        assert page.locator(".table-row.is-paused").first.get_attribute("aria-label").endswith("pemantauan dijeda")
        page.set_viewport_size({"width": 1440, "height": 900})
        before = status()["cam0"]["frame_seq"]
        time.sleep(0.3)
        assert status()["cam0"]["frame_seq"] == before
        page.locator("#all-primary").click()
        wait_for(lambda cameras: not any(camera["paused"] for camera in cameras.values()), "Kamera belum dilanjutkan.")
        report["checks"].append("Jeda per kamera, jeda semua, dan lanjut semua bekerja tanpa membalik kamera yang sudah dijeda.")

        page.get_by_role("link", name="Pengaturan", exact=True).click()
        original = status()["cam1"]["mode"]
        for mode in ("presence", "pose", "hybrid"):
            if status()["cam1"]["mode"] == mode:
                continue
            other_before = status()["cam0"]["frame_seq"]
            page.locator("#settings-mode-cam1").select_option(mode)
            wait_for(lambda cameras: cameras["cam1"]["mode"] == mode and cameras["cam1"]["phase"] == "online", f"Mode {mode} belum aktif.")
            assert status()["cam0"]["frame_seq"] > other_before
        if original != "hybrid":
            page.locator("#settings-mode-cam1").select_option(original)
            wait_for(lambda cameras: cameras["cam1"]["mode"] == original and cameras["cam1"]["phase"] == "online", "Mode awal belum dipulihkan.")
        report["checks"].append("Ketiga mode dapat dipilih; penggantian kamera kedua tidak menghentikan kamera pertama.")

        original_zones = page.request.get(args.url + "/api/cameras/cam1/zones").json()
        page.locator(".settings-camera").nth(1).get_by_role("button", name="Atur zona").click()
        page.wait_for_selector("#zone-dialog[open]")
        assert page.locator("#zone-name").input_value() == original_zones["tables"][0]["name"]
        page.locator("#zone-add").click()
        box = page.locator("#zone-canvas").bounding_box()
        for x, y in ((0.15, 0.15), (0.3, 0.15), (0.3, 0.3)):
            page.mouse.click(box["x"] + x * box["width"], box["y"] + y * box["height"])
        page.locator("#zone-finish").click()
        assert page.locator("#zone-list button").count() == len(original_zones["tables"]) + 1
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator("#zone-close").click()
        assert page.request.get(args.url + "/api/cameras/cam1/zones").json() == original_zones
        page.locator(".settings-camera").nth(1).get_by_role("button", name="Atur zona").click()
        page.wait_for_selector("#zone-dialog[open]")
        page.locator("#zone-save").click()
        page.wait_for_selector("#zone-dialog[open]", state="detached")
        wait_for(lambda cameras: cameras["cam1"]["phase"] == "online", "Kamera belum kembali setelah zona disimpan.")
        assert page.request.get(args.url + "/api/cameras/cam1/zones").json() == original_zones
        report["checks"].append("Editor dapat menambah zona, membatalkan perubahan, dan menyimpan ulang zona asli tanpa mengubah koordinat.")

        page.get_by_role("link", name="Riwayat sesi", exact=True).click()
        page.wait_for_selector("#history-body tr")
        page.locator("#history-camera").select_option("cam0")
        assert all("Kamera 1" in text for text in page.locator("#history-body tr").all_inner_texts())
        page.locator("#history-search").fill("tidak-ada-hasil-ini")
        assert page.locator("#history-empty").is_visible()
        page.locator("#history-search").fill("")
        with page.expect_download() as download:
            page.locator("#export-history").click()
        path = download.value.path()
        assert "camera_name" in Path(path).read_text(encoding="utf-8-sig")
        report["checks"].append("Riwayat asli, filter kamera, pencarian kosong, dan unduh CSV bekerja.")

        page.get_by_role("link", name="Pantauan", exact=True).click()
        page.locator(".camera-tab").first.click()
        page.locator(".table-row").first.click()
        # Pemeriksaan visual tidak boleh menyimpan wajah atau gambar webcam.
        page.add_style_tag(content=".video-stage img,.video-overlay{visibility:hidden!important}.video-stage::after{content:'Gambar webcam disembunyikan pada tangkapan layar pemeriksaan';position:absolute;inset:0;display:flex;align-items:center;justify-content:center;text-align:center;padding:24px;background:#172c21;color:#d5e4da;font:14px Manrope,sans-serif;z-index:5}")
        viewports = [(1440, 900, "desktop.png"), (390, 844, "mobile.png"), (375, 812, "mobile-375.png"), (1280, 800, "desktop-1280.png")]
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            width, height = ctypes.windll.user32.GetSystemMetrics(0), ctypes.windll.user32.GetSystemMetrics(1)
            if width > 0 and height > 0 and (width, height) not in [(w, h) for w, h, _ in viewports]:
                viewports.append((width, height, f"user-{width}.png"))
        except AttributeError:
            pass
        for width, height, filename in viewports:
            page.set_viewport_size({"width": width, "height": height})
            page.evaluate("document.fonts.ready")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"Konten melebar pada {width}px"
            if width <= 650:
                first_table = page.locator(".table-row").first.bounding_box()
                camera = page.locator(".camera-workspace").bounding_box()
                assert first_table["y"] + first_table["height"] <= height
                assert first_table["y"] < camera["y"]
            page.evaluate("window.scrollTo(0, 0)")
            page.screenshot(path=str(args.out / filename), full_page=True)
            report["viewports"].append({"width": width, "height": height, "file": filename})
        page.emulate_media(reduced_motion="reduce")
        assert page.locator("#all-primary").is_enabled()
        assert not report["js_errors"], report["js_errors"]
        report["checks"].append("Tidak ada error JavaScript atau overflow halaman pada seluruh ukuran yang diperiksa.")
        browser.close()
    (args.out / "browser-check.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
