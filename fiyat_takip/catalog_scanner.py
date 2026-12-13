"""4 site için DDR5 RAM (16/24/32/48 GB) kategori tarayıcısı ve kapasite filtresi."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from fiyat_takip.price_parser import (
    DEFAULT_HEADERS,
    SITE_DISPLAY_NAMES,
    BotProtectionError,
    PriceFetchError,
    _looks_like_bot_protection,
    parse_turkish_price,
)

TARGET_DDR5_CAPACITIES_GB: frozenset[int] = frozenset({16, 24, 32, 48})

VATAN_DDR5_BASE_URL = "https://www.vatanbilgisayar.com/bilgisayar-ram-bellek/?opf=p26559"
ITOPYA_DDR5_BASE_URL = "https://www.itopya.com/rambellek_k10?ramtipi=ddr5-q5795"
AKAKCE_DDR5_BASE_URL = "https://www.akakce.com/ram/ddr5.html"
GAMINGGENTR_RAM_BASE_URL = "https://www.gaming.gen.tr/kategori/bilgisayar-bilesenleri/ram-bellek/"
GAMEGARAJ_RAM_BASE_URL = "https://www.gamegaraj.com/bilgisayar-parcalari/ram-bellek/"
INCEHESAP_DDR5_URL = "https://www.incehesap.com/ram-fiyatlari/?filtre=ddr5"
HEPSIBURADA_DDR5_URL = "https://www.hepsiburada.com/ara?q=ddr5+ram"

ALL_CATALOG_SITES: tuple[str, ...] = (
    "vatanbilgisayar",
    "itopya",
    "akakce",
    "gaminggentr",
    "gamegaraj",
    "incehesap",
    "hepsiburada",
)


@dataclass(frozen=True)
class CatalogRamItem:
    site: str
    url: str
    title: str
    capacity_gb: int
    price: float


@dataclass(frozen=True)
class SiteScanResult:
    site: str
    items: list[CatalogRamItem]
    error: str | None = None
    bot_protected: bool = False


def detect_ddr5_ram_capacity_gb(title: str) -> int | None:
    """Ürün adından DDR5 RAM toplam kapasitesini (GB) çıkarır.

    Örnekler:
    - 'GSKILL 32GB (2x16GB) DDR5 ...' -> 32
    - 'GSKILL 48GB (2x24GB) DDR5 ...' -> 48
    - 'Lexar 16GB (2x8GB) DDR5 ...' -> 16
    - 'GSKILL 64GB (2x32GB) DDR5 ...' -> 64 (32 sanılmaz!)
    - 'GSKILL 96GB (2x48GB) DDR5 ...' -> 96 (48 sanılmaz!)
    """
    if not title:
        return None
    if not re.search(r"\bddr\s*5\b", title, re.IGNORECASE):
        return None

    # 1. Kit ifadelerini bul (ör. 2x16GB, 2x24, 1x32GB, 4x16GB)
    kit_totals: list[int] = []
    kit_pattern = re.compile(r"(\d+)\s*[xX×]\s*(\d+)\s*(?:gb)?\b", re.IGNORECASE)
    for match in kit_pattern.finditer(title):
        count = int(match.group(1))
        per_stick = int(match.group(2))
        if 1 <= count <= 8 and per_stick in (4, 8, 12, 16, 24, 32, 48, 64, 96, 128):
            kit_totals.append(count * per_stick)

    # 2. Kit ifadelerini maskeleyip tekil 'XGB' değerlerini bul
    masked = kit_pattern.sub(" ", title)
    standalone_gb: list[int] = []
    for match in re.finditer(r"\b(\d+)\s*gb\b", masked, re.IGNORECASE):
        gb = int(match.group(1))
        if gb in (4, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256):
            standalone_gb.append(gb)

    candidates = kit_totals + standalone_gb
    if not candidates:
        return None
    return max(candidates)


def is_target_ddr5_ram(
    title: str, target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB
) -> int | None:
    """Ürün hedeflenen DDR5 RAM kapasitelerinden biriyse kapasiteyi, değilse None döner."""
    capacity = detect_ddr5_ram_capacity_gb(title)
    if capacity is None or capacity not in target_capacities:
        return None
    return capacity


def parse_vatan_ddr5_cards(
    html: str, target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB
) -> tuple[list[CatalogRamItem], int]:
    """Vatan Bilgisayar kategori sayfasından eşleşen DDR5 RAM'leri çıkarır.

    Dönüş: (eşleşen_ürünler, toplam_kart_sayısı)
    """
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select(".product-list.product-list--list-page")
    items: list[CatalogRamItem] = []

    for card in cards:
        name_el = card.select_one(".product-list__product-name")
        link_el = card.select_one("a.product-list-link") or card.select_one("a[href]")
        if not name_el or not link_el or not link_el.get("href"):
            continue

        title = " ".join(name_el.get_text(" ", strip=True).split())
        capacity = is_target_ddr5_ram(title, target_capacities)
        if capacity is None:
            continue

        price_el = (
            card.select_one(".price-basket-camp--new-price")
            or card.select_one(".product-list__price")
        )
        price = parse_turkish_price(price_el.get_text(" ", strip=True)) if price_el else None
        if price is None:
            continue

        url = urljoin("https://www.vatanbilgisayar.com", str(link_el["href"]).strip())
        items.append(
            CatalogRamItem(
                site="vatanbilgisayar",
                url=url.split("#", 1)[0],
                title=title[:180],
                capacity_gb=capacity,
                price=price,
            )
        )

    return items, len(cards)


def parse_itopya_ddr5_cards(
    html: str, target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB
) -> tuple[list[CatalogRamItem], int]:
    """İtopya DDR5 RAM kategori sayfasından eşleşen ürünleri çıkarır."""
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select(".product")
    items: list[CatalogRamItem] = []

    for card in cards:
        link_el = card.select_one("a.title") or card.select_one("a[href*='_u']")
        if not link_el or not link_el.get("href"):
            continue

        title = " ".join(link_el.get_text(" ", strip=True).split())
        capacity = is_target_ddr5_ram(title, target_capacities)
        if capacity is None:
            continue

        # İndirimli veya normal güncel fiyat .product-price strong içindedir (.old-price değil)
        price_el = card.select_one(".product-price strong") or card.select_one(
            ".product-card-price-section strong"
        )
        price = parse_turkish_price(price_el.get_text(" ", strip=True)) if price_el else None
        if price is None:
            continue

        url = urljoin("https://www.itopya.com", str(link_el["href"]).strip())
        items.append(
            CatalogRamItem(
                site="itopya",
                url=url.split("#", 1)[0],
                title=title[:180],
                capacity_gb=capacity,
                price=price,
            )
        )

    return items, len(cards)


def parse_akakce_ddr5_cards(
    html: str, target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB
) -> tuple[list[CatalogRamItem], int]:
    """Akakçe DDR5 RAM liste sayfasından en ucuz fiyatları çıkarır."""
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select("ul#CPL > li")
    items: list[CatalogRamItem] = []

    for card in cards:
        name_el = card.select_one("h3.pn_v8, .pn_v8")
        link_el = card.select_one("a[href*='/ram/']") or card.select_one("a[href]")
        price_el = card.select_one(".pt_v9, .pt_v8")
        if not name_el or not link_el or not price_el or not link_el.get("href"):
            continue

        title = " ".join(name_el.get_text(" ", strip=True).split())
        capacity = is_target_ddr5_ram(title, target_capacities)
        if capacity is None:
            continue

        # Akakçe .pt_v9 içinde '+85 FİYAT' gibi alt span bulunur; sadece fiyat kısmını al
        price_parts: list[str] = []
        for child in price_el.children:
            if getattr(child, "name", None) == "span":
                continue
            text = child.get_text("", strip=False) if hasattr(child, "get_text") else str(child)
            price_parts.append(text)
        price = parse_turkish_price("".join(price_parts))
        if price is None:
            continue

        url = urljoin("https://www.akakce.com", str(link_el["href"]).strip())
        items.append(
            CatalogRamItem(
                site="akakce",
                url=url.split("#", 1)[0],
                title=title[:180],
                capacity_gb=capacity,
                price=price,
            )
        )

    return items, len(cards)


def parse_gaminggentr_ddr5_cards(
    html: str, target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB
) -> tuple[list[CatalogRamItem], int]:
    """Gaming.Gen.TR WooCommerce RAM kategorisinden stoktaki DDR5 RAM'leri çıkarır."""
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select("li.product")
    items: list[CatalogRamItem] = []

    for card in cards:
        classes = set(card.get("class") or [])
        if "outofstock" in classes:
            continue

        title_el = card.select_one(".woocommerce-loop-product__title, h2")
        link_el = card.select_one("a[href]")
        if not title_el or not link_el or not link_el.get("href"):
            continue

        title = " ".join(title_el.get_text(" ", strip=True).split())
        capacity = is_target_ddr5_ram(title, target_capacities)
        if capacity is None:
            continue

        price_el = card.select_one("ins .woocommerce-Price-amount") or card.select_one(
            ".price .woocommerce-Price-amount"
        )
        price = parse_turkish_price(price_el.get_text(" ", strip=True)) if price_el else None
        if price is None:
            continue

        url = urljoin("https://www.gaming.gen.tr", str(link_el["href"]).strip())
        items.append(
            CatalogRamItem(
                site="gaminggentr",
                url=url.split("#", 1)[0],
                title=title[:180],
                capacity_gb=capacity,
                price=price,
            )
        )

    return items, len(cards)


def parse_gamegaraj_ddr5_cards(
    html: str, target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB
) -> tuple[list[CatalogRamItem], int]:
    """GameGaraj RAM kategorisinden stokta/fiyatlı DDR5 RAM'leri çıkarır."""
    soup = BeautifulSoup(html, "lxml")
    cards = soup.select("div.rounded-sm.border.border-gray-200.bg-white.shadow-sm")
    items: list[CatalogRamItem] = []

    for card in cards:
        link_el = next(
            (a for a in card.select("a[href]") if a.get_text(strip=True)),
            None,
        )
        if not link_el or not link_el.get("href"):
            continue

        title = " ".join(link_el.get_text(" ", strip=True).split())
        capacity = is_target_ddr5_ram(title, target_capacities)
        if capacity is None:
            continue

        # Üstü çizili (line-through) olmayan güncel fiyatı bul
        price: float | None = None
        for p_el in card.select("p, span"):
            p_classes = " ".join(p_el.get("class") or []).lower()
            if "line-through" in p_classes:
                continue
            txt = p_el.get_text(" ", strip=True)
            if "TL" in txt or "₺" in txt:
                candidate = parse_turkish_price(txt)
                if candidate is not None:
                    price = candidate
                    if "font-extrabold" in p_classes:
                        break
        if price is None:
            continue

        url = urljoin("https://www.gamegaraj.com", str(link_el["href"]).strip())
        items.append(
            CatalogRamItem(
                site="gamegaraj",
                url=url.split("#", 1)[0],
                title=title[:180],
                capacity_gb=capacity,
                price=price,
            )
        )

    return items, len(cards)


def parse_generic_listing_cards(
    html: str,
    site: str,
    base_url: str,
    card_selector: str,
    title_selector: str,
    price_selector: str,
    target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB,
) -> list[CatalogRamItem]:
    """İncehesap ve Hepsiburada erişime açık olduğunda liste kartlarını okur."""
    soup = BeautifulSoup(html, "lxml")
    items: list[CatalogRamItem] = []

    for card in soup.select(card_selector):
        link_el = card.select_one("a[href]")
        title_el = card.select_one(title_selector) or link_el
        price_el = card.select_one(price_selector)
        if not link_el or not title_el or not price_el or not link_el.get("href"):
            continue

        title = " ".join(title_el.get_text(" ", strip=True).split())
        capacity = is_target_ddr5_ram(title, target_capacities)
        if capacity is None:
            continue

        price = parse_turkish_price(price_el.get_text(" ", strip=True))
        if price is None:
            continue

        url = urljoin(base_url, str(link_el["href"]).strip())
        items.append(
            CatalogRamItem(
                site=site,
                url=url.split("#", 1)[0],
                title=title[:180],
                capacity_gb=capacity,
                price=price,
            )
        )

    return items


async def scan_vatan_ddr5(
    client: httpx.AsyncClient,
    target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB,
    max_pages: int = 10,
) -> SiteScanResult:
    seen_urls: set[str] = set()
    collected: list[CatalogRamItem] = []

    try:
        for page in range(1, max_pages + 1):
            url = f"{VATAN_DDR5_BASE_URL}&page={page}" if page > 1 else VATAN_DDR5_BASE_URL
            response = await client.get(url)
            if response.status_code in (403, 429, 503) or _looks_like_bot_protection(
                response.text, response.status_code
            ):
                return SiteScanResult(
                    site="vatanbilgisayar",
                    items=collected,
                    error="Vatan Bilgisayar bot/güvenlik koruması döndürdü.",
                    bot_protected=True,
                )
            if response.status_code >= 400:
                break

            page_items, total_cards = parse_vatan_ddr5_cards(response.text, target_capacities)
            if total_cards == 0:
                break

            new_on_page = 0
            for item in page_items:
                if item.url not in seen_urls:
                    seen_urls.add(item.url)
                    collected.append(item)
                    new_on_page += 1

            # Sayfa 24'ten az kart döndürdüyse son sayfadayız
            if total_cards < 24:
                break
            await asyncio.sleep(0.4)
    except httpx.HTTPError as exc:
        return SiteScanResult(
            site="vatanbilgisayar",
            items=collected,
            error=f"Vatan Bilgisayar bağlantı hatası: {exc}",
        )

    return SiteScanResult(site="vatanbilgisayar", items=collected)


async def scan_itopya_ddr5(
    client: httpx.AsyncClient,
    target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB,
) -> SiteScanResult:
    try:
        # pg=12 tek istekte 240 ürüne kadar tüm DDR5 RAM listesini getirir
        response = await client.get(f"{ITOPYA_DDR5_BASE_URL}&pg=12")
        if response.status_code in (403, 429, 503) or _looks_like_bot_protection(
            response.text, response.status_code
        ):
            return SiteScanResult(
                site="itopya",
                items=[],
                error="İtopya bot/güvenlik koruması döndürdü.",
                bot_protected=True,
            )
        if response.status_code >= 400:
            return SiteScanResult(
                site="itopya",
                items=[],
                error=f"İtopya erişim hatası (HTTP {response.status_code}).",
            )

        items, _ = parse_itopya_ddr5_cards(response.text, target_capacities)
        deduped: list[CatalogRamItem] = []
        seen: set[str] = set()
        for item in items:
            if item.url not in seen:
                seen.add(item.url)
                deduped.append(item)
        return SiteScanResult(site="itopya", items=deduped)
    except httpx.HTTPError as exc:
        return SiteScanResult(
            site="itopya",
            items=[],
            error=f"İtopya bağlantı hatası: {exc}",
        )


async def scan_protected_site_ddr5(
    client: httpx.AsyncClient,
    site: str,
    url: str,
    base_url: str,
    card_selector: str,
    title_selector: str,
    price_selector: str,
    target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB,
) -> SiteScanResult:
    """İncehesap ve Hepsiburada'yı standart istekle kontrol eder; bot koruması varsa dürüstçe bildirir."""
    site_name = SITE_DISPLAY_NAMES.get(site, site)
    try:
        response = await client.get(url)
    except httpx.HTTPError as exc:
        return SiteScanResult(
            site=site,
            items=[],
            error=f"{site_name} bağlantı hatası: {exc}",
        )

    if response.status_code in (403, 429, 503) or _looks_like_bot_protection(
        response.text, response.status_code
    ):
        return SiteScanResult(
            site=site,
            items=[],
            error=(
                f"{site_name} bot/güvenlik doğrulaması uyguluyor (HTTP {response.status_code})."
            ),
            bot_protected=True,
        )

    if response.status_code >= 400:
        return SiteScanResult(
            site=site,
            items=[],
            error=f"{site_name} sayfası açılamadı (HTTP {response.status_code}).",
        )

    items = parse_generic_listing_cards(
        html=response.text,
        site=site,
        base_url=base_url,
        card_selector=card_selector,
        title_selector=title_selector,
        price_selector=price_selector,
        target_capacities=target_capacities,
    )
    return SiteScanResult(site=site, items=items)


async def scan_akakce_ddr5(
    client: httpx.AsyncClient,
    target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB,
    max_pages: int = 12,
) -> SiteScanResult:
    """Akakçe DDR5 RAM sayfalarını (ilk 12 sayfa) tarar."""
    seen_urls: set[str] = set()
    collected: list[CatalogRamItem] = []

    try:
        for page in range(1, max_pages + 1):
            url = (
                AKAKCE_DDR5_BASE_URL
                if page == 1
                else f"https://www.akakce.com/ram/ddr5,{page}.html"
            )
            response = await client.get(url)
            if response.status_code in (403, 429, 503) or _looks_like_bot_protection(
                response.text, response.status_code
            ):
                return SiteScanResult(
                    site="akakce",
                    items=collected,
                    error="Akakçe bot/güvenlik doğrulaması döndürdü.",
                    bot_protected=True,
                )
            if response.status_code >= 400:
                break

            page_items, total_cards = parse_akakce_ddr5_cards(
                response.text, target_capacities
            )
            if total_cards == 0:
                break

            for item in page_items:
                if item.url not in seen_urls:
                    seen_urls.add(item.url)
                    collected.append(item)

            await asyncio.sleep(0.4)
    except httpx.HTTPError as exc:
        return SiteScanResult(
            site="akakce",
            items=collected,
            error=f"Akakçe bağlantı hatası: {exc}",
        )

    return SiteScanResult(site="akakce", items=collected)


async def scan_gaminggentr_ddr5(
    client: httpx.AsyncClient,
    target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB,
    max_pages: int = 5,
) -> SiteScanResult:
    seen_urls: set[str] = set()
    collected: list[CatalogRamItem] = []

    try:
        for page in range(1, max_pages + 1):
            url = (
                GAMINGGENTR_RAM_BASE_URL
                if page == 1
                else f"{GAMINGGENTR_RAM_BASE_URL}page/{page}/"
            )
            response = await client.get(url)
            if response.status_code in (403, 429, 503) or _looks_like_bot_protection(
                response.text, response.status_code
            ):
                return SiteScanResult(
                    site="gaminggentr",
                    items=collected,
                    error="Gaming.Gen.TR bot/güvenlik koruması döndürdü.",
                    bot_protected=True,
                )
            if response.status_code >= 400:
                break

            page_items, total_cards = parse_gaminggentr_ddr5_cards(
                response.text, target_capacities
            )
            if total_cards == 0:
                break

            for item in page_items:
                if item.url not in seen_urls:
                    seen_urls.add(item.url)
                    collected.append(item)

            await asyncio.sleep(0.3)
    except httpx.HTTPError as exc:
        return SiteScanResult(
            site="gaminggentr",
            items=collected,
            error=f"Gaming.Gen.TR bağlantı hatası: {exc}",
        )

    return SiteScanResult(site="gaminggentr", items=collected)


async def scan_gamegaraj_ddr5(
    client: httpx.AsyncClient,
    target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB,
    max_pages: int = 6,
) -> SiteScanResult:
    seen_urls: set[str] = set()
    collected: list[CatalogRamItem] = []

    try:
        for page in range(1, max_pages + 1):
            url = (
                GAMEGARAJ_RAM_BASE_URL
                if page == 1
                else f"{GAMEGARAJ_RAM_BASE_URL}?page={page}"
            )
            response = await client.get(url)
            if response.status_code in (403, 429, 503) or _looks_like_bot_protection(
                response.text, response.status_code
            ):
                return SiteScanResult(
                    site="gamegaraj",
                    items=collected,
                    error="GameGaraj bot/güvenlik koruması döndürdü.",
                    bot_protected=True,
                )
            if response.status_code >= 400:
                break

            page_items, total_cards = parse_gamegaraj_ddr5_cards(
                response.text, target_capacities
            )
            if total_cards == 0:
                break

            for item in page_items:
                if item.url not in seen_urls:
                    seen_urls.add(item.url)
                    collected.append(item)

            if total_cards < 24:
                break
            await asyncio.sleep(0.3)
    except httpx.HTTPError as exc:
        return SiteScanResult(
            site="gamegaraj",
            items=collected,
            error=f"GameGaraj bağlantı hatası: {exc}",
        )

    return SiteScanResult(site="gamegaraj", items=collected)


async def scan_all_ddr5_rams(
    timeout: float = 20.0,
    target_capacities: frozenset[int] = TARGET_DDR5_CAPACITIES_GB,
) -> list[SiteScanResult]:
    """Desteklenen sitelerdeki DDR5 (16/24/32/48 GB) RAM kategorilerini tarar."""
    async with httpx.AsyncClient(
        headers=DEFAULT_HEADERS,
        follow_redirects=True,
        timeout=httpx.Timeout(timeout),
    ) as client:
        results = await asyncio.gather(
            scan_vatan_ddr5(client, target_capacities=target_capacities),
            scan_itopya_ddr5(client, target_capacities=target_capacities),
            scan_akakce_ddr5(client, target_capacities=target_capacities),
            scan_gaminggentr_ddr5(client, target_capacities=target_capacities),
            scan_gamegaraj_ddr5(client, target_capacities=target_capacities),
            scan_protected_site_ddr5(
                client=client,
                site="incehesap",
                url=INCEHESAP_DDR5_URL,
                base_url="https://www.incehesap.com",
                card_selector=".product-grid a, .product-card, .product",
                title_selector=".product-name, h2, h3",
                price_selector=".price, .product-price",
                target_capacities=target_capacities,
            ),
            scan_protected_site_ddr5(
                client=client,
                site="hepsiburada",
                url=HEPSIBURADA_DDR5_URL,
                base_url="https://www.hepsiburada.com",
                card_selector="li[id^='i'], [data-test-id='product-card-item']",
                title_selector="[data-test-id='product-card-name'], h3",
                price_selector="[data-test-id='price-current-price']",
                target_capacities=target_capacities,
            ),
        )
    return list(results)
