"""GitHub Actions için tek seferlik komut işleme ve fiyat tarama betiği.

Her 10 dakikada bir çalışır:
1. Bekleyen Telegram komutlarını (/start, /ekle, /ddr5liste, /ddr5oran vb.) işler.
2. Tüm tekil ürünleri ve aktif DDR5 RAM (16/24/32/48 GB) takiplerini tarar.
3. İlk fiyata göre hedef oranda düşen ürünler için Telegram bildirimi gönderir.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from types import SimpleNamespace

from telegram.constants import ParseMode
from telegram.error import Conflict, NetworkError, TimedOut

from fiyat_takip.bot import (
    DEFAULT_DROP_PERCENT,
    PriceTrackerBot,
    _format_ddr5_scan_summary_html,
    _post_init,
    build_application,
)
from fiyat_takip.config import Config, load_config
from fiyat_takip.price_parser import SITE_DISPLAY_NAMES
from fiyat_takip.storage import ProductStorage

LOGGER = logging.getLogger("fiyat_takip.run_once")


async def run_once(config: Config) -> dict[str, int]:
    """Tek bir tarama ve komut işleme turunu çalıştırır."""
    app = build_application(config, enable_scheduler=False)
    tracker_bot: PriceTrackerBot = app.bot_data["tracker_bot"]
    storage: ProductStorage = app.bot_data["storage"]
    stats = {
        "updates_processed": 0,
        "single_ok": 0,
        "single_notified": 0,
        "single_failed": 0,
        "ddr5_scanned": 0,
        "ddr5_new": 0,
        "ddr5_notified": 0,
    }

    async with app:
        migrated_chats = storage.migrate_ddr5_drop_percent_once(
            old_default=10.0,
            new_default=DEFAULT_DROP_PERCENT,
            migration_key="ddr5_drop_migrated_to_30_v1",
        )
        if migrated_chats:
            LOGGER.info(
                "Mevcut DDR5 takip oranı %%30 olarak güncellendi: %s",
                migrated_chats,
            )

        if storage.get_meta("commands_registered") != "2":
            try:
                await _post_init(app)
                storage.set_meta("commands_registered", "2")
            except Exception:  # noqa: BLE001
                LOGGER.warning("Bot komut menüsü kaydedilemedi, devam ediliyor.")

        # 1. Bekleyen Telegram komutlarını al ve işle
        last_update_id = storage.get_meta_int("last_update_id")
        offset = (last_update_id + 1) if last_update_id is not None else None
        try:
            updates = await app.bot.get_updates(offset=offset, timeout=0)
        except Conflict:
            LOGGER.warning(
                "Telegram Conflict: Bot aynı anda bilgisayarınızda (baslat.bat) "
                "da çalışıyor olabilir! GitHub Actions aktifken yerel botu kapatın. "
                "Fiyat taramasına devam ediliyor..."
            )
            updates = []
        except (TimedOut, NetworkError) as exc:
            LOGGER.warning(
                "Telegram geçici ağ hatası (get_updates atlandı, taramaya devam ediliyor): %s",
                exc,
            )
            updates = []

        for upd in updates:
            try:
                await app.process_update(upd)
            except Exception:  # noqa: BLE001
                LOGGER.exception("Güncelleme #%s işlenirken hata oluştu", upd.update_id)
            finally:
                storage.set_meta_int("last_update_id", upd.update_id)
                stats["updates_processed"] += 1

        if updates:
            try:
                await app.bot.get_updates(
                    offset=updates[-1].update_id + 1, timeout=0
                )
            except (Conflict, TimedOut, NetworkError):
                pass

        # 2. İsteğe bağlı TELEGRAM_CHAT_ID verilmişse ilk çalıştırmada DDR5 takibini otomatik aç
        bot_ctx = SimpleNamespace(bot=app.bot)
        auto_initialized_chat: int | None = None
        if config.default_chat_id is not None:
            if storage.get_ddr5_watch(config.default_chat_id) is None:
                storage.enable_ddr5_watch(
                    config.default_chat_id, DEFAULT_DROP_PERCENT
                )
                auto_initialized_chat = config.default_chat_id
                LOGGER.info(
                    "TELEGRAM_CHAT_ID=%d için DDR5 RAM takibi otomatik açıldı.",
                    config.default_chat_id,
                )

        # 3. Bu turda henüz kontrol edilmemiş tekil ürünleri kontrol et
        pending_products = [
            p
            for p in storage.get_all_products()
            if p.chat_id not in tracker_bot.products_checked_chat_ids
        ]
        if pending_products:
            LOGGER.info("Tekil ürün kontrolü başlıyor (%d ürün).", len(pending_products))
            single_summary = await tracker_bot._check_products(
                products=pending_products,
                context=bot_ctx,
                send_error_alert=True,
            )
            stats["single_ok"] = single_summary["ok"]
            stats["single_notified"] = single_summary["notified"]
            stats["single_failed"] = single_summary["failed"]

        # 4. Bu turda henüz taranmamış aktif DDR5 RAM takiplerini tara
        pending_watches = [
            w
            for w in storage.get_active_ddr5_watches()
            if w.chat_id not in tracker_bot.ddr5_scanned_chat_ids
        ]
        if pending_watches:
            LOGGER.info(
                "DDR5 RAM katalog taraması başlıyor (%d sohbet).", len(pending_watches)
            )
            results, newly_added, notified = (
                await tracker_bot._run_ddr5_scan_for_watches(
                    watches=pending_watches,
                    context=bot_ctx,
                )
            )
            stats["ddr5_scanned"] = sum(len(r.items) for r in results)
            stats["ddr5_new"] = newly_added
            stats["ddr5_notified"] = notified

            for res in results:
                site_name = SITE_DISPLAY_NAMES.get(res.site, res.site)
                if res.bot_protected:
                    LOGGER.info("  - %s: Bot koruması (%s)", site_name, res.error)
                elif res.error:
                    LOGGER.warning("  - %s: Hata (%s)", site_name, res.error)
                else:
                    LOGGER.info("  - %s: %d adet DDR5 RAM bulundu", site_name, len(res.items))

            # TELEGRAM_CHAT_ID ile ilk kez otomatik kurulduysa veya %30 + 12 sayfa
            # güncellemesi tek seferlik uygulandıysa kullanıcıya özet mesaj at
            notify_summary_chats: list[tuple[int, str]] = []
            if auto_initialized_chat is not None:
                notify_summary_chats.append(
                    (auto_initialized_chat, "☁️ <b>GitHub Actions 7/24 Otomatik Takip Başladı!</b>\n\n")
                )
            for cid in migrated_chats:
                if cid != auto_initialized_chat:
                    notify_summary_chats.append(
                        (
                            cid,
                            "⚙️ <b>Ayarlarınız Güncellendi!</b>\n"
                            "• Akakçe taraması <b>12 sayfaya</b> çıkarıldı.\n"
                            "• DDR5 RAM indirim bildirim oranı <b>%30</b> olarak ayarlandı.\n\n",
                        )
                    )

            for target_chat_id, prefix_html in notify_summary_chats:
                watch = storage.get_ddr5_watch(target_chat_id)
                if watch is not None:
                    ddr5_stats = storage.get_ddr5_stats(target_chat_id)
                    summary_html = _format_ddr5_scan_summary_html(
                        scan_results=results,
                        stats=ddr5_stats,
                        drop_percent=watch.drop_percent,
                        newly_added=newly_added,
                        notified=notified,
                    )
                    try:
                        await app.bot.send_message(
                            chat_id=target_chat_id,
                            text=prefix_html + summary_html,
                            parse_mode=ParseMode.HTML,
                        )
                    except Exception:  # noqa: BLE001
                        LOGGER.exception("Güncelleme özeti gönderilemedi.")
        elif not storage.get_active_ddr5_watches() and not storage.get_all_products():
            LOGGER.info(
                "Henüz kayıtlı sohbet yok. Telegram'dan botunuza /start yazın; "
                "bir sonraki turda DDR5 RAM takibi otomatik başlayacaktır."
            )

    LOGGER.info("Tur tamamlandı: %s", stats)
    return stats


async def run_once_with_retries(
    config: Config,
    max_attempts: int = 3,
    retry_delay_seconds: float = 3.0,
) -> dict[str, int] | None:
    """Geçici Telegram ağ/zaman aşımı hatalarında yeniden dener."""
    for attempt in range(1, max_attempts + 1):
        try:
            return await run_once(config)
        except (TimedOut, NetworkError) as exc:
            LOGGER.warning(
                "Geçici Telegram ağ hatası (deneme %d/%d): %s",
                attempt,
                max_attempts,
                exc,
            )
            if attempt < max_attempts:
                await asyncio.sleep(retry_delay_seconds * attempt)
    LOGGER.warning(
        "Telegram API %d denemede de yanıt vermedi; bir sonraki turda tekrar denenecek.",
        max_attempts,
    )
    return None


def main() -> None:
    logging.basicConfig(
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        level=logging.INFO,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    try:
        config = load_config()
    except ValueError as err:
        print(f"[HATA] {err}")
        sys.exit(1)

    asyncio.run(run_once_with_retries(config))


if __name__ == "__main__":
    main()
