"""Fiyat düşüş mantığı, veritabanı ve bot yardımcıları testleri."""

from pathlib import Path

from fiyat_takip.bot import (
    _parse_percent,
    build_application,
    parse_ddr5_filter_args,
    resolve_site_alias,
)
from fiyat_takip.config import Config
from fiyat_takip.storage import ProductStorage
from fiyat_takip.tracker import (
    calculate_drop_percent,
    calculate_target_price,
    evaluate_price_drop,
    format_price_tr,
)


def test_format_price_tr():
    assert format_price_tr(12345.67) == "12.345,67 TL"
    assert format_price_tr(999.0) == "999,00 TL"
    assert format_price_tr(1000000.5) == "1.000.000,50 TL"


def test_drop_calculation_against_initial_price():
    assert calculate_drop_percent(10000.0, 9000.0) == 10.0
    assert calculate_target_price(10000.0, 10.0) == 9000.0


def test_evaluate_price_drop_lifecycle():
    # 1. Henüz %10 düşmedi (%5 düştü) -> bildirim yok
    ev1 = evaluate_price_drop(
        initial_price=10000.0,
        current_price=9500.0,
        drop_percent=10.0,
        last_alerted_price=None,
    )
    assert ev1.should_notify is False
    assert ev1.new_last_alerted_price is None

    # 2. Tam %10 düştü (9000 TL) -> ilk kez bildirim atılır
    ev2 = evaluate_price_drop(
        initial_price=10000.0,
        current_price=9000.0,
        drop_percent=10.0,
        last_alerted_price=None,
    )
    assert ev2.should_notify is True
    assert ev2.new_last_alerted_price == 9000.0

    # 3. 10 dakika sonra fiyat hala 9000 TL -> tekrar spam atılmaz
    ev3 = evaluate_price_drop(
        initial_price=10000.0,
        current_price=9000.0,
        drop_percent=10.0,
        last_alerted_price=9000.0,
    )
    assert ev3.should_notify is False
    assert ev3.new_last_alerted_price == 9000.0

    # 4. Fiyat daha da düştü (8500 TL) -> tekrar bildirim atılır
    ev4 = evaluate_price_drop(
        initial_price=10000.0,
        current_price=8500.0,
        drop_percent=10.0,
        last_alerted_price=9000.0,
    )
    assert ev4.should_notify is True
    assert ev4.new_last_alerted_price == 8500.0

    # 5. Fiyat tekrar 9500 TL'ye çıktı -> eşik üstü, bildirim hafızası sıfırlanır
    ev5 = evaluate_price_drop(
        initial_price=10000.0,
        current_price=9500.0,
        drop_percent=10.0,
        last_alerted_price=8500.0,
    )
    assert ev5.should_notify is False
    assert ev5.new_last_alerted_price is None

    # 6. Tekrar 8900 TL'ye düştü -> yeniden bildirim atılır
    ev6 = evaluate_price_drop(
        initial_price=10000.0,
        current_price=8900.0,
        drop_percent=10.0,
        last_alerted_price=None,
    )
    assert ev6.should_notify is True
    assert ev6.new_last_alerted_price == 8900.0


def test_storage_crud_and_updates(tmp_path: Path):
    storage = ProductStorage(tmp_path / "test.db")

    prod, created = storage.add_product(
        chat_id=12345,
        url="https://www.vatanbilgisayar.com/test-urun.html",
        site="vatanbilgisayar",
        title="Test Ekran Kartı",
        initial_price=20000.0,
        drop_percent=10.0,
    )
    assert created is True
    assert prod.initial_price == 20000.0
    assert prod.drop_percent == 10.0

    # Aynı linki farklı oranla tekrar ekleme: ilk fiyat korunur, oran güncellenir
    prod2, created2 = storage.add_product(
        chat_id=12345,
        url="https://www.vatanbilgisayar.com/test-urun.html",
        site="vatanbilgisayar",
        title="Test Ekran Kartı",
        initial_price=19500.0,
        drop_percent=15.0,
    )
    assert created2 is False
    assert prod2.id == prod.id
    assert prod2.initial_price == 20000.0
    assert prod2.drop_percent == 15.0

    # Kontrol sonucu kaydetme
    updated = storage.record_check_success(
        product_id=prod.id,
        current_price=16900.0,
        new_last_alerted_price=16900.0,
    )
    assert updated is not None
    assert updated.last_price == 16900.0
    assert updated.lowest_price == 16900.0
    assert updated.last_alerted_price == 16900.0

    # Hata sayacı
    assert storage.record_check_error(prod.id, "Zaman aşımı") == 1
    assert storage.record_check_error(prod.id, "Zaman aşımı") == 2

    # Başlangıç fiyatı sıfırlama
    reset = storage.reset_initial_price(prod.id, 12345, 17500.0)
    assert reset is not None
    assert reset.initial_price == 17500.0
    assert reset.consecutive_errors == 0
    assert reset.last_alerted_price is None

    # Silme
    assert storage.delete_product(prod.id, 12345) is True
    assert storage.list_products(12345) == []


def test_parse_percent():
    assert _parse_percent("10") == 10.0
    assert _parse_percent("%15") == 15.0
    assert _parse_percent("7,5%") == 7.5
    assert _parse_percent("0") is None
    assert _parse_percent("100") is None
    assert _parse_percent("abc") is None


def test_build_application_registers_handlers_and_job(tmp_path: Path):
    cfg = Config(
        telegram_bot_token="123456:TEST_TOKEN_FOR_INIT",
        check_interval_minutes=10,
        db_path=tmp_path / "bot.db",
        allowed_user_ids=frozenset(),
        request_timeout_seconds=20.0,
        request_delay_seconds=1.0,
    )
    app = build_application(cfg)
    assert app.job_queue is not None
    jobs = app.job_queue.get_jobs_by_name("otomatik_fiyat_kontrolu")
    assert len(jobs) == 1

    app_once = build_application(cfg, enable_scheduler=False)
    assert app_once.job_queue.get_jobs_by_name("otomatik_fiyat_kontrolu") == ()


def test_storage_meta_get_set(tmp_path: Path):
    storage = ProductStorage(tmp_path / "meta.db")
    assert storage.get_meta("commands_registered") is None
    assert storage.get_meta_int("last_update_id") is None

    storage.set_meta("commands_registered", "1")
    storage.set_meta_int("last_update_id", 42)
    assert storage.get_meta("commands_registered") == "1"
    assert storage.get_meta_int("last_update_id") == 42

    storage.set_meta_int("last_update_id", 99)
    assert storage.get_meta_int("last_update_id") == 99


def test_run_once_auto_enables_ddr5_and_notifies_on_drop(tmp_path: Path, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    import run_once as run_once_mod
    from fiyat_takip.catalog_scanner import CatalogRamItem, SiteScanResult

    db_path = tmp_path / "actions.db"
    cfg = Config(
        telegram_bot_token="123456:TEST_TOKEN",
        check_interval_minutes=10,
        db_path=db_path,
        allowed_user_ids=frozenset(),
        request_timeout_seconds=10.0,
        request_delay_seconds=0.0,
        default_chat_id=55555,
    )

    prices = [10000.0]

    async def fake_scan(timeout=20.0):
        return [
            SiteScanResult(
                site="akakce",
                items=[
                    CatalogRamItem(
                        site="akakce",
                        url="https://www.akakce.com/ram/test-32gb,1.html",
                        title="Patriot 32 GB (2x16) 6000 MHz DDR5 Ram",
                        capacity_gb=32,
                        price=prices[0],
                    )
                ],
            )
        ]

    sent_messages: list[dict] = []

    class FakeBot:
        async def set_my_commands(self, commands):
            return True

        async def get_updates(self, offset=None, timeout=0):
            return []

        async def send_message(self, **kwargs):
            sent_messages.append(kwargs)
            return None

    class FakeApp:
        def __init__(self, real_app):
            self.bot = FakeBot()
            self.bot_data = real_app.bot_data

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def process_update(self, upd):
            return None

    real_builder = run_once_mod.build_application

    def fake_build(config, *, enable_scheduler=True):
        return FakeApp(real_builder(config, enable_scheduler=enable_scheduler))

    monkeypatch.setattr("fiyat_takip.bot.scan_all_ddr5_rams", fake_scan)
    monkeypatch.setattr(run_once_mod, "build_application", fake_build)
    monkeypatch.setattr(run_once_mod, "_post_init", AsyncMock())

    # 1. Tur: ilk tarama (10.000 TL kaydedilir + ilk kurulum özeti gönderilir)
    s1 = asyncio.run(run_once_mod.run_once(cfg))
    assert s1["ddr5_scanned"] == 1
    assert s1["ddr5_new"] == 1
    assert s1["ddr5_notified"] == 0
    assert len(sent_messages) == 1
    assert "GitHub Actions" in sent_messages[0]["text"]

    # 2. Tur: fiyat %15 düştü (8.500 TL) -> hedef %30 olduğu için henüz bildirim yok
    prices[0] = 8500.0
    s2 = asyncio.run(run_once_mod.run_once(cfg))
    assert s2["ddr5_notified"] == 0
    assert len(sent_messages) == 1

    # 3. Tur: fiyat %31 düştü (6.900 TL) -> indirim bildirimi gider!
    prices[0] = 6900.0
    s3 = asyncio.run(run_once_mod.run_once(cfg))
    assert s3["ddr5_new"] == 0
    assert s3["ddr5_notified"] == 1
    assert len(sent_messages) == 2
    assert "FİYATI DÜŞTÜ" in sent_messages[1]["text"]

    # 4. Tur: fiyat hala 6.900 TL -> tekrar spam atılmaz
    s4 = asyncio.run(run_once_mod.run_once(cfg))
    assert s4["ddr5_notified"] == 0
    assert len(sent_messages) == 2


def test_migrate_ddr5_drop_percent_once(tmp_path: Path):
    storage = ProductStorage(tmp_path / "mig.db")
    storage.enable_ddr5_watch(chat_id=101, drop_percent=10.0)
    storage.enable_ddr5_watch(chat_id=202, drop_percent=20.0)

    migrated = storage.migrate_ddr5_drop_percent_once(10.0, 30.0, "mig_to_30")
    assert migrated == [101]
    assert storage.get_ddr5_watch(101).drop_percent == 30.0
    # Kullanıcının özel ayarladığı %20 dokunulmadan kalır
    assert storage.get_ddr5_watch(202).drop_percent == 20.0

    # İkinci çağrıda tekrar çalışmaz (kullanıcı sonra /ddr5oran 10 yaparsa bozulmaz)
    storage.update_ddr5_drop_percent(101, 10.0)
    assert storage.migrate_ddr5_drop_percent_once(10.0, 30.0, "mig_to_30") == []
    assert storage.get_ddr5_watch(101).drop_percent == 10.0


def test_resolve_site_alias_and_filter_args():
    assert resolve_site_alias("akakçe") == "akakce"
    assert resolve_site_alias("Akakce") == "akakce"
    assert resolve_site_alias("gaming") == "gaminggentr"
    assert resolve_site_alias("gaming.gen.tr") == "gaminggentr"
    assert resolve_site_alias("vatan") == "vatanbilgisayar"
    assert resolve_site_alias("İtopya") == "itopya"
    assert resolve_site_alias("hb") == "hepsiburada"
    assert resolve_site_alias("bilinmeyen") is None

    assert parse_ddr5_filter_args(["akakce", "32"]) == ("akakce", 32, None)
    assert parse_ddr5_filter_args(["32gb", "gaming"]) == ("gaminggentr", 32, None)
    assert parse_ddr5_filter_args(["vatan"]) == ("vatanbilgisayar", None, None)
    assert parse_ddr5_filter_args(["48"]) == (None, 48, None)
    _, _, err = parse_ddr5_filter_args(["64"])
    assert err is not None
    _, _, err2 = parse_ddr5_filter_args(["xyz"])
    assert err2 is not None


def test_storage_site_filtering(tmp_path: Path):
    storage = ProductStorage(tmp_path / "site_filter.db")
    storage.enable_ddr5_watch(10, 30.0)
    storage.upsert_ddr5_scan_item(
        10, "akakce", "https://akakce.com/1", "RAM A 32GB DDR5", 32, 15000.0, 30.0
    )
    storage.upsert_ddr5_scan_item(
        10, "gaminggentr", "https://gaming.gen.tr/1", "RAM B 32GB DDR5", 32, 16000.0, 30.0
    )
    storage.upsert_ddr5_scan_item(
        10, "akakce", "https://akakce.com/2", "RAM C 16GB DDR5", 16, 8000.0, 30.0
    )

    assert len(storage.list_ddr5_items(10, site="akakce")) == 2
    assert len(storage.list_ddr5_items(10, site="akakce", capacity_gb=32)) == 1
    assert len(storage.list_ddr5_items(10, site="gaminggentr")) == 1
    assert len(storage.list_ddr5_items(10, site="vatanbilgisayar")) == 0


def test_run_once_with_retries_recovers_from_transient_timeout(tmp_path: Path, monkeypatch):
    import asyncio
    from telegram.error import TimedOut
    import run_once as run_once_mod

    cfg = Config(
        telegram_bot_token="123456:TEST_TOKEN",
        check_interval_minutes=10,
        db_path=tmp_path / "retry.db",
        allowed_user_ids=frozenset(),
        request_timeout_seconds=10.0,
        request_delay_seconds=0.0,
    )

    calls = {"count": 0}

    async def flaky_run_once(_cfg):
        calls["count"] += 1
        if calls["count"] < 2:
            raise TimedOut("transient")
        return {"ok": 1}

    monkeypatch.setattr(run_once_mod, "run_once", flaky_run_once)
    res = asyncio.run(
        run_once_mod.run_once_with_retries(cfg, max_attempts=3, retry_delay_seconds=0.0)
    )
    assert res == {"ok": 1}
    assert calls["count"] == 2


