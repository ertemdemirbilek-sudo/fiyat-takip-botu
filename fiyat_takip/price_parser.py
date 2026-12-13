"""İncehesap, Vatan Bilgisayar, İtopya ve Hepsiburada fiyat okuyucu modülü."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup, Tag


SUPPORTED_SITES: dict[str, tuple[str, ...]] = {
    "vatanbilgisayar": ("vatanbilgisayar.com",),
    "itopya": ("itopya.com",),
    "akakce": ("akakce.com",),
    "gaminggentr": ("gaming.gen.tr",),
    "gamegaraj": ("gamegaraj.com",),
    "incehesap": ("incehesap.com",),
    "hepsiburada": ("hepsiburada.com",),
}

SITE_DISPLAY_NAMES: dict[str, str] = {
    "vatanbilgisayar": "Vatan Bilgisayar",
    "itopya": "İtopya",
    "akakce": "Akakçe",
    "gaminggentr": "Gaming.Gen.TR",
    "gamegaraj": "GameGaraj",
    "incehesap": "İncehesap",
    "hepsiburada": "Hepsiburada",
}

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
    "Cache-Control": "no-cache",
}

BOT_PROTECTION_MARKERS: tuple[str, ...] = (
    "cf-browser-verification",
    "cdn-cgi/challenge-platform",
    "just a moment...",
    "verify you are human",
    "g-recaptcha",
    "hcaptcha",
    "cf-turnstile",
    "robot olmadığınızı",
    "güvenlik doğrulaması",
    "olağandışı trafik",
    "access denied",
    "attention required! | cloudflare",
)

STRUCK_CLASS_HINTS: tuple[str, ...] = (
    "old",
    "strike",
    "line-through",
    "before",
    "list-price",
    "original-price",
    "eski",
    "indirim-oncesi",
)

SITE_PRICE_SELECTORS: dict[str, tuple[str, ...]] = {
    "incehesap": (
        "[itemprop='price']",
        ".product-detail-price .price",
        ".product-price .price",
        ".product-price",
        ".price-new",
        "[data-price]",
    ),
    "vatanbilgisayar": (
        ".product-detail-price .product-list__price",
        ".product-list__cost .product-list__price",
        "span.product-list__price",
        "[itemprop='price']",
    ),
    "itopya": (
        ".product-detail-price .price",
        ".product-detail-price",
        ".new-price",
        ".price-box .price",
        "[itemprop='price']",
    ),
    "hepsiburada": (
        "[data-test-id='price-current-price']",
        "[data-test-id='default-price']",
        "#offering-price",
        "[itemprop='price']",
    ),
    "akakce": (
        ".pt_v8",
        ".pt_v9",
        "[itemprop='lowPrice']",
        "[itemprop='price']",
    ),
    "gaminggentr": (
        ".summary ins .woocommerce-Price-amount",
        ".summary .price .woocommerce-Price-amount",
        "ins .woocommerce-Price-amount",
        ".woocommerce-Price-amount",
        "[itemprop='price']",
    ),
    "gamegaraj": (
        "p.font-extrabold",
        "[itemprop='price']",
    ),
}

SITE_TITLE_SELECTORS: dict[str, tuple[str, ...]] = {
    "incehesap": ("h1[itemprop='name']", "h1.product-name", "h1"),
    "vatanbilgisayar": ("h1.product-list__product-name", "h1[itemprop='name']", "h1"),
    "itopya": ("h1.product-title", "h1[itemprop='name']", "h1"),
    "hepsiburada": ("h1[data-test-id='title']", "#product-name", "h1"),
    "akakce": ("h1",),
    "gaminggentr": ("h1.product_title", "h1"),
    "gamegaraj": ("h1",),
}


class PriceFetchError(Exception):
    """Fiyat alınırken oluşan genel hata."""


class UnsupportedSiteError(PriceFetchError):
    """Desteklenmeyen web sitesi hatası."""


class BotProtectionError(PriceFetchError):
    """Site bot koruması veya doğrulama ekranı döndüğünde oluşur."""


@dataclass(frozen=True)
class ProductInfo:
    site: str
    url: str
    title: str
    price: float
    in_stock: bool | None = None


def normalize_url(raw_url: str) -> str:
    """Kullanıcının gönderdiği ürün linkini temizler ve şema ekler."""
    url = raw_url.strip().split("#", 1)[0]
    if not url:
        raise UnsupportedSiteError("Geçerli bir ürün linki girmelisiniz.")
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"https://{url}"
    return url


def detect_site(url: str) -> str:
    """Linkin desteklenen 4 siteden hangisine ait olduğunu bulur."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host:
        raise UnsupportedSiteError("Link okunamadı. Lütfen tam ürün adresini gönderin.")

    for site_key, domains in SUPPORTED_SITES.items():
        for domain in domains:
            if host == domain or host.endswith(f".{domain}"):
                return site_key

    supported_list = ", ".join(SITE_DISPLAY_NAMES.values())
    raise UnsupportedSiteError(
        f"Bu site şu an desteklenmiyor ({host}). Desteklenen siteler: {supported_list}."
    )


def parse_turkish_price(raw: Any) -> float | None:
    """Türkçe veya JSON biçimli fiyat metnini pozitif float değere çevirir."""
    if raw is None or isinstance(raw, bool):
        return None

    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 2) if val > 0 else None

    text = str(raw).strip()
    if not text:
        return None

    # Sayısal kısmı ayıkla (ör. "12.499,90 TL" -> "12.499,90")
    match = re.search(r"\d[\d.,\s\u00a0]*\d|\d", text)
    if not match:
        return None

    num = re.sub(r"[\s\u00a0]+", "", match.group(0))

    has_dot = "." in num
    has_comma = "," in num

    if has_dot and has_comma:
        # En sağdaki ayraç ondalık ayracını gösterir
        if num.rfind(",") > num.rfind("."):
            num = num.replace(".", "").replace(",", ".")
        else:
            num = num.replace(",", "")
    elif has_comma:
        parts = num.split(",")
        if len(parts) > 2:
            num = num.replace(",", "")
        elif len(parts[1]) in (1, 2):
            num = num.replace(",", ".")
        else:
            num = num.replace(",", "")
    elif has_dot:
        parts = num.split(".")
        if len(parts) > 2:
            num = num.replace(".", "")
        elif len(parts[1]) == 3:
            # Türkiye fiyatlarında "12.499" -> 12499.00
            num = num.replace(".", "")
        # 1 veya 2 basamak (ör. "12499.90") zaten ondalık olarak kalır

    try:
        value = float(num)
    except ValueError:
        return None

    if value <= 0:
        return None
    return round(value, 2)


def _looks_like_bot_protection(html: str, status_code: int | None = None) -> bool:
    if status_code in (403, 429, 503):
        return True
    lower_html = html[:25000].lower()
    # Gerçek ürün sayfasında JSON-LD Product varsa yanlış pozitif üretme
    if '"@type":"product"' in lower_html or '"@type": "product"' in lower_html:
        return False
    return any(marker in lower_html for marker in BOT_PROTECTION_MARKERS)


def _is_struck_or_old_price(tag: Tag) -> bool:
    current: Tag | None = tag
    for _ in range(4):
        if current is None:
            break
        if current.name in ("del", "s", "strike"):
            return True
        classes = " ".join(current.get("class") or []).lower()
        if any(hint in classes for hint in STRUCK_CLASS_HINTS):
            return True
        current = current.parent if isinstance(current.parent, Tag) else None
    return False


def _iter_json_ld_nodes(data: Any) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    if isinstance(data, dict):
        nodes.append(data)
        graph = data.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                nodes.extend(_iter_json_ld_nodes(item))
    elif isinstance(data, list):
        for item in data:
            nodes.extend(_iter_json_ld_nodes(item))
    return nodes


def _node_is_product(node: dict[str, Any]) -> bool:
    node_type = node.get("@type")
    if isinstance(node_type, str):
        return node_type.lower() == "product"
    if isinstance(node_type, list):
        return any(isinstance(t, str) and t.lower() == "product" for t in node_type)
    return False


def _extract_offer_price_and_stock(offers: Any) -> tuple[float | None, bool | None]:
    offer_list: list[dict[str, Any]] = []
    if isinstance(offers, dict):
        offer_list.append(offers)
    elif isinstance(offers, list):
        offer_list.extend(o for o in offers if isinstance(o, dict))

    best_price: float | None = None
    in_stock: bool | None = None

    for offer in offer_list:
        candidate = (
            parse_turkish_price(offer.get("price"))
            or parse_turkish_price(offer.get("lowPrice"))
        )
        if candidate is None and isinstance(offer.get("priceSpecification"), dict):
            candidate = parse_turkish_price(offer["priceSpecification"].get("price"))

        availability = str(offer.get("availability", "")).lower()
        offer_in_stock: bool | None = None
        if "instock" in availability:
            offer_in_stock = True
        elif "outofstock" in availability or "discontinued" in availability:
            offer_in_stock = False

        if candidate is not None:
            if best_price is None or (offer_in_stock is True and in_stock is not True):
                best_price = candidate
                in_stock = offer_in_stock
            elif offer_in_stock == in_stock and candidate < best_price:
                best_price = candidate

    return best_price, in_stock


def _extract_from_json_ld(soup: BeautifulSoup) -> tuple[str | None, float | None, bool | None]:
    scripts = soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)})
    for script in scripts:
        raw_text = script.string or script.get_text() or ""
        raw_text = raw_text.strip()
        if not raw_text:
            continue
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError:
            continue

        for node in _iter_json_ld_nodes(parsed):
            if not _node_is_product(node):
                continue
            title = node.get("name")
            title_str = str(title).strip() if isinstance(title, str) and title.strip() else None
            price, in_stock = _extract_offer_price_and_stock(node.get("offers"))
            if price is not None:
                return title_str, price, in_stock

    return None, None, None


def _extract_from_meta(soup: BeautifulSoup) -> tuple[str | None, float | None]:
    title: str | None = None
    price: float | None = None

    for attr, key in (("property", "og:title"), ("name", "twitter:title")):
        tag = soup.find("meta", attrs={attr: key})
        if tag and tag.get("content"):
            title = str(tag["content"]).strip()
            break

    for attr, key in (
        ("property", "product:price:amount"),
        ("property", "og:price:amount"),
        ("name", "twitter:data1"),
        ("itemprop", "price"),
    ):
        tag = soup.find("meta", attrs={attr: key})
        if tag and tag.get("content"):
            price = parse_turkish_price(tag["content"])
            if price is not None:
                break

    return title, price


def _extract_hepsiburada_embedded_price(html: str) -> float | None:
    """Hepsiburada sayfa içi JSON betiklerinden fiyat okumaya çalışır."""
    patterns = (
        r'"currentPrice"\s*:\s*"?([0-9.,]+)"?',
        r'"formattedPrice"\s*:\s*"([0-9.,\s]+)"',
        r'"product_prices"\s*:\s*\[\s*"([0-9.,]+)"',
        r'"price"\s*:\s*([0-9]+(?:\.[0-9]{1,2})?)',
    )
    for pattern in patterns:
        match = re.search(pattern, html)
        if match:
            price = parse_turkish_price(match.group(1))
            if price is not None:
                return price
    return None


def _extract_from_site_selectors(
    soup: BeautifulSoup, site: str
) -> tuple[str | None, float | None]:
    title: str | None = None
    for selector in SITE_TITLE_SELECTORS.get(site, ("h1",)):
        el = soup.select_one(selector)
        if el:
            text = " ".join(el.get_text(" ", strip=True).split())
            if text:
                title = text
                break

    price: float | None = None
    for selector in SITE_PRICE_SELECTORS.get(site, ()):
        for el in soup.select(selector):
            if _is_struck_or_old_price(el):
                continue
            for attr_name in ("content", "data-price", "value"):
                if el.has_attr(attr_name):
                    candidate = parse_turkish_price(el.get(attr_name))
                    if candidate is not None:
                        price = candidate
                        break
            if price is not None:
                break
            candidate = parse_turkish_price(el.get_text(" ", strip=True))
            if candidate is not None:
                price = candidate
                break
        if price is not None:
            break

    return title, price


def _clean_title(title: str | None, soup: BeautifulSoup, site: str) -> str:
    if not title:
        title_tag = soup.find("title")
        if title_tag:
            title = " ".join(title_tag.get_text(" ", strip=True).split())

    if not title:
        return f"{SITE_DISPLAY_NAMES.get(site, site)} Ürünü"

    # Son eklenen site adlarını kısalt (ör. " - Vatan Bilgisayar")
    cleaned = re.sub(
        r"\s*[-|]\s*(incehesap(\.com)?|vatan bilgisayar|itopya(\.com)?|hepsiburada(\.com)?|"
        r"akakçe|gaming\.gen\.tr|game\s*garaj)\s*$",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()
    return (cleaned or title)[:180]


def extract_product_from_html(html: str, url: str, status_code: int | None = None) -> ProductInfo:
    """İndirilmiş HTML içeriğinden ürün adı ve güncel fiyatı çıkarır."""
    normalized_url = normalize_url(url)
    site = detect_site(normalized_url)

    if _looks_like_bot_protection(html, status_code=status_code):
        site_name = SITE_DISPLAY_NAMES.get(site, site)
        raise BotProtectionError(
            f"{site_name} bu istekte bot/güvenlik doğrulaması döndürdü. "
            "Doğrulama engeli otomatik olarak aşılmaz; daha sonra tekrar denenebilir."
        )

    soup = BeautifulSoup(html, "lxml")

    ld_title, ld_price, ld_stock = _extract_from_json_ld(soup)
    sel_title, sel_price = _extract_from_site_selectors(soup, site)
    meta_title, meta_price = _extract_from_meta(soup)

    price = ld_price or sel_price or meta_price
    if price is None and site == "hepsiburada":
        price = _extract_hepsiburada_embedded_price(html)

    if price is None:
        site_name = SITE_DISPLAY_NAMES.get(site, site)
        raise PriceFetchError(
            f"{site_name} sayfasında fiyat bilgisi bulunamadı. "
            "Linkin doğrudan bir ürün sayfası olduğundan emin olun."
        )

    title = _clean_title(sel_title or ld_title or meta_title, soup, site)
    return ProductInfo(
        site=site,
        url=normalized_url,
        title=title,
        price=price,
        in_stock=ld_stock,
    )


async def fetch_product_info(url: str, timeout: float = 20.0) -> ProductInfo:
    """Ürün sayfasını indirir ve fiyat bilgisini çıkarır."""
    normalized_url = normalize_url(url)
    site = detect_site(normalized_url)
    site_name = SITE_DISPLAY_NAMES.get(site, site)

    try:
        async with httpx.AsyncClient(
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
            timeout=httpx.Timeout(timeout),
        ) as client:
            response = await client.get(normalized_url)
    except httpx.TimeoutException as exc:
        raise PriceFetchError(f"{site_name} yanıt vermedi (zaman aşımı).") from exc
    except httpx.HTTPError as exc:
        raise PriceFetchError(f"{site_name} bağlantısı başarısız: {exc}") from exc

    if response.status_code in (403, 429, 503):
        raise BotProtectionError(
            f"{site_name} erişimi kısıtladı (HTTP {response.status_code} - bot/güvenlik koruması)."
        )
    if response.status_code >= 400:
        raise PriceFetchError(
            f"{site_name} sayfası açılamadı (HTTP {response.status_code}). Linki kontrol edin."
        )

    return extract_product_from_html(
        html=response.text,
        url=normalized_url,
        status_code=response.status_code,
    )
