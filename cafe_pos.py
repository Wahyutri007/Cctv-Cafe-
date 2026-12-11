"""POS lokal: rupiah bulat, harga dari server, transaksi atomik, meja dari CCTV."""
import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

WIB = timezone(timedelta(hours=7))


def timestamp():
    return datetime.now(WIB).isoformat(timespec="seconds")


class PosError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


class ProductChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    category: str = Field(default="", max_length=60)
    price: int = Field(ge=0, le=100_000_000, strict=True)
    available: bool = Field(default=True, strict=True)


class OrderItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: int = Field(gt=0, strict=True)
    quantity: int = Field(ge=1, le=100, strict=True)


class OrderChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{16,80}$")
    service: Literal["dine_in", "takeaway"]
    table_id: str | None = Field(default=None, max_length=180)
    customer: str = Field(default="", max_length=100)
    note: str = Field(default="", max_length=500)
    expected_total: int = Field(ge=0, le=1_000_000_000_000, strict=True)
    items: list[OrderItem] = Field(min_length=1, max_length=100)


class PaymentChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: Literal["cash", "noncash"]
    received: int = Field(ge=0, le=100_000_000_000, strict=True)


class CancelChoice(BaseModel):
    reason: str = Field(min_length=1, max_length=200)


class PosStore:
    def __init__(self, path, table_provider):
        self.path = Path(path)
        self.table_provider = table_provider
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL, category TEXT NOT NULL DEFAULT '',
                    price INTEGER NOT NULL CHECK(price >= 0),
                    available INTEGER NOT NULL DEFAULT 1,
                    archived INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS orders (
                    ticket INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT NOT NULL UNIQUE, request_id TEXT NOT NULL UNIQUE, payload_hash TEXT NOT NULL,
                    service TEXT NOT NULL, table_id TEXT, table_name TEXT NOT NULL, floor TEXT NOT NULL,
                    customer TEXT NOT NULL, note TEXT NOT NULL, total INTEGER NOT NULL CHECK(total >= 0),
                    state TEXT NOT NULL DEFAULT 'open', paid INTEGER NOT NULL DEFAULT 0,
                    method TEXT, received INTEGER, change_amount INTEGER, paid_at TEXT,
                    created_at TEXT NOT NULL, completed_at TEXT, cancel_reason TEXT
                );
                CREATE TABLE IF NOT EXISTS order_items (
                    order_id TEXT NOT NULL REFERENCES orders(id),
                    product_id INTEGER NOT NULL REFERENCES products(id),
                    name TEXT NOT NULL, price INTEGER NOT NULL, quantity INTEGER NOT NULL,
                    PRIMARY KEY(order_id, product_id)
                );
                CREATE TABLE IF NOT EXISTS table_holds (
                    table_id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE REFERENCES orders(id)
                );
                CREATE INDEX IF NOT EXISTS orders_created ON orders(created_at);
            """)

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def products(self):
        with self.connection() as db:
            return [dict(row, available=bool(row["available"])) for row in db.execute(
                "SELECT id,name,category,price,available,updated_at FROM products WHERE archived=0 ORDER BY category,name,id")]

    def save_product(self, choice, product_id=None):
        name, category = choice.name.strip(), choice.category.strip()
        if not name:
            raise PosError("Nama menu wajib diisi.", 422)
        with self.connection(write=True) as db:
            values = (name, category, choice.price, int(choice.available), timestamp())
            if product_id is None:
                product_id = db.execute(
                    "INSERT INTO products(name,category,price,available,updated_at) VALUES (?,?,?,?,?)", values).lastrowid
            else:
                changed = db.execute("UPDATE products SET name=?,category=?,price=?,available=?,updated_at=? WHERE id=? AND archived=0",
                                     (*values, product_id)).rowcount
                if not changed:
                    raise PosError("Menu tidak ditemukan.", 404)
            return dict(db.execute("SELECT id,name,category,price,available FROM products WHERE id=?", (product_id,)).fetchone())

    def archive_product(self, product_id):
        with self.connection(write=True) as db:
            if not db.execute("UPDATE products SET archived=1,available=0,updated_at=? WHERE id=? AND archived=0",
                              (timestamp(), product_id)).rowcount:
                raise PosError("Menu tidak ditemukan.", 404)

    @staticmethod
    def reconcile_holds(db, tables):
        by_id = {table["id"]: table for table in tables}
        # Setelah pelanggan duduk, CCTV mengambil alih status meja. Jeda/kotor tidak melepas meja.
        for hold in db.execute("SELECT * FROM table_holds").fetchall():
            table = by_id.get(hold["table_id"])
            if table is None or table["status"] == "occupied":
                db.execute("DELETE FROM table_holds WHERE table_id=?", (hold["table_id"],))
        return {row["table_id"]: row["order_id"] for row in db.execute("SELECT * FROM table_holds")}

    def tables(self):
        with self.connection(write=True) as db:
            display = self.table_provider()
            tables = display.get("tables", [])
            holds = self.reconcile_holds(db, tables)
            offered = [dict(table, reserved=table["id"] in holds) for table in tables]
            return {"tables": [table for table in offered if table["status"] == "ready" and not table["reserved"]],
                    "all_tables": offered, "updated_at": display.get("updated_at")}

    def display(self, display):
        with self.connection(write=True) as db:
            holds = self.reconcile_holds(db, display.get("tables", []))
        for table in display.get("tables", []):
            if table["id"] in holds and table["status"] == "ready":
                table.update(status="unknown", label="Belum dapat dipastikan", ready_at=None,
                             reason="Meja sudah dipilih dalam pesanan POS. Menunggu pelanggan duduk.")
        by_id = {table["id"]: table for table in display.get("tables", [])}
        for camera in display.get("cameras", []):
            for table in camera.get("tables", []):
                if table["id"] in by_id:
                    table.update({key: value for key, value in by_id[table["id"]].items() if key != "polygon"})
        return display

    def monitor_status(self, status):
        """Gunakan status penawaran POS yang sama pada pantauan dan layar pengunjung."""
        entries = []
        references = {}
        for camera in status.get("cameras", []):
            for table in camera.get("tables", []):
                table_id = camera["id"] + "/" + table["name"]
                readiness = table.get("readiness") or {"status": "unknown", "label": "Belum dapat dipastikan", "ready_at": None}
                entries.append(dict(readiness, id=table_id))
                references[table_id] = table
        for offered in self.display({"tables": entries}).get("tables", []):
            references[offered["id"]]["readiness"] = {key: value for key, value in offered.items() if key != "id"}
        return status

    @staticmethod
    def order_row(db, order_id):
        row = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if row is None:
            raise PosError("Pesanan tidak ditemukan.", 404)
        result = dict(row)
        result.pop("payload_hash")
        result.pop("request_id")
        result["paid"] = bool(result["paid"])
        result["number"] = f"CM-{result['ticket']:05d}"
        result["items"] = [dict(item) for item in db.execute(
            "SELECT product_id,name,price,quantity FROM order_items WHERE order_id=? ORDER BY product_id", (order_id,))]
        return result

    def order(self, order_id):
        with self.connection() as db:
            return self.order_row(db, order_id)

    def create_order(self, choice):
        data = choice.model_dump()
        signature = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if len({item.product_id for item in choice.items}) != len(choice.items):
            raise PosError("Gabungkan jumlah untuk menu yang sama dalam satu baris.", 422)
        if (choice.service == "dine_in") != bool(choice.table_id):
            raise PosError("Pilih satu meja untuk makan di tempat. Bungkus tidak memakai meja.", 422)
        with self.connection(write=True) as db:
            previous = db.execute("SELECT id,payload_hash FROM orders WHERE request_id=?", (choice.request_id,)).fetchone()
            if previous:
                if previous["payload_hash"] != signature:
                    raise PosError("Permintaan sudah dipakai untuk pesanan berbeda. Muat ulang pesanan.")
                return self.order_row(db, previous["id"])
            items, total = [], 0
            for item in choice.items:
                product = db.execute("SELECT * FROM products WHERE id=? AND archived=0 AND available=1",
                                     (item.product_id,)).fetchone()
                if product is None:
                    raise PosError("Salah satu menu sudah tidak tersedia. Perbarui keranjang.")
                total += product["price"] * item.quantity
                items.append((product, item.quantity))
            if total != choice.expected_total:
                raise PosError("Harga menu berubah. Perbarui keranjang dan periksa total sebelum menyimpan.")
            table = {"name": "", "floor": ""}
            if choice.service == "dine_in":
                tables = self.table_provider().get("tables", [])
                holds = self.reconcile_holds(db, tables)
                table = next((table for table in tables if table["id"] == choice.table_id), None)
                if table is None or table["status"] != "ready" or choice.table_id in holds:
                    raise PosError("Meja ini tidak lagi siap digunakan. Pilih meja lain dari CCTV.")
            order_id = uuid.uuid4().hex
            db.execute("""INSERT INTO orders(id,request_id,payload_hash,service,table_id,table_name,floor,customer,note,total,created_at)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                       (order_id, choice.request_id, signature, choice.service, choice.table_id, table["name"], table["floor"],
                        choice.customer.strip(), choice.note.strip(), total, timestamp()))
            for product, quantity in items:
                db.execute("INSERT INTO order_items VALUES (?,?,?,?,?)", (order_id, product["id"], product["name"], product["price"], quantity))
            if choice.service == "dine_in":
                db.execute("INSERT INTO table_holds VALUES (?,?)", (choice.table_id, order_id))
            return self.order_row(db, order_id)

    def pay(self, order_id, choice):
        with self.connection(write=True) as db:
            order = self.order_row(db, order_id)
            if order["paid"]:
                if order["method"] == choice.method and order["received"] == choice.received:
                    return order
                raise PosError("Pembayaran pesanan ini sudah tercatat.")
            if order["state"] != "open":
                raise PosError("Pesanan ini sudah ditutup.")
            if choice.received < order["total"] or (choice.method == "noncash" and choice.received != order["total"]):
                raise PosError("Nominal pembayaran tidak sesuai. Tunai harus cukup, non tunai harus tepat total.", 422)
            db.execute("UPDATE orders SET paid=1,method=?,received=?,change_amount=?,paid_at=? WHERE id=?",
                       (choice.method, choice.received, choice.received - order["total"], timestamp(), order_id))
            return self.order_row(db, order_id)

    def finish(self, order_id, reason=None):
        with self.connection(write=True) as db:
            order = self.order_row(db, order_id)
            state = "cancelled" if reason is not None else "completed"
            if order["state"] == state:
                return order
            if order["state"] != "open" or (state == "cancelled" and order["paid"]):
                raise PosError("Pesanan sudah ditutup atau dibayar. Pembatalan berbayar memerlukan proses refund terpisah.")
            if state == "completed" and not order["paid"]:
                raise PosError("Catat pembayaran sebelum menyelesaikan pesanan.")
            if reason is not None and not reason.strip():
                raise PosError("Isi alasan pembatalan.", 422)
            db.execute("UPDATE orders SET state=?,completed_at=?,cancel_reason=? WHERE id=?", (state, timestamp(), reason, order_id))
            db.execute("DELETE FROM table_holds WHERE order_id=?", (order_id,))
            return self.order_row(db, order_id)

    def orders(self, page=1, state="all"):
        with self.connection() as db:
            clause, params = ("", []) if state == "all" else (" WHERE state=?", [state])
            count = db.execute("SELECT count(*) FROM orders" + clause, params).fetchone()[0]
            pages = max(1, (count + 19) // 20)
            page = min(page, pages)
            ids = db.execute("SELECT id FROM orders" + clause + " ORDER BY ticket DESC LIMIT 20 OFFSET ?",
                             [*params, (page - 1) * 20]).fetchall()
            today = datetime.now(WIB).date().isoformat()
            summary = dict(db.execute("""SELECT COALESCE(sum(CASE WHEN paid=1 AND substr(paid_at,1,10)=? THEN total ELSE 0 END),0) AS sales,
                sum(CASE WHEN paid=1 AND substr(paid_at,1,10)=? THEN 1 ELSE 0 END) AS paid_orders,
                sum(CASE WHEN state='open' AND paid=0 THEN 1 ELSE 0 END) AS unpaid_orders FROM orders""", (today, today)).fetchone())
            summary = {key: value or 0 for key, value in summary.items()}
            return {"orders": [self.order_row(db, row["id"]) for row in ids], "page": page, "pages": pages,
                    "total": count, "summary": summary}


def register_pos(app, manager, settings):
    store = PosStore(settings.get("POS_DB_FILE", Path(settings["PREFERENCES_FILE"]).parent / "pos.sqlite3"), manager.display_status)
    app.state.pos = store
    router = APIRouter(prefix="/api/pos")

    @app.exception_handler(PosError)
    async def pos_error(request, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @router.get("/products")
    def products():
        return {"products": store.products()}

    @router.post("/products", status_code=201)
    def add_product(choice: ProductChoice):
        return store.save_product(choice)

    @router.put("/products/{product_id}")
    def edit_product(product_id: int, choice: ProductChoice):
        return store.save_product(choice, product_id)

    @router.delete("/products/{product_id}")
    def archive_product(product_id: int):
        store.archive_product(product_id)
        return {"ok": True}

    @router.get("/tables")
    def tables():
        return store.tables()

    @router.get("/orders")
    def orders(page: int = Query(1, ge=1), state: Literal["all", "open", "completed", "cancelled"] = "all"):
        return store.orders(page, state)

    @router.post("/orders", status_code=201)
    def create_order(choice: OrderChoice):
        return store.create_order(choice)

    @router.get("/orders/{order_id}")
    def order(order_id: str):
        return store.order(order_id)

    @router.post("/orders/{order_id}/pay")
    def pay(order_id: str, choice: PaymentChoice):
        return store.pay(order_id, choice)

    @router.post("/orders/{order_id}/complete")
    def complete(order_id: str):
        return store.finish(order_id)

    @router.post("/orders/{order_id}/cancel")
    def cancel(order_id: str, choice: CancelChoice):
        return store.finish(order_id, choice.reason)

    app.include_router(router)
    return store
