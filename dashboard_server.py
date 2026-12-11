#!/usr/bin/env python3
"""Dashboard browser lokal untuk webcam dan mesin Cafe Monitor yang sudah ada."""
import argparse
import asyncio
import csv
import errno
import io
import json
import socket
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import cafe_monitor as monitor
import multi_camera
from bluetooth_cameras import BluetoothCameras, BluetoothError
from cafe_ai import AIUnavailable, CafeAssistant
from cafe_analytics import build_report
from cafe_pos import register_pos
from dashboard_runtime import MonitorManager, discover_webcams
from network_cameras import NetworkCameraError, NetworkCameras


BASE_DIR = Path(__file__).resolve().parent
CONFIG = {
    "HOST": "127.0.0.1",
    "PORT": 8765,
    "WEB_DIR": BASE_DIR / "web",
    "PREFERENCES_FILE": monitor.CONFIG["DATA_DIR"] / "dashboard.json",
    "STREAM_FPS": 20,
    "STREAM_WIDTH": 960,
    "JPEG_QUALITY": 82,
    "STALE_SEC": 4.0,
    "HISTORY_LIMIT": 200,
    "SHUTDOWN_TIMEOUT_SEC": 15.0,
    "AUTO_START": True,
}


class Control(BaseModel):
    action: Literal["start", "stop", "pause", "boxes", "snapshot", "record"]


class ModeChoice(BaseModel):
    mode: Literal["presence", "pose", "hybrid"]


class ZoneChoice(BaseModel):
    source_size: list[int] = Field(min_length=2, max_length=2)
    tables: list[dict] = Field(min_length=1, max_length=100)


class OnvifChoice(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    username: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=256)


class CameraConnection(BaseModel):
    source: str | None = Field(default=None, min_length=1, max_length=512)
    onvif: OnvifChoice | None = None


class NewCamera(CameraConnection):
    name: str = Field(min_length=1, max_length=50)
    backend: Literal["auto", "any", "dshow", "msmf"] = "auto"
    mode: Literal["presence", "pose", "hybrid"] = "presence"
    start: bool = True


class EditCamera(CameraConnection):
    name: str | None = Field(default=None, min_length=1, max_length=50)
    backend: Literal["auto", "any", "dshow", "msmf"] | None = None
    mode: Literal["presence", "pose", "hybrid"] | None = None
    start: bool | None = None


class BluetoothChoice(BaseModel):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=1200)
    days: int = Field(default=30, ge=1, le=90)
    camera_id: str | None = None
    provider: Literal["bionic", "ollama"] = "bionic"
    history: list[ChatTurn] = Field(default_factory=list, max_length=6)


def create_app(manager, settings=None, assistants=None):
    settings = settings or CONFIG
    assistants = assistants or {"bionic": CafeAssistant(use_bionic=True), "ollama": CafeAssistant()}
    network_cameras = NetworkCameras()
    bluetooth = BluetoothCameras()

    @asynccontextmanager
    async def lifespan(app):
        if settings["AUTO_START"]:
            manager.start_all()
        yield
        await asyncio.to_thread(manager.stop_all)
        manager.inspections.close()

    app = FastAPI(title="Cafe Monitor", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.manager = manager
    pos = register_pos(app, manager, settings)

    @app.middleware("http")
    async def local_origin(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != request.url.netloc:
                return JSONResponse({"detail": "Permintaan harus berasal dari dashboard yang sedang dibuka."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path in ("/", "/pos", "/display"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/static/") and request.url.path.endswith((".js", ".css", ".html")):
            response.headers["Cache-Control"] = "no-cache"
        return response

    def camera(camera_id):
        worker = manager.cameras.get(camera_id)
        if worker is None:
            raise HTTPException(404, "Kamera tidak ditemukan.")
        return worker

    def analytics_report(days, camera_id):
        names = {item["id"]: item["name"] for item in manager.history_cameras()}
        if camera_id and camera_id not in names:
            raise HTTPException(404, "Kamera tidak ditemukan.")
        rows, errors = manager.history(full=True, camera_id=camera_id)
        report = build_report(rows, errors, days=days, camera_id=camera_id)
        report["period"]["camera_name"] = names.get(camera_id, "Semua kamera")
        return report

    @app.get("/")
    def index():
        return FileResponse(Path(settings["WEB_DIR"]) / "index.html")

    @app.get("/display")
    def visitor_display():
        return RedirectResponse("/#ketersediaan")

    @app.get("/pos")
    def cashier():
        return RedirectResponse("/#kasir")

    @app.get("/api/display")
    def display_status():
        return pos.display(manager.display_status())

    @app.get("/api/status")
    def status():
        return pos.monitor_status(manager.status())

    def resolved_source(choice):
        if choice.onvif and choice.source is not None:
            raise HTTPException(422, "Pilih kamera ONVIF atau isi satu sumber video.")
        if choice.onvif:
            try:
                source = network_cameras.source(choice.onvif.id, choice.onvif.username, choice.onvif.password)
            except NetworkCameraError as exc:
                raise HTTPException(422, str(exc)) from exc
            if len(source) > 512:
                raise HTTPException(422, "URL stream terlalu panjang.")
            return source
        return choice.source

    @app.post("/api/cameras", status_code=201)
    def add_camera(choice: NewCamera):
        source = resolved_source(choice)
        if source is None:
            raise HTTPException(422, "Pilih kamera ONVIF atau isi sumber video.")
        try:
            worker = manager.add_camera(choice.name, source, choice.backend, choice.mode, start=choice.start)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, "Konfigurasi kamera gagal disimpan. Periksa folder data.") from exc
        return {"camera": worker.status()}

    @app.patch("/api/cameras/{camera_id}")
    def edit_camera(camera_id: str, choice: EditCamera):
        camera(camera_id)
        source = resolved_source(choice)
        try:
            worker = manager.edit_camera(camera_id, name=choice.name, source=source, backend=choice.backend,
                                         mode=choice.mode, start=choice.start)
        except KeyError as exc:
            raise HTTPException(404, "Kamera tidak ditemukan.") from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, "Konfigurasi kamera gagal disimpan. Periksa folder data.") from exc
        return {"camera": worker.status()}

    @app.get("/api/cameras/devices")
    def camera_devices():
        try:
            return discover_webcams()
        except (ImportError, OSError, RuntimeError) as exc:
            raise HTTPException(503, "Pemindai tidak tersedia. Periksa instalasi atau masukkan indeks secara manual.") from exc

    @app.post("/api/cameras/network/scan")
    def scan_network_cameras():
        try:
            return network_cameras.scan()
        except NetworkCameraError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.post("/api/cameras/bluetooth/scan")
    async def scan_bluetooth():
        try:
            return await bluetooth.scan()
        except BluetoothError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.post("/api/cameras/bluetooth/pair")
    async def pair_bluetooth(choice: BluetoothChoice):
        try:
            await bluetooth.pair(choice.id)
        except BluetoothError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"paired": True}

    @app.delete("/api/cameras/{camera_id}")
    def remove_camera(camera_id: str):
        try:
            manager.remove_camera(camera_id)
        except KeyError as exc:
            raise HTTPException(404, "Kamera tidak ditemukan.") from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, "Konfigurasi kamera gagal disimpan. Periksa folder data.") from exc
        return {"ok": True}

    @app.get("/api/analytics")
    def analytics(days: int = Query(30, ge=1, le=90), camera_id: str | None = None):
        return analytics_report(days, camera_id)

    @app.get("/api/ai/status")
    def ai_status(provider: Literal["bionic", "ollama"] = "bionic"):
        return assistants[provider].status()

    @app.post("/api/ai/chat")
    def ask_ai(choice: ChatQuestion):
        question = choice.question.strip()
        if not question:
            raise HTTPException(422, "Tulis pertanyaan terlebih dahulu.")
        report = analytics_report(choice.days, choice.camera_id)
        assistant = assistants[choice.provider]
        history = [turn.model_dump() for turn in choice.history]
        try:
            answer = assistant.ask(question, history, report)
        except AIUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        return {"answer": answer, "provider": assistant.provider, "model": assistant.model,
                "period": report["period"], "sessions": report["totals"]["sessions"]}

    @app.get("/api/events")
    async def events(request: Request):
        async def updates():
            while not await request.is_disconnected():
                yield "data: " + json.dumps(pos.monitor_status(manager.status()), ensure_ascii=False, allow_nan=False) + "\n\n"
                await asyncio.sleep(0.4)
        return StreamingResponse(updates(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/cameras/{camera_id}/stream")
    async def stream(camera_id: str, request: Request, annotations: bool = True):
        worker = camera(camera_id)

        async def frames():
            previous = -1
            generation = worker.generation
            while not worker.retired and not await request.is_disconnected():
                with worker.lock:
                    jpeg = worker.jpeg if annotations else worker.raw_jpeg
                    seq, phase = worker.frame_seq, worker.phase
                if worker.generation != generation or phase in ("stopped", "error"):
                    break
                if jpeg and seq != previous:
                    previous = seq
                    yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n"
                else:
                    await asyncio.sleep(0.025)
        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/api/cameras/{camera_id}/frame")
    def frame(camera_id: str):
        worker = camera(camera_id)
        with worker.lock:
            jpeg = worker.raw_jpeg
        if not jpeg:
            raise HTTPException(409, "Gambar belum tersedia. Mulai kamera dan tunggu gambar pertama.")
        return Response(jpeg, media_type="image/jpeg")

    @app.post("/api/cameras/{camera_id}/control")
    async def control(camera_id: str, command: Control):
        worker = camera(camera_id)
        try:
            await asyncio.to_thread(worker.control, command.action)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True, "camera": worker.status()}

    @app.post("/api/cameras/{camera_id}/mode")
    async def mode(camera_id: str, choice: ModeChoice):
        worker = camera(camera_id)
        try:
            await asyncio.to_thread(worker.change_mode, choice.mode)
            await asyncio.to_thread(manager.save_preferences)
        except (ValueError, RuntimeError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True, "camera": worker.status()}

    @app.get("/api/cameras/{camera_id}/zones")
    def zones(camera_id: str):
        try:
            return camera(camera_id).zones()
        except (OSError, ValueError) as exc:
            raise HTTPException(409, "File zona tidak dapat dibaca. Periksa JSON atau pulihkan file .bak.") from exc

    @app.put("/api/cameras/{camera_id}/zones")
    async def save_zones(camera_id: str, choice: ZoneChoice):
        try:
            result = await asyncio.to_thread(camera(camera_id).save_zones, choice.model_dump())
        except (ValueError, RuntimeError, OSError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True, "zones": result}

    @app.post("/api/control-all")
    async def control_all(command: Control):
        try:
            if command.action == "start":
                await asyncio.to_thread(manager.start_all)
            elif command.action == "stop":
                await asyncio.to_thread(manager.stop_all)
            else:
                workers = [worker for _, worker in manager.camera_items()]
                active = [worker for worker in workers if worker.phase in ("online", "paused")]
                target_paused = not active or not all(worker.status()["paused"] for worker in active)
                for worker in workers:
                    if worker.phase in ("online", "paused"):
                        if command.action == "pause" and worker.status()["paused"] == target_paused:
                            continue
                        await asyncio.to_thread(worker.control, command.action)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True}

    @app.get("/api/history")
    def history(page: int | None = Query(None, ge=1), page_size: int = Query(20, ge=1, le=100),
                camera_id: str = "", search: str = ""):
        if page is None and not camera_id and not search:
            rows, errors = manager.history()
            return {"sessions": rows, "errors": errors}
        rows, errors = history_rows(camera_id, search)
        total = len(rows)
        page_count = max(1, (total + page_size - 1) // page_size)
        page = min(page or 1, page_count)
        offset = (page - 1) * page_size
        return {"sessions": rows[offset:offset + page_size], "errors": errors,
                "page": page, "page_count": page_count, "page_size": page_size, "total": total}

    def history_rows(camera_id, search):
        rows, errors = manager.history(full=True, camera_id=camera_id)
        search = search.strip().casefold()
        return [row for row in rows if search in row["meja"].casefold()], errors

    @app.get("/api/history.csv")
    def history_csv(camera_id: str = "", search: str = ""):
        rows, _ = history_rows(camera_id, search)
        stream = io.StringIO(newline="")
        fields = ["camera_name", "meja", "mulai", "selesai", "durasi_detik", "durasi_hms", "orang_maks", "catatan"]
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            # Nama meja berasal dari pengguna; cegah rumus saat CSV dibuka di spreadsheet.
            writer.writerow({key: "'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@"))
                             else value for key, value in row.items()})
        return Response("\ufeff" + stream.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="riwayat-sesi.csv"'})

    app.mount("/static", StaticFiles(directory=settings["WEB_DIR"], check_dir=False), name="static")
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=CONFIG["HOST"])
    parser.add_argument("--port", type=int, default=CONFIG["PORT"])
    parser.add_argument("--mode", choices=monitor.MODES, help="mode awal untuk semua kamera, menimpa pilihan tersimpan")
    parser.add_argument("--no-start", action="store_true", help="buka dashboard dahulu, kamera dimulai lewat tombol")
    args = parser.parse_args()
    import uvicorn

    ipv6 = ":" in args.host
    family = socket.AF_INET6 if ipv6 else socket.AF_INET
    url_host = f"[{args.host}]" if ipv6 else args.host
    # Cadangkan port sebelum FastAPI memulai proses kamera.
    try:
        listener = socket.create_server((args.host, args.port), family=family)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise SystemExit(
                f"Port {args.port} sedang dipakai. Jika Cafe Monitor sudah berjalan, "
                f"buka http://{url_host}:{args.port} di browser."
            ) from None
        raise SystemExit(f"Dashboard gagal membuka port {args.port}: {exc}") from None

    with listener:
        port = listener.getsockname()[1]
        settings = dict(CONFIG, AUTO_START=not args.no_start)
        manager = MonitorManager(multi_camera.camera_configs(multi_camera.CONFIG), settings, mode=args.mode)
        server = uvicorn.Server(uvicorn.Config(create_app(manager, settings), log_level="warning"))
        print(f"Dashboard Cafe Monitor: http://{url_host}:{port}", flush=True)
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
