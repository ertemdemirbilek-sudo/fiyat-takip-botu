"""Telegram Fiyat Takip Botu ana uygulama modülü."""

from __future__ import annotations

import asyncio
import html
import logging
from typing import Iterable

from telegram import BotCommand, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes

from fiyat_takip.catalog_scanner import (
    TARGET_DDR5_CAPACITIES_GB,
    SiteScanResult,
    scan_all_ddr5_rams,
)
from fiyat_takip.config import Config, load_config
from fiyat_takip.price_parser import (
    SITE_DISPLAY_NAMES,
    BotProtectionError,
    PriceFetchError,
    fetch_product_info,
)
from fiyat_takip.storage import (
    Ddr5Watch,
    ProductStorage,
    TrackedDdr5Ram,
    TrackedProduct,
)
from fiyat_takip.tracker import (
    calculate_drop_percent,
    calculate_target_price,
    evaluate_price_drop,
    format_price_tr,
)

LOGGER = logging.getLogger("fiyat_takip")
DEFAULT_DROP_PERCENT = 30.0
ERROR_ALERT_THRESHOLD = 3

SITE_ALIASES: dict[str, str] = {
    "akakce": "akakce",
    "akakcecom": "akakce",
    "gaming": "gaminggentr",
    "gaminggen": "gaminggentr",
    "gaminggentr": "gaminggentr",
    "vatan": "vatanbilgisayar",
    "vatanbilgisayar": "vatanbilgisayar",
    "vatanbilgisayarcom": "vatanbilgisayar",
    "itopya": "itopya",
    "itopyacom": "itopya",
    "gamegaraj": "gamegaraj",
    "gamegarajcom": "gamegaraj",
    "incehesap": "incehesap",
    "incehesapcom": "incehesap",
    "hepsiburada": "hepsiburada",
    "hb": "hepsiburada",
    "hepsiburadacom": "hepsiburada",
}


def resolve_site_alias(raw: str) -> str | None:
    """Kullanıcının yazdığı site adını/kısaltmasını standart site anahtarına çevirir."""
    tr_map = str.maketrans("çğıİöşüÇĞÖŞÜ", "cgiiosucgosu")
    cleaned = raw.strip().translate(tr_map).lower()
    cleaned = "".join(ch for ch in cleaned if ch.isalnum())
    if not cleaned:
        return None
    if cleaned in SITE_ALIASES:
        return SITE_ALIASES[cleaned]
    for alias, site_key in SITE_ALIASES.items():
        if alias.startswith(cleaned) and len(cleaned) >= 3:
            return site_key
    return None


def parse_ddr5_filter_args(
    args: list[str],
) -> tuple[str | None, int | None, str | None]:
    """Komut argümanlarından (site, kapasite_gb, hata_mesaji) ayrıştırır."""
    site_filter: str | None = None
    capacity_filter: int | None = None

    for arg in args:
        raw_cap = arg.strip().lower().replace("gb", "")
        if raw_cap.isdigit():
            cap = int(raw_cap)
            if cap in TARGET_DDR5_CAPACITIES_GB:
                capacity_filter = cap
                continue
            return (
                None,
                None,
                "⚠️ Geçersiz kapasite. <code>16</code>, <code>24</code>, "
                "<code>32</code> veya <code>48</code> yazabilirsiniz.",
            )

        resolved = resolve_site_alias(arg)
        if resolved is not None:
            site_filter = resolved
            continue

        valid_sites = "<code>akakce</code>, <code>gaming</code>, <code>vatan</code>, <code>itopya</code>, <code>gamegaraj</code>"
        return (
            None,
            None,
            f"⚠️ Bilinmeyen filtre: <b>{html.escape(arg)}</b>\n"
            f"Geçerli siteler: {valid_sites}\n"
            "Geçerli kapasiteler: <code>16</code>, <code>24</code>, <code>32</code>, <code>48</code>",
        )

    return site_filter, capacity_filter, None


def _parse_percent(raw: str) -> float | None:
    cleaned = raw.strip().replace("%", "").replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if not (0.1 <= value <= 99.0):
        return None
    return round(value, 2)


def _format_percent_tr(value: float) -> str:
    if value == int(value):
        return f"%{int(value)}"
    return f"%{value:.1f}".replace(".", ",")


def _is_authorized(update: Update, config: Config) -> bool:
    if not config.allowed_user_ids:
        return True
    user = update.effective_user
    return user is not None and user.id in config.allowed_user_ids


def _build_drop_alert_html(
    product: TrackedProduct,
    current_price: float,
    actual_drop: float,
    target_price: float,
) -> str:
    site_name = SITE_DISPLAY_NAMES.get(product.site, product.site)
    savings = max(0.0, product.initial_price - current_price)
    safe_title = html.escape(product.title)
    safe_url = html.escape(product.url, quote=True)
    return (
        f"📉 <b>FİYAT DÜŞTÜ! ({_format_percent_tr(actual_drop)} indirim)</b>\n\n"
        f"<b>Ürün (#{product.id}):</b> {safe_title}\n"
        f"<b>Site:</b> {html.escape(site_name)}\n"
        f"<b>İlk Fiyat:</b> {format_price_tr(product.initial_price)}\n"
        f"<b>Güncel Fiyat:</b> <b>{format_price_tr(current_price)}</b>\n"
        f"<b>Fark:</b> -{format_price_tr(savings)}\n"
        f"<b>Hedefiniz:</b> {_format_percent_tr(product.drop_percent)} "
        f"({format_price_tr(target_price)} ve altı)\n\n"
        f'🔗 <a href="{safe_url}">Ürün Sayfasına Git</a>'
    )


def _build_ddr5_drop_alert_html(
    item: TrackedDdr5Ram,
    drop_percent_target: float,
    actual_drop: float,
    target_price: float,
) -> str:
    site_name = SITE_DISPLAY_NAMES.get(item.site, item.site)
    savings = max(0.0, item.initial_price - item.last_price)
    safe_title = html.escape(item.title)
    safe_url = html.escape(item.url, quote=True)
    return (
        f"🔥 <b>DDR5 {item.capacity_gb}GB RAM FİYATI DÜŞTÜ! "
        f"({_format_percent_tr(actual_drop)} indirim)</b>\n\n"
        f"<b>Ürün:</b> {safe_title}\n"
        f"<b>Site:</b> {html.escape(site_name)}\n"
        f"<b>Kapasite:</b> {item.capacity_gb} GB DDR5\n"
        f"<b>İlk Fiyat:</b> {format_price_tr(item.initial_price)}\n"
        f"<b>Güncel Fiyat:</b> <b>{format_price_tr(item.last_price)}</b>\n"
        f"<b>Fark:</b> -{format_price_tr(savings)}\n"
        f"<b>Hedefiniz:</b> {_format_percent_tr(drop_percent_target)} "
        f"({format_price_tr(target_price)} ve altı)\n\n"
        f'🔗 <a href="{safe_url}">Ürün Sayfasına Git</a>'
    )


def _format_ddr5_scan_summary_html(
    scan_results: list[SiteScanResult],
    stats: dict[str, dict[str, int]],
    drop_percent: float,
    newly_added: int,
    notified: int,
) -> str:
    site_lines: list[str] = []
    for res in scan_results:
        name = SITE_DISPLAY_NAMES.get(res.site, res.site)
        if res.bot_protected:
            site_lines.append(f"  • ⚠️ {name}: Bot/güvenlik doğrulaması nedeniyle erişilemedi")
        elif res.error and not res.items:
            site_lines.append(f"  • ❌ {name}: {html.escape(res.error[:90])}")
        else:
            site_lines.append(f"  • ✅ {name}: {len(res.items)} adet DDR5 RAM bulundu")

    cap_parts: list[str] = []
    for cap in sorted(TARGET_DDR5_CAPACITIES_GB):
        cnt = stats["by_capacity"].get(str(cap), 0)
        cap_parts.append(f"{cap}GB: <b>{cnt}</b>")
    total_tracked = sum(stats["by_capacity"].values())

    return (
        "🧠 <b>DDR5 RAM Takibi (16/24/32/48 GB)</b>\n\n"
        f"<b>Toplam takip edilen:</b> {total_tracked} adet "
        f"(bu taramada yeni: {newly_added})\n"
        f"<b>Kapasite dağılımı:</b> {' | '.join(cap_parts)}\n"
        f"<b>Bildirim hedefi:</b> İlk fiyata göre {_format_percent_tr(drop_percent)} düşüş\n"
        f"<b>Gönderilen indirim bildirimi:</b> {notified}\n\n"
        "<b>Site Durumları:</b>\n"
        + "\n".join(site_lines)
        + "\n\n<i>Listeyi görmek için <code>/ddr5liste</code> veya "
        "kapasiteye göre <code>/ddr5liste 32</code> yazabilirsiniz.</i>"
    )


def _format_product_card_html(product: TrackedProduct) -> str:
    site_name = SITE_DISPLAY_NAMES.get(product.site, product.site)
    drop = calculate_drop_percent(product.initial_price, product.last_price)
    target = calculate_target_price(product.initial_price, product.drop_percent)
    safe_title = html.escape(product.title)
    safe_url = html.escape(product.url, quote=True)

    if drop > 0.05:
        change_text = f"📉 {_format_percent_tr(drop)} düştü"
    elif drop < -0.05:
        change_text = f"📈 {_format_percent_tr(abs(drop))} arttı"
    else:
        change_text = "➖ Değişmedi"

    lines = [
        f"<b>#{product.id}</b> [{html.escape(site_name)}] "
        f'<a href="{safe_url}">{safe_title}</a>',
        f"  • İlk: {format_price_tr(product.initial_price)} | "
        f"Güncel: <b>{format_price_tr(product.last_price)}</b> ({change_text})",
        f"  • Hedef: {_format_percent_tr(product.drop_percent)} düşüş "
        f"({format_price_tr(target)} ve altı)",
    ]
    if product.consecutive_errors > 0 and product.last_error:
        lines.append(
            f"  • ⚠️ Son kontrol hatası ({product.consecutive_errors}x): "
            f"{html.escape(product.last_error[:120])}"
        )
    return "\n".join(lines)


def _chunk_messages(blocks: Iterable[str], max_len: int = 3800) -> list[str]:
    chunks: list[str] = []
    current = ""
    for block in blocks:
        candidate = f"{current}\n\n{block}" if current else block
        if len(candidate) > max_len and current:
            chunks.append(current)
            current = block
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


class PriceTrackerBot:
    """Telegram komutları ve periyodik fiyat kontrol işleyici sınıfı."""

    def __init__(self, config: Config, storage: ProductStorage) -> None:
        self.config = config
        self.storage = storage
        self._check_lock = asyncio.Lock()
        self.ddr5_scanned_chat_ids: set[int] = set()
        self.products_checked_chat_ids: set[int] = set()

    async def _reject_if_unauthorized(self, update: Update) -> bool:
        if _is_authorized(update, self.config):
            return False
        if update.effective_message:
            await update.effective_message.reply_text(
                "⛔ Bu botu kullanma yetkiniz bulunmuyor."
            )
        return True

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        chat_id = update.effective_chat.id
        sites = ", ".join(SITE_DISPLAY_NAMES.values())
        text = (
            "👋 <b>Fiyat Takip Botuna Hoş Geldiniz!</b>\n\n"
            f"<b>Desteklenen siteler:</b> {sites}\n"
            f"<b>Otomatik kontrol:</b> Her {self.config.check_interval_minutes} dakikada bir\n"
            "<b>İndirim hesabı:</b> Ürünü ilk eklediğiniz fiyata göre\n\n"
            "🧠 <b>DDR5 RAM (16/24/32/48 GB)</b> otomatik takibi sizin için tanımlı.\n"
            "Tekil ürün eklemek için: <code>/ekle &lt;link&gt; 10</code>\n"
            "Tüm komutlar için: /yardim"
        )
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)

        # İlk kez başlatıldığında DDR5 16/24/32/48 GB RAM takibini otomatik aç ve tara
        if self.storage.get_ddr5_watch(chat_id) is None:
            watch = self.storage.enable_ddr5_watch(chat_id, DEFAULT_DROP_PERCENT)
            status_msg = await update.effective_message.reply_text(
                "🔍 DDR5 (16/24/32/48 GB) RAM'ler ilk kez taranıp takibe alınıyor..."
            )
            results, newly_added, notified = await self._run_ddr5_scan_for_watches(
                watches=[watch], context=context
            )
            stats = self.storage.get_ddr5_stats(chat_id)
            await status_msg.edit_text(
                _format_ddr5_scan_summary_html(
                    scan_results=results,
                    stats=stats,
                    drop_percent=watch.drop_percent,
                    newly_added=newly_added,
                    notified=notified,
                ),
                parse_mode=ParseMode.HTML,
            )

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        sites = ", ".join(SITE_DISPLAY_NAMES.values())
        text = (
            "📘 <b>Komut Listesi</b>\n\n"
            "<b>🧠 DDR5 RAM (16/24/32/48 GB) Otomatik Takibi:</b>\n"
            "• <code>/ddr5 [yüzde]</code> — DDR5 RAM taramasını açar ve hemen tarar (ör. <code>/ddr5 30</code>).\n"
            "• <code>/ddr5liste [site] [16|24|32|48]</code> — Takip edilen DDR5 RAM'leri gösterir.\n"
            "  Örnekler: <code>/ddr5liste 32</code> · <code>/ddr5liste akakce</code> · <code>/ddr5liste akakce 32</code>\n"
            "• <code>/site [site_adı] [kapasite]</code> — Siteye göre hızlı sorgulama yapar.\n"
            "  Örnekler: <code>/site</code> · <code>/site akakce</code> · <code>/site gaming 32</code>\n"
            "• <code>/ddr5oran &lt;yüzde&gt;</code> — DDR5 RAM bildirim yüzdesini değiştirir (ör. <code>/ddr5oran 20</code>).\n"
            "• <code>/ddr5kapat</code> — Otomatik DDR5 RAM takibini durdurur.\n\n"
            "<b>🔗 Tekil Ürün Takibi:</b>\n"
            "• <code>/ekle &lt;link&gt; &lt;yüzde&gt;</code> — Tekil ürün ekler.\n"
            "• <code>/liste [site]</code> — Tekil eklediğiniz ürünleri (veya tek bir siteyi) listeler.\n"
            "• <code>/oran &lt;id&gt; &lt;yüzde&gt;</code> — Tekil ürün indirim oranını değiştirir.\n"
            "• <code>/sifirla &lt;id&gt;</code> — Güncel fiyatı yeni başlangıç fiyatı yapar.\n"
            "• <code>/sil &lt;id&gt;</code> — Tekil ürünü takipten çıkarır.\n\n"
            "<b>⚙️ Genel:</b>\n"
            "• <code>/kontrol</code> — Tüm tekil ürünleri ve DDR5 RAM'leri hemen kontrol eder.\n"
            "• <code>/id</code> — Telegram kullanıcı ID'nizi gösterir.\n\n"
            f"<b>Siteler:</b> {sites}"
        )
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)

    async def cmd_id(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        user = update.effective_user
        chat = update.effective_chat
        await update.effective_message.reply_text(
            f"🆔 Kullanıcı ID: <code>{user.id if user else '-'}</code>\n"
            f"💬 Sohbet ID: <code>{chat.id if chat else '-'}</code>",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_add(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        chat_id = update.effective_chat.id

        if not context.args:
            await msg.reply_text(
                "Lütfen ürün linkini ve düşüş yüzdesini yazın.\n"
                "Örnek: <code>/ekle https://www.vatanbilgisayar.com/... 10</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        raw_url = context.args[0]
        used_default_percent = False
        if len(context.args) >= 2:
            drop_percent = _parse_percent(context.args[1])
            if drop_percent is None:
                await msg.reply_text(
                    "⚠️ Geçersiz indirim yüzdesi. 0,1 ile 99 arasında bir sayı girin.\n"
                    "Örnek: <code>/ekle &lt;link&gt; 10</code>",
                    parse_mode=ParseMode.HTML,
                )
                return
        else:
            drop_percent = DEFAULT_DROP_PERCENT
            used_default_percent = True

        status_msg = await msg.reply_text("🔍 Ürün sayfası kontrol ediliyor, lütfen bekleyin...")

        try:
            info = await fetch_product_info(
                raw_url, timeout=self.config.request_timeout_seconds
            )
        except PriceFetchError as exc:
            await status_msg.edit_text(f"❌ Ürün eklenemedi:\n{exc}")
            return
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("Ürün eklenirken beklenmeyen hata")
            await status_msg.edit_text(f"❌ Beklenmeyen bir hata oluştu: {exc}")
            return

        product, created = self.storage.add_product(
            chat_id=chat_id,
            url=info.url,
            site=info.site,
            title=info.title,
            initial_price=info.price,
            drop_percent=drop_percent,
        )
        site_name = SITE_DISPLAY_NAMES.get(product.site, product.site)
        target_price = calculate_target_price(product.initial_price, product.drop_percent)
        safe_title = html.escape(product.title)

        header = (
            "✅ <b>Ürün takibe alındı!</b>"
            if created
            else "♻️ <b>Bu ürün zaten listenizdeydi, indirim oranı güncellendi!</b>"
        )
        default_note = (
            f"\n<i>(Yüzde belirtmediğiniz için varsayılan {_format_percent_tr(DEFAULT_DROP_PERCENT)} seçildi; "
            f"değiştirmek için <code>/oran {product.id} 15</code> yazabilirsiniz.)</i>"
            if used_default_percent
            else ""
        )
        stock_note = (
            "\n⚠️ <i>Not: Ürün şu an stokta görünmüyor olabilir.</i>"
            if info.in_stock is False
            else ""
        )

        await status_msg.edit_text(
            f"{header}\n\n"
            f"<b>ID:</b> #{product.id}\n"
            f"<b>Site:</b> {html.escape(site_name)}\n"
            f"<b>Ürün:</b> {safe_title}\n"
            f"<b>Başlangıç Fiyatı:</b> {format_price_tr(product.initial_price)}\n"
            f"<b>Bildirim Oranı:</b> {_format_percent_tr(product.drop_percent)} düşüş\n"
            f"<b>Hedef Fiyat:</b> {format_price_tr(target_price)} ve altı\n"
            f"<b>Kontrol Sıklığı:</b> Her {self.config.check_interval_minutes} dakikada bir"
            f"{default_note}{stock_note}",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_list(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        site_filter: str | None = None
        if context.args:
            site_filter = resolve_site_alias(context.args[0])
            if site_filter is None:
                await msg.reply_text(
                    "⚠️ Bilinmeyen site adı. Örnek: <code>/liste akakce</code>, "
                    "<code>/liste gaming</code>, <code>/liste vatan</code>, <code>/liste itopya</code>",
                    parse_mode=ParseMode.HTML,
                )
                return

        products = self.storage.list_products(
            update.effective_chat.id, site=site_filter
        )
        if not products:
            if site_filter is not None:
                sname = SITE_DISPLAY_NAMES.get(site_filter, site_filter)
                await msg.reply_text(
                    f"📭 <b>{html.escape(sname)}</b> için tekil takip edilen ürün yok.\n"
                    f"DDR5 RAM listesi için: <code>/site {site_filter}</code>",
                    parse_mode=ParseMode.HTML,
                )
                return
            await msg.reply_text(
                "📭 Henüz tekil takip edilen ürün yok.\n"
                "Eklemek için: <code>/ekle &lt;link&gt; 30</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        title_suffix = (
            f" — {SITE_DISPLAY_NAMES.get(site_filter, site_filter)}"
            if site_filter is not None
            else ""
        )
        header = f"📋 <b>Takip Edilen Ürünler{html.escape(title_suffix)} ({len(products)} adet)</b>"
        blocks = [header] + [_format_product_card_html(p) for p in products]
        for chunk in _chunk_messages(blocks):
            await msg.reply_text(
                chunk,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )

    async def cmd_delete(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        if not context.args or not context.args[0].lstrip("#").isdigit():
            await msg.reply_text(
                "Silmek istediğiniz ürünün numarasını yazın.\n"
                "Örnek: <code>/sil 1</code> (Numaraları /liste ile görebilirsiniz.)",
                parse_mode=ParseMode.HTML,
            )
            return

        product_id = int(context.args[0].lstrip("#"))
        deleted = self.storage.delete_product(product_id, update.effective_chat.id)
        if deleted:
            await msg.reply_text(f"🗑️ #{product_id} numaralı ürün takipten çıkarıldı.")
        else:
            await msg.reply_text(f"⚠️ #{product_id} numaralı ürün listenizde bulunamadı.")

    async def cmd_set_percent(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        if len(context.args) < 2 or not context.args[0].lstrip("#").isdigit():
            await msg.reply_text(
                "Kullanım: <code>/oran &lt;id&gt; &lt;yüzde&gt;</code>\n"
                "Örnek: <code>/oran 1 15</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        product_id = int(context.args[0].lstrip("#"))
        new_percent = _parse_percent(context.args[1])
        if new_percent is None:
            await msg.reply_text("⚠️ Yüzde 0,1 ile 99 arasında olmalıdır.")
            return

        updated = self.storage.update_drop_percent(
            product_id, update.effective_chat.id, new_percent
        )
        if updated is None:
            await msg.reply_text(f"⚠️ #{product_id} numaralı ürün listenizde bulunamadı.")
            return

        target = calculate_target_price(updated.initial_price, updated.drop_percent)
        await msg.reply_text(
            f"✅ <b>#{updated.id}</b> ürününün hedef oranı güncellendi:\n"
            f"• Yeni oran: {_format_percent_tr(updated.drop_percent)}\n"
            f"• Başlangıç fiyatı: {format_price_tr(updated.initial_price)}\n"
            f"• Yeni hedef fiyat: {format_price_tr(target)} ve altı",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_reset_initial(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        if not context.args or not context.args[0].lstrip("#").isdigit():
            await msg.reply_text(
                "Kullanım: <code>/sifirla &lt;id&gt;</code>\n"
                "Güncel fiyatı yeni başlangıç fiyatı olarak kaydeder.",
                parse_mode=ParseMode.HTML,
            )
            return

        product_id = int(context.args[0].lstrip("#"))
        product = self.storage.get_product(product_id, update.effective_chat.id)
        if product is None:
            await msg.reply_text(f"⚠️ #{product_id} numaralı ürün listenizde bulunamadı.")
            return

        status_msg = await msg.reply_text("🔍 Güncel fiyat okunuyor...")
        try:
            info = await fetch_product_info(
                product.url, timeout=self.config.request_timeout_seconds
            )
        except PriceFetchError as exc:
            await status_msg.edit_text(f"❌ Güncel fiyat okunamadı:\n{exc}")
            return

        updated = self.storage.reset_initial_price(
            product.id, update.effective_chat.id, info.price
        )
        if updated is None:
            await status_msg.edit_text("⚠️ Ürün güncellenemedi.")
            return

        target = calculate_target_price(updated.initial_price, updated.drop_percent)
        await status_msg.edit_text(
            f"🔄 <b>#{updated.id}</b> için başlangıç fiyatı güncellendi!\n"
            f"• Yeni başlangıç fiyatı: {format_price_tr(updated.initial_price)}\n"
            f"• Hedef ({_format_percent_tr(updated.drop_percent)}): "
            f"{format_price_tr(target)} ve altı",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_ddr5(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        chat_id = update.effective_chat.id

        if context.args:
            drop_percent = _parse_percent(context.args[0])
            if drop_percent is None:
                await msg.reply_text(
                    "⚠️ Geçersiz yüzde. Örnek: <code>/ddr5 10</code>",
                    parse_mode=ParseMode.HTML,
                )
                return
        else:
            existing = self.storage.get_ddr5_watch(chat_id)
            drop_percent = existing.drop_percent if existing else DEFAULT_DROP_PERCENT

        watch = self.storage.enable_ddr5_watch(chat_id, drop_percent)
        status_msg = await msg.reply_text(
            "🔍 Sitelerdeki DDR5 (16/24/32/48 GB) RAM'ler taranıyor, lütfen bekleyin..."
        )
        results, newly_added, notified = await self._run_ddr5_scan_for_watches(
            watches=[watch], context=context
        )
        stats = self.storage.get_ddr5_stats(chat_id)
        await status_msg.edit_text(
            _format_ddr5_scan_summary_html(
                scan_results=results,
                stats=stats,
                drop_percent=watch.drop_percent,
                newly_added=newly_added,
                notified=notified,
            ),
            parse_mode=ParseMode.HTML,
        )

    async def cmd_ddr5_list(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        chat_id = update.effective_chat.id
        watch = self.storage.get_ddr5_watch(chat_id)

        site_filter, capacity_filter, err_msg = parse_ddr5_filter_args(
            list(context.args)
        )
        if err_msg is not None:
            await msg.reply_text(err_msg, parse_mode=ParseMode.HTML)
            return

        items = self.storage.list_ddr5_items(
            chat_id, capacity_gb=capacity_filter, site=site_filter
        )
        if not items:
            if site_filter is not None or capacity_filter is not None:
                parts = []
                if site_filter is not None:
                    parts.append(SITE_DISPLAY_NAMES.get(site_filter, site_filter))
                if capacity_filter is not None:
                    parts.append(f"{capacity_filter} GB")
                await msg.reply_text(
                    f"📭 <b>{html.escape(' / '.join(parts))}</b> için kayıtlı DDR5 RAM bulunamadı.",
                    parse_mode=ParseMode.HTML,
                )
                return
            await msg.reply_text(
                "📭 Henüz kayıtlı DDR5 RAM bulunmuyor. Başlatmak için <code>/ddr5 30</code> yazın.",
                parse_mode=ParseMode.HTML,
            )
            return

        status_text = (
            f"Aktif (Hedef: {_format_percent_tr(watch.drop_percent)} düşüş)"
            if watch and watch.enabled
            else "Duraklatıldı (/ddr5 ile açabilirsiniz)"
        )

        if capacity_filter is None and site_filter is None:
            stats = self.storage.get_ddr5_stats(chat_id)
            cap_summary = " | ".join(
                f"{cap}GB: <b>{stats['by_capacity'].get(str(cap), 0)}</b>"
                for cap in sorted(TARGET_DDR5_CAPACITIES_GB)
            )
            site_summary = " | ".join(
                f"{SITE_DISPLAY_NAMES.get(site, site)}: <b>{cnt}</b>"
                for site, cnt in stats["by_site"].items()
            )
            lines = [
                f"🧠 <b>Takip Edilen DDR5 RAM Özeti ({len(items)} adet)</b>",
                f"<b>Durum:</b> {status_text}",
                f"<b>Kapasiteler:</b> {cap_summary}",
                f"<b>Siteler:</b> {site_summary}",
                "",
                "<b>Her kapasitedeki en uygun 5 model:</b>",
            ]
            for cap in sorted(TARGET_DDR5_CAPACITIES_GB):
                cap_items = [i for i in items if i.capacity_gb == cap][:5]
                if not cap_items:
                    continue
                lines.append(f"\n<b>— {cap} GB DDR5 —</b>")
                for item in cap_items:
                    sname = SITE_DISPLAY_NAMES.get(item.site, item.site)
                    drop = calculate_drop_percent(item.initial_price, item.last_price)
                    drop_tag = (
                        f" (📉 {_format_percent_tr(drop)})" if drop > 0.05 else ""
                    )
                    lines.append(
                        f'• [{html.escape(sname)}] <a href="{html.escape(item.url, quote=True)}">'
                        f"{html.escape(item.title[:65])}</a> — "
                        f"<b>{format_price_tr(item.last_price)}</b>{drop_tag}"
                    )
            lines.append(
                "\n<i>Kapasiteye veya siteye göre filtrelemek için: "
                "<code>/ddr5liste 32</code>, <code>/site akakce</code>, "
                "<code>/site akakce 32</code>, <code>/site gaming</code></i>"
            )
            for chunk in _chunk_messages(["\n".join(lines)]):
                await msg.reply_text(
                    chunk, parse_mode=ParseMode.HTML, disable_web_page_preview=True
                )
            return

        # Site ve/veya kapasite filtrelendiyse en ucuzdan pahalıya listele
        title_parts: list[str] = []
        if site_filter is not None:
            title_parts.append(SITE_DISPLAY_NAMES.get(site_filter, site_filter))
        if capacity_filter is not None:
            title_parts.append(f"{capacity_filter} GB")
        filter_label = " · ".join(title_parts)

        header = (
            f"🧠 <b>{html.escape(filter_label)} DDR5 RAM Listesi ({len(items)} adet)</b>\n"
            f"<b>Durum:</b> {status_text}"
        )
        blocks = [header]
        for idx, item in enumerate(items[:40], start=1):
            sname = SITE_DISPLAY_NAMES.get(item.site, item.site)
            drop = calculate_drop_percent(item.initial_price, item.last_price)
            change = (
                f"📉 {_format_percent_tr(drop)}"
                if drop > 0.05
                else (f"📈 {_format_percent_tr(abs(drop))}" if drop < -0.05 else "➖")
            )
            cap_badge = f" [{item.capacity_gb}GB]" if capacity_filter is None else ""
            site_badge = f" [{html.escape(sname)}]" if site_filter is None else ""
            blocks.append(
                f"<b>{idx}.</b>{site_badge}{cap_badge} "
                f'<a href="{html.escape(item.url, quote=True)}">{html.escape(item.title)}</a>\n'
                f"   İlk: {format_price_tr(item.initial_price)} | "
                f"Güncel: <b>{format_price_tr(item.last_price)}</b> ({change})"
            )
        if len(items) > 40:
            blocks.append(
                f"<i>... ve {len(items) - 40} ürün daha takip ediliyor. "
                "Daraltmak için kapasite ekleyin (ör. <code>/site akakce 32</code>).</i>"
            )

        for chunk in _chunk_messages(blocks):
            await msg.reply_text(
                chunk, parse_mode=ParseMode.HTML, disable_web_page_preview=True
            )

    async def cmd_site(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Siteye göre hızlı sorgulama: /site, /site akakce, /site akakce 32."""
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        chat_id = update.effective_chat.id

        if not context.args:
            ddr5_stats = self.storage.get_ddr5_stats(chat_id)
            single_products = self.storage.list_products(chat_id)
            single_by_site: dict[str, int] = {}
            for prod in single_products:
                single_by_site[prod.site] = single_by_site.get(prod.site, 0) + 1

            lines = ["🏪 <b>Siteye Göre Takip Özeti</b>\n"]
            for site_key, display_name in SITE_DISPLAY_NAMES.items():
                ddr5_cnt = ddr5_stats["by_site"].get(site_key, 0)
                single_cnt = single_by_site.get(site_key, 0)
                if ddr5_cnt > 0 or single_cnt > 0:
                    lines.append(
                        f"• <b>{html.escape(display_name)}</b>: "
                        f"{ddr5_cnt} DDR5 RAM, {single_cnt} tekil ürün → "
                        f"<code>/site {site_key}</code>"
                    )
                else:
                    lines.append(
                        f"• {html.escape(display_name)}: 0 ürün"
                    )
            lines.append(
                "\n<b>Kullanım örnekleri:</b>\n"
                "• <code>/site akakce</code> — Akakçe'deki tüm DDR5 RAM'ler\n"
                "• <code>/site akakce 32</code> — Akakçe'deki 32 GB DDR5 RAM'ler\n"
                "• <code>/site gaming</code> — Gaming.Gen.TR'deki DDR5 RAM'ler\n"
                "• <code>/site gaming 16</code> — Gaming.Gen.TR'deki 16 GB DDR5 RAM'ler"
            )
            await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
            return

        # Argüman varsa doğrudan DDR5 + tekil site sorgusunu çalıştır
        site_filter, capacity_filter, err_msg = parse_ddr5_filter_args(
            list(context.args)
        )
        if err_msg is not None:
            await msg.reply_text(err_msg, parse_mode=ParseMode.HTML)
            return

        if site_filter is None:
            await msg.reply_text(
                "Lütfen bir site adı belirtin. Örnek: <code>/site akakce 32</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        # Önce DDR5 RAM listesini göster
        await self.cmd_ddr5_list(update, context)

        # Kapasite filtresi yoksa o siteye ait tekil eklenmiş ürünleri de göster
        if capacity_filter is None:
            single_items = self.storage.list_products(chat_id, site=site_filter)
            if single_items:
                sname = SITE_DISPLAY_NAMES.get(site_filter, site_filter)
                header = f"🔗 <b>{html.escape(sname)} Tekil Ürünler ({len(single_items)} adet)</b>"
                blocks = [header] + [_format_product_card_html(p) for p in single_items]
                for chunk in _chunk_messages(blocks):
                    await msg.reply_text(
                        chunk, parse_mode=ParseMode.HTML, disable_web_page_preview=True
                    )

    async def cmd_ddr5_percent(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        if not context.args:
            await msg.reply_text(
                "Kullanım: <code>/ddr5oran &lt;yüzde&gt;</code>\n"
                "Örnek: <code>/ddr5oran 15</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        new_percent = _parse_percent(context.args[0])
        if new_percent is None:
            await msg.reply_text("⚠️ Yüzde 0,1 ile 99 arasında olmalıdır.")
            return

        watch = self.storage.update_ddr5_drop_percent(
            update.effective_chat.id, new_percent
        )
        if watch is None:
            watch = self.storage.enable_ddr5_watch(update.effective_chat.id, new_percent)

        await msg.reply_text(
            f"✅ DDR5 (16/24/32/48 GB) RAM bildirim oranı "
            f"<b>{_format_percent_tr(watch.drop_percent)}</b> olarak güncellendi.\n"
            "İlk fiyata göre bu oranda düşen RAM olduğunda bildirim alacaksınız.",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_ddr5_off(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if await self._reject_if_unauthorized(update):
            return
        disabled = self.storage.disable_ddr5_watch(update.effective_chat.id)
        if disabled:
            await update.effective_message.reply_text(
                "⏸️ Otomatik DDR5 RAM takibi durduruldu. "
                "İstediğiniz zaman /ddr5 yazarak yeniden açabilirsiniz."
            )
        else:
            await update.effective_message.reply_text(
                "ℹ️ DDR5 RAM takibi zaten aktif değil."
            )

    async def cmd_check_now(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        if await self._reject_if_unauthorized(update):
            return
        msg = update.effective_message
        chat_id = update.effective_chat.id
        products = self.storage.list_products(chat_id)
        watch = self.storage.get_ddr5_watch(chat_id)
        has_ddr5 = watch is not None and watch.enabled

        if not products and not has_ddr5:
            await msg.reply_text(
                "📭 Kontrol edilecek ürün yok. "
                "<code>/ddr5 10</code> veya <code>/ekle &lt;link&gt; 10</code> ile başlayabilirsiniz.",
                parse_mode=ParseMode.HTML,
            )
            return

        status_msg = await msg.reply_text("🔄 Kontrol başlatıldı, lütfen bekleyin...")
        lines: list[str] = ["✅ <b>Kontrol tamamlandı!</b>"]

        if products:
            summary = await self._check_products(
                products=products,
                context=context,
                send_error_alert=False,
            )
            self.products_checked_chat_ids.add(chat_id)
            lines.append(
                f"• <b>Tekil ürünler:</b> {summary['ok']} başarılı, "
                f"{summary['notified']} bildirim, {summary['failed']} hata"
            )

        if has_ddr5 and watch is not None:
            results, newly_added, ddr5_notified = await self._run_ddr5_scan_for_watches(
                watches=[watch], context=context
            )
            total_found = sum(len(r.items) for r in results)
            protected = [
                SITE_DISPLAY_NAMES.get(r.site, r.site)
                for r in results
                if r.bot_protected
            ]
            prot_note = (
                f" (bot koruması: {', '.join(protected)})" if protected else ""
            )
            lines.append(
                f"• <b>DDR5 RAM'ler:</b> {total_found} tarandı, "
                f"{newly_added} yeni, {ddr5_notified} indirim bildirimi{prot_note}"
            )

        await status_msg.edit_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def scheduled_price_check(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Her 10 dakikada bir çalışan otomatik fiyat kontrol görevi."""
        if self._check_lock.locked():
            LOGGER.info("Önceki kontrol henüz bitmediği için bu tur atlandı.")
            return

        products = self.storage.get_all_products()
        ddr5_watches = self.storage.get_active_ddr5_watches()
        if not products and not ddr5_watches:
            return

        if products:
            LOGGER.info("Otomatik tekil kontrol başladı (%d ürün).", len(products))
            summary = await self._check_products(
                products=products,
                context=context,
                send_error_alert=True,
            )
            LOGGER.info(
                "Tekil kontrol bitti: ok=%d notified=%d failed=%d",
                summary["ok"],
                summary["notified"],
                summary["failed"],
            )

        if ddr5_watches:
            LOGGER.info("Otomatik DDR5 RAM taraması başladı (%d sohbet).", len(ddr5_watches))
            results, newly_added, notified = await self._run_ddr5_scan_for_watches(
                watches=ddr5_watches, context=context
            )
            total_found = sum(len(r.items) for r in results)
            LOGGER.info(
                "DDR5 RAM taraması bitti: taranan=%d yeni=%d bildirim=%d",
                total_found,
                newly_added,
                notified,
            )

    async def _run_ddr5_scan_for_watches(
        self,
        watches: list[Ddr5Watch],
        context: ContextTypes.DEFAULT_TYPE,
    ) -> tuple[list[SiteScanResult], int, int]:
        """4 siteyi tek seferde tarar ve aktif DDR5 takipçilerine bildirim gönderir."""
        newly_added = 0
        notified = 0
        async with self._check_lock:
            scan_results = await scan_all_ddr5_rams(
                timeout=self.config.request_timeout_seconds
            )
            all_items = [item for res in scan_results for item in res.items]

            for watch in watches:
                self.ddr5_scanned_chat_ids.add(watch.chat_id)
                for item in all_items:
                    saved, is_new, evaluation = self.storage.upsert_ddr5_scan_item(
                        chat_id=watch.chat_id,
                        site=item.site,
                        url=item.url,
                        title=item.title,
                        capacity_gb=item.capacity_gb,
                        current_price=item.price,
                        drop_percent=watch.drop_percent,
                    )
                    if is_new:
                        newly_added += 1
                    if evaluation.should_notify:
                        notified += 1
                        alert_html = _build_ddr5_drop_alert_html(
                            item=saved,
                            drop_percent_target=watch.drop_percent,
                            actual_drop=evaluation.drop_percent_actual,
                            target_price=evaluation.target_price,
                        )
                        try:
                            await context.bot.send_message(
                                chat_id=watch.chat_id,
                                text=alert_html,
                                parse_mode=ParseMode.HTML,
                                disable_web_page_preview=False,
                            )
                        except Exception:  # noqa: BLE001
                            LOGGER.exception("DDR5 indirim bildirimi gönderilemedi.")

        return scan_results, newly_added, notified

    async def _check_products(
        self,
        products: list[TrackedProduct],
        context: ContextTypes.DEFAULT_TYPE,
        send_error_alert: bool,
    ) -> dict[str, int]:
        stats = {"ok": 0, "notified": 0, "failed": 0}
        async with self._check_lock:
            for idx, product in enumerate(products):
                if idx > 0 and self.config.request_delay_seconds > 0:
                    await asyncio.sleep(self.config.request_delay_seconds)

                try:
                    info = await fetch_product_info(
                        product.url, timeout=self.config.request_timeout_seconds
                    )
                except PriceFetchError as exc:
                    stats["failed"] += 1
                    err_count = self.storage.record_check_error(product.id, str(exc))
                    LOGGER.warning(
                        "Ürün #%d (%s) okunamadı (%dx): %s",
                        product.id,
                        product.site,
                        err_count,
                        exc,
                    )
                    if send_error_alert and err_count == ERROR_ALERT_THRESHOLD:
                        hint = (
                            "\n<i>Bu site zaman zaman bot koruması uygulayabiliyor.</i>"
                            if isinstance(exc, BotProtectionError)
                            else ""
                        )
                        try:
                            await context.bot.send_message(
                                chat_id=product.chat_id,
                                text=(
                                    f"⚠️ <b>#{product.id}</b> numaralı ürün son "
                                    f"{ERROR_ALERT_THRESHOLD} kontrolde okunamadı.\n"
                                    f"<b>Ürün:</b> {html.escape(product.title)}\n"
                                    f"<b>Sebep:</b> {html.escape(str(exc))}{hint}\n"
                                    "Bot arkaplanda denemeye devam edecektir."
                                ),
                                parse_mode=ParseMode.HTML,
                            )
                        except Exception:  # noqa: BLE001
                            LOGGER.exception("Hata bildirimi gönderilemedi.")
                    continue
                except Exception as exc:  # noqa: BLE001
                    stats["failed"] += 1
                    self.storage.record_check_error(product.id, str(exc))
                    LOGGER.exception("Ürün #%d kontrolünde beklenmeyen hata", product.id)
                    continue

                stats["ok"] += 1
                evaluation = evaluate_price_drop(
                    initial_price=product.initial_price,
                    current_price=info.price,
                    drop_percent=product.drop_percent,
                    last_alerted_price=product.last_alerted_price,
                )
                updated = self.storage.record_check_success(
                    product_id=product.id,
                    current_price=info.price,
                    new_last_alerted_price=evaluation.new_last_alerted_price,
                    title=info.title,
                )

                if evaluation.should_notify and updated is not None:
                    stats["notified"] += 1
                    alert_html = _build_drop_alert_html(
                        product=updated,
                        current_price=info.price,
                        actual_drop=evaluation.drop_percent_actual,
                        target_price=evaluation.target_price,
                    )
                    try:
                        await context.bot.send_message(
                            chat_id=updated.chat_id,
                            text=alert_html,
                            parse_mode=ParseMode.HTML,
                            disable_web_page_preview=False,
                        )
                    except Exception:  # noqa: BLE001
                        LOGGER.exception("Fiyat düşüş bildirimi gönderilemedi.")

        return stats


async def _post_init(application: Application) -> None:
    commands = [
        BotCommand("basla", "Botu başlat ve DDR5 RAM takibini kur"),
        BotCommand("site", "Siteye göre sorgula: /site akakce 32"),
        BotCommand("ddr5", "DDR5 (16/24/32/48 GB) RAM takibini aç ve tara"),
        BotCommand("ddr5liste", "DDR5 RAM listesi: /ddr5liste [site] [kapasite]"),
        BotCommand("ddr5oran", "DDR5 RAM indirim yüzdesini değiştir"),
        BotCommand("ddr5kapat", "DDR5 RAM otomatik takibini durdur"),
        BotCommand("ekle", "Tekil ürün ekle: /ekle <link> <yüzde>"),
        BotCommand("liste", "Tekil takip edilen ürünleri listele"),
        BotCommand("kontrol", "Tüm ürünleri ve DDR5 RAM'leri hemen kontrol et"),
        BotCommand("oran", "Tekil ürün oranını değiştir: /oran <id> <yüzde>"),
        BotCommand("sifirla", "Başlangıç fiyatını güncelle: /sifirla <id>"),
        BotCommand("sil", "Tekil ürünü takipten çıkar: /sil <id>"),
        BotCommand("yardim", "Tüm komutları ve örnekleri gör"),
        BotCommand("id", "Telegram kullanıcı ID'ni göster"),
    ]
    await application.bot.set_my_commands(commands)


def build_application(
    config: Config,
    *,
    enable_scheduler: bool = True,
) -> Application:
    storage = ProductStorage(config.db_path)
    tracker_bot = PriceTrackerBot(config=config, storage=storage)

    application = (
        Application.builder()
        .token(config.telegram_bot_token)
        .post_init(_post_init)
        .build()
    )
    application.bot_data["tracker_bot"] = tracker_bot
    application.bot_data["storage"] = storage

    application.add_handler(CommandHandler(["start", "basla"], tracker_bot.cmd_start))
    application.add_handler(CommandHandler(["help", "yardim"], tracker_bot.cmd_help))
    application.add_handler(CommandHandler("id", tracker_bot.cmd_id))
    application.add_handler(CommandHandler("site", tracker_bot.cmd_site))
    application.add_handler(CommandHandler("ddr5", tracker_bot.cmd_ddr5))
    application.add_handler(CommandHandler("ddr5liste", tracker_bot.cmd_ddr5_list))
    application.add_handler(CommandHandler("ddr5oran", tracker_bot.cmd_ddr5_percent))
    application.add_handler(CommandHandler("ddr5kapat", tracker_bot.cmd_ddr5_off))
    application.add_handler(CommandHandler("ekle", tracker_bot.cmd_add))
    application.add_handler(CommandHandler("liste", tracker_bot.cmd_list))
    application.add_handler(CommandHandler("sil", tracker_bot.cmd_delete))
    application.add_handler(CommandHandler("oran", tracker_bot.cmd_set_percent))
    application.add_handler(CommandHandler("sifirla", tracker_bot.cmd_reset_initial))
    application.add_handler(CommandHandler("kontrol", tracker_bot.cmd_check_now))

    if enable_scheduler:
        interval_seconds = config.check_interval_minutes * 60
        application.job_queue.run_repeating(
            tracker_bot.scheduled_price_check,
            interval=interval_seconds,
            first=interval_seconds,
            name="otomatik_fiyat_kontrolu",
        )

    return application


def run() -> None:
    logging.basicConfig(
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        level=logging.INFO,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    config = load_config()
    LOGGER.info(
        "Bot başlatılıyor... Kontrol aralığı: %d dakika | Veritabanı: %s",
        config.check_interval_minutes,
        config.db_path,
    )
    app = build_application(config)
    app.run_polling(allowed_updates=Update.ALL_TYPES)
