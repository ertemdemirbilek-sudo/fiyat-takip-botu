"""Takip edilen ürünler ve fiyat geçmişi için SQLite veritabanı katmanı."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from fiyat_takip.tracker import PriceEvaluation, evaluate_price_drop


@dataclass(frozen=True)
class TrackedProduct:
    id: int
    chat_id: int
    url: str
    site: str
    title: str
    initial_price: float
    last_price: float
    lowest_price: float
    drop_percent: float
    last_alerted_price: float | None
    consecutive_errors: int
    last_error: str | None
    created_at: str
    last_checked_at: str | None


@dataclass(frozen=True)
class Ddr5Watch:
    chat_id: int
    drop_percent: float
    enabled: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class TrackedDdr5Ram:
    id: int
    chat_id: int
    url: str
    site: str
    title: str
    capacity_gb: int
    initial_price: float
    last_price: float
    lowest_price: float
    last_alerted_price: float | None
    created_at: str
    last_checked_at: str


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ProductStorage:
    """SQLite tabanlı ürün takip veritabanı."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    url TEXT NOT NULL,
                    site TEXT NOT NULL,
                    title TEXT NOT NULL,
                    initial_price REAL NOT NULL,
                    last_price REAL NOT NULL,
                    lowest_price REAL NOT NULL,
                    drop_percent REAL NOT NULL,
                    last_alerted_price REAL,
                    consecutive_errors INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    last_checked_at TEXT,
                    UNIQUE(chat_id, url)
                );

                CREATE TABLE IF NOT EXISTS price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_id INTEGER NOT NULL,
                    price REAL NOT NULL,
                    checked_at TEXT NOT NULL,
                    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS ddr5_watches (
                    chat_id INTEGER PRIMARY KEY,
                    drop_percent REAL NOT NULL DEFAULT 30.0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ddr5_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    url TEXT NOT NULL,
                    site TEXT NOT NULL,
                    title TEXT NOT NULL,
                    capacity_gb INTEGER NOT NULL,
                    initial_price REAL NOT NULL,
                    last_price REAL NOT NULL,
                    lowest_price REAL NOT NULL,
                    last_alerted_price REAL,
                    created_at TEXT NOT NULL,
                    last_checked_at TEXT NOT NULL,
                    UNIQUE(chat_id, url)
                );

                CREATE TABLE IF NOT EXISTS bot_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def _row_to_product(row: sqlite3.Row) -> TrackedProduct:
        return TrackedProduct(
            id=int(row["id"]),
            chat_id=int(row["chat_id"]),
            url=str(row["url"]),
            site=str(row["site"]),
            title=str(row["title"]),
            initial_price=float(row["initial_price"]),
            last_price=float(row["last_price"]),
            lowest_price=float(row["lowest_price"]),
            drop_percent=float(row["drop_percent"]),
            last_alerted_price=(
                float(row["last_alerted_price"])
                if row["last_alerted_price"] is not None
                else None
            ),
            consecutive_errors=int(row["consecutive_errors"]),
            last_error=str(row["last_error"]) if row["last_error"] is not None else None,
            created_at=str(row["created_at"]),
            last_checked_at=(
                str(row["last_checked_at"]) if row["last_checked_at"] is not None else None
            ),
        )

    def add_product(
        self,
        chat_id: int,
        url: str,
        site: str,
        title: str,
        initial_price: float,
        drop_percent: float,
    ) -> tuple[TrackedProduct, bool]:
        """Ürün ekler. Aynı sohbet için aynı link zaten varsa günceller.

        Dönüş: (ürün, yeni_eklendi_mi)
        """
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM products WHERE chat_id = ? AND url = ?",
                (chat_id, url),
            ).fetchone()

            if existing is not None:
                product_id = int(existing["id"])
                conn.execute(
                    """
                    UPDATE products
                    SET title = ?, drop_percent = ?, last_price = ?,
                        lowest_price = MIN(lowest_price, ?),
                        last_checked_at = ?, consecutive_errors = 0, last_error = NULL
                    WHERE id = ?
                    """,
                    (title, drop_percent, initial_price, initial_price, now, product_id),
                )
                row = conn.execute(
                    "SELECT * FROM products WHERE id = ?", (product_id,)
                ).fetchone()
                return self._row_to_product(row), False

            cursor = conn.execute(
                """
                INSERT INTO products (
                    chat_id, url, site, title, initial_price, last_price,
                    lowest_price, drop_percent, last_alerted_price,
                    consecutive_errors, last_error, created_at, last_checked_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, NULL, ?, ?)
                """,
                (
                    chat_id,
                    url,
                    site,
                    title,
                    initial_price,
                    initial_price,
                    initial_price,
                    drop_percent,
                    now,
                    now,
                ),
            )
            product_id = int(cursor.lastrowid)
            conn.execute(
                "INSERT INTO price_history (product_id, price, checked_at) VALUES (?, ?, ?)",
                (product_id, initial_price, now),
            )
            row = conn.execute(
                "SELECT * FROM products WHERE id = ?", (product_id,)
            ).fetchone()
            return self._row_to_product(row), True

    def list_products(
        self, chat_id: int, site: str | None = None
    ) -> list[TrackedProduct]:
        with self._connect() as conn:
            if site is not None:
                rows = conn.execute(
                    "SELECT * FROM products WHERE chat_id = ? AND site = ? ORDER BY id ASC",
                    (chat_id, site),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM products WHERE chat_id = ? ORDER BY id ASC",
                    (chat_id,),
                ).fetchall()
        return [self._row_to_product(row) for row in rows]

    def get_all_products(self) -> list[TrackedProduct]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM products ORDER BY id ASC").fetchall()
        return [self._row_to_product(row) for row in rows]

    def get_product(self, product_id: int, chat_id: int) -> TrackedProduct | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM products WHERE id = ? AND chat_id = ?",
                (product_id, chat_id),
            ).fetchone()
        return self._row_to_product(row) if row is not None else None

    def delete_product(self, product_id: int, chat_id: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM products WHERE id = ? AND chat_id = ?",
                (product_id, chat_id),
            )
            return cursor.rowcount > 0

    def update_drop_percent(
        self, product_id: int, chat_id: int, drop_percent: float
    ) -> TrackedProduct | None:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE products
                SET drop_percent = ?, last_alerted_price = NULL
                WHERE id = ? AND chat_id = ?
                """,
                (drop_percent, product_id, chat_id),
            )
            if cursor.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM products WHERE id = ?", (product_id,)
            ).fetchone()
        return self._row_to_product(row)

    def reset_initial_price(
        self, product_id: int, chat_id: int, new_initial_price: float
    ) -> TrackedProduct | None:
        now = _utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE products
                SET initial_price = ?, last_price = ?, lowest_price = ?,
                    last_alerted_price = NULL, last_checked_at = ?,
                    consecutive_errors = 0, last_error = NULL
                WHERE id = ? AND chat_id = ?
                """,
                (
                    new_initial_price,
                    new_initial_price,
                    new_initial_price,
                    now,
                    product_id,
                    chat_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM products WHERE id = ?", (product_id,)
            ).fetchone()
        return self._row_to_product(row)

    def record_check_success(
        self,
        product_id: int,
        current_price: float,
        new_last_alerted_price: float | None,
        title: str | None = None,
    ) -> TrackedProduct | None:
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM products WHERE id = ?", (product_id,)
            ).fetchone()
            if existing is None:
                return None

            previous_price = float(existing["last_price"])
            lowest_price = min(float(existing["lowest_price"]), current_price)
            updated_title = title.strip() if title and title.strip() else str(existing["title"])

            conn.execute(
                """
                UPDATE products
                SET title = ?, last_price = ?, lowest_price = ?,
                    last_alerted_price = ?, consecutive_errors = 0,
                    last_error = NULL, last_checked_at = ?
                WHERE id = ?
                """,
                (
                    updated_title,
                    current_price,
                    lowest_price,
                    new_last_alerted_price,
                    now,
                    product_id,
                ),
            )

            if abs(previous_price - current_price) >= 0.01:
                conn.execute(
                    "INSERT INTO price_history (product_id, price, checked_at) VALUES (?, ?, ?)",
                    (product_id, current_price, now),
                )

            row = conn.execute(
                "SELECT * FROM products WHERE id = ?", (product_id,)
            ).fetchone()
        return self._row_to_product(row)

    def record_check_error(self, product_id: int, error_message: str) -> int:
        """Hata sayacını artırır ve yeni ardışık hata sayısını döner."""
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE products
                SET consecutive_errors = consecutive_errors + 1,
                    last_error = ?,
                    last_checked_at = ?
                WHERE id = ?
                """,
                (error_message[:500], now, product_id),
            )
            row = conn.execute(
                "SELECT consecutive_errors FROM products WHERE id = ?", (product_id,)
            ).fetchone()
        return int(row["consecutive_errors"]) if row is not None else 0

    # --- DDR5 RAM (16/24/32/48 GB) Katalog Takibi ---

    @staticmethod
    def _row_to_ddr5_watch(row: sqlite3.Row) -> Ddr5Watch:
        return Ddr5Watch(
            chat_id=int(row["chat_id"]),
            drop_percent=float(row["drop_percent"]),
            enabled=bool(row["enabled"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_ddr5_item(row: sqlite3.Row) -> TrackedDdr5Ram:
        return TrackedDdr5Ram(
            id=int(row["id"]),
            chat_id=int(row["chat_id"]),
            url=str(row["url"]),
            site=str(row["site"]),
            title=str(row["title"]),
            capacity_gb=int(row["capacity_gb"]),
            initial_price=float(row["initial_price"]),
            last_price=float(row["last_price"]),
            lowest_price=float(row["lowest_price"]),
            last_alerted_price=(
                float(row["last_alerted_price"])
                if row["last_alerted_price"] is not None
                else None
            ),
            created_at=str(row["created_at"]),
            last_checked_at=str(row["last_checked_at"]),
        )

    def enable_ddr5_watch(self, chat_id: int, drop_percent: float = 30.0) -> Ddr5Watch:
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM ddr5_watches WHERE chat_id = ?", (chat_id,)
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO ddr5_watches (chat_id, drop_percent, enabled, created_at, updated_at)
                    VALUES (?, ?, 1, ?, ?)
                    """,
                    (chat_id, drop_percent, now, now),
                )
            else:
                conn.execute(
                    """
                    UPDATE ddr5_watches
                    SET drop_percent = ?, enabled = 1, updated_at = ?
                    WHERE chat_id = ?
                    """,
                    (drop_percent, now, chat_id),
                )
                conn.execute(
                    "UPDATE ddr5_items SET last_alerted_price = NULL WHERE chat_id = ?",
                    (chat_id,),
                )
            row = conn.execute(
                "SELECT * FROM ddr5_watches WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        return self._row_to_ddr5_watch(row)

    def disable_ddr5_watch(self, chat_id: int) -> bool:
        now = _utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE ddr5_watches SET enabled = 0, updated_at = ? WHERE chat_id = ?",
                (now, chat_id),
            )
            return cursor.rowcount > 0

    def get_ddr5_watch(self, chat_id: int) -> Ddr5Watch | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM ddr5_watches WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        return self._row_to_ddr5_watch(row) if row is not None else None

    def get_active_ddr5_watches(self) -> list[Ddr5Watch]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ddr5_watches WHERE enabled = 1 ORDER BY chat_id ASC"
            ).fetchall()
        return [self._row_to_ddr5_watch(row) for row in rows]

    def update_ddr5_drop_percent(
        self, chat_id: int, drop_percent: float
    ) -> Ddr5Watch | None:
        now = _utc_now_iso()
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE ddr5_watches
                SET drop_percent = ?, enabled = 1, updated_at = ?
                WHERE chat_id = ?
                """,
                (drop_percent, now, chat_id),
            )
            if cursor.rowcount == 0:
                return None
            conn.execute(
                "UPDATE ddr5_items SET last_alerted_price = NULL WHERE chat_id = ?",
                (chat_id,),
            )
            row = conn.execute(
                "SELECT * FROM ddr5_watches WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        return self._row_to_ddr5_watch(row)

    def upsert_ddr5_scan_item(
        self,
        chat_id: int,
        site: str,
        url: str,
        title: str,
        capacity_gb: int,
        current_price: float,
        drop_percent: float,
    ) -> tuple[TrackedDdr5Ram, bool, PriceEvaluation]:
        """Tarama sonucu bulunan DDR5 RAM'i kaydeder veya fiyat düşüşünü değerlendirir."""
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM ddr5_items WHERE chat_id = ? AND url = ?",
                (chat_id, url),
            ).fetchone()

            if existing is None:
                cursor = conn.execute(
                    """
                    INSERT INTO ddr5_items (
                        chat_id, url, site, title, capacity_gb,
                        initial_price, last_price, lowest_price,
                        last_alerted_price, created_at, last_checked_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)
                    """,
                    (
                        chat_id,
                        url,
                        site,
                        title,
                        capacity_gb,
                        current_price,
                        current_price,
                        current_price,
                        now,
                        now,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM ddr5_items WHERE id = ?", (int(cursor.lastrowid),)
                ).fetchone()
                evaluation = evaluate_price_drop(
                    initial_price=current_price,
                    current_price=current_price,
                    drop_percent=drop_percent,
                    last_alerted_price=None,
                )
                return self._row_to_ddr5_item(row), True, evaluation

            item_id = int(existing["id"])
            initial_price = float(existing["initial_price"])
            last_alerted = (
                float(existing["last_alerted_price"])
                if existing["last_alerted_price"] is not None
                else None
            )
            evaluation = evaluate_price_drop(
                initial_price=initial_price,
                current_price=current_price,
                drop_percent=drop_percent,
                last_alerted_price=last_alerted,
            )
            lowest_price = min(float(existing["lowest_price"]), current_price)
            conn.execute(
                """
                UPDATE ddr5_items
                SET title = ?, capacity_gb = ?, last_price = ?, lowest_price = ?,
                    last_alerted_price = ?, last_checked_at = ?
                WHERE id = ?
                """,
                (
                    title,
                    capacity_gb,
                    current_price,
                    lowest_price,
                    evaluation.new_last_alerted_price,
                    now,
                    item_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM ddr5_items WHERE id = ?", (item_id,)
            ).fetchone()
            return self._row_to_ddr5_item(row), False, evaluation

    def list_ddr5_items(
        self,
        chat_id: int,
        capacity_gb: int | None = None,
        site: str | None = None,
    ) -> list[TrackedDdr5Ram]:
        conditions = ["chat_id = ?"]
        params: list[object] = [chat_id]
        if capacity_gb is not None:
            conditions.append("capacity_gb = ?")
            params.append(capacity_gb)
        if site is not None:
            conditions.append("site = ?")
            params.append(site)

        where_sql = " AND ".join(conditions)
        order_sql = (
            "last_price ASC"
            if (capacity_gb is not None or site is not None)
            else "capacity_gb ASC, last_price ASC"
        )
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM ddr5_items WHERE {where_sql} ORDER BY {order_sql}",
                tuple(params),
            ).fetchall()
        return [self._row_to_ddr5_item(row) for row in rows]

    def get_ddr5_stats(self, chat_id: int) -> dict[str, dict[str, int]]:
        with self._connect() as conn:
            by_site_rows = conn.execute(
                """
                SELECT site, COUNT(*) AS cnt
                FROM ddr5_items
                WHERE chat_id = ?
                GROUP BY site
                """,
                (chat_id,),
            ).fetchall()
            by_cap_rows = conn.execute(
                """
                SELECT capacity_gb, COUNT(*) AS cnt
                FROM ddr5_items
                WHERE chat_id = ?
                GROUP BY capacity_gb
                ORDER BY capacity_gb ASC
                """,
                (chat_id,),
            ).fetchall()
        return {
            "by_site": {str(r["site"]): int(r["cnt"]) for r in by_site_rows},
            "by_capacity": {str(r["capacity_gb"]): int(r["cnt"]) for r in by_cap_rows},
        }

    # --- Bot Meta (GitHub Actions / tek seferlik çalışma durumu) ---

    def get_meta(self, key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM bot_meta WHERE key = ?", (key,)
            ).fetchone()
        return str(row["value"]) if row is not None else None

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bot_meta (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def get_meta_int(self, key: str) -> int | None:
        raw = self.get_meta(key)
        if raw is None:
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    def set_meta_int(self, key: str, value: int) -> None:
        self.set_meta(key, str(value))

    def migrate_ddr5_drop_percent_once(
        self,
        old_default: float,
        new_default: float,
        migration_key: str,
    ) -> list[int]:
        """Tek seferlik olarak eski varsayılan indirim oranını yeni orana günceller."""
        if self.get_meta(migration_key) == "1":
            return []
        now = _utc_now_iso()
        migrated_chats: list[int] = []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT chat_id FROM ddr5_watches WHERE ABS(drop_percent - ?) < 0.01",
                (old_default,),
            ).fetchall()
            for row in rows:
                cid = int(row["chat_id"])
                migrated_chats.append(cid)
                conn.execute(
                    """
                    UPDATE ddr5_watches
                    SET drop_percent = ?, updated_at = ?
                    WHERE chat_id = ?
                    """,
                    (new_default, now, cid),
                )
                conn.execute(
                    "UPDATE ddr5_items SET last_alerted_price = NULL WHERE chat_id = ?",
                    (cid,),
                )
            conn.execute(
                """
                INSERT INTO bot_meta (key, value) VALUES (?, '1')
                ON CONFLICT(key) DO UPDATE SET value = '1'
                """,
                (migration_key,),
            )
        return migrated_chats
