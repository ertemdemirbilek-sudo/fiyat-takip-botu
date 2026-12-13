"""Fiyat ayrıştırma ve site okuyucu testleri."""

import pytest

from fiyat_takip.price_parser import (
    BotProtectionError,
    PriceFetchError,
    UnsupportedSiteError,
    detect_site,
    extract_product_from_html,
    normalize_url,
    parse_turkish_price,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12.499,90 TL", 12499.9),
        ("45.999 TL", 45999.0),
        ("1.234.567,89 ₺", 1234567.89),
        ("12499.90", 12499.9),
        ("12499.00", 12499.0),
        ("899,50", 899.5),
        ("12,499.90", 12499.9),
        ("799 TL", 799.0),
        (15999.5, 15999.5),
        (25000, 25000.0),
        ("12.499,00\xa0TL", 12499.0),
        ("", None),
        ("Ücretsiz", None),
        (0, None),
        (-100, None),
        (True, None),
    ],
)
def test_parse_turkish_price(raw, expected):
    assert parse_turkish_price(raw) == expected


@pytest.mark.parametrize(
    ("url", "expected_site"),
    [
        ("https://www.incehesap.com/asus-rtx-4070-fiyati-123/", "incehesap"),
        ("https://www.vatanbilgisayar.com/msi-monitor.html", "vatanbilgisayar"),
        ("https://www.itopya.com/amd-ryzen-7-7800x3d_u12345", "itopya"),
        ("https://www.hepsiburada.com/logitech-mouse-p-HBCV0000123", "hepsiburada"),
        ("https://m.hepsiburada.com/urun-p-123", "hepsiburada"),
        ("https://www.akakce.com/ram/en-ucuz-patriot-fiyati,123.html", "akakce"),
        ("https://www.gaming.gen.tr/urun/123/crucial-ram/", "gaminggentr"),
        ("https://www.gamegaraj.com/bilgisayar-parcalari/xpg-ram/", "gamegaraj"),
    ],
)
def test_detect_site_supported(url, expected_site):
    assert detect_site(url) == expected_site


def test_detect_site_unsupported():
    with pytest.raises(UnsupportedSiteError):
        detect_site("https://www.ornek-site.com/urun/1")


def test_normalize_url_adds_scheme_and_strips_fragment():
    assert normalize_url("www.itopya.com/urun#yorumlar") == "https://www.itopya.com/urun"


def test_extract_json_ld_incehesap():
    html = """
    <html>
      <head>
        <title>ASUS RTX 4070 Super - İncehesap.com</title>
        <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@type": "Product",
          "name": "ASUS Dual RTX 4070 Super 12GB",
          "offers": {
            "@type": "Offer",
            "price": "27499.00",
            "priceCurrency": "TRY",
            "availability": "https://schema.org/InStock"
          }
        }
        </script>
      </head>
      <body><h1>ASUS Dual RTX 4070 Super 12GB</h1></body>
    </html>
    """
    info = extract_product_from_html(html, "https://www.incehesap.com/asus-rtx-4070/")
    assert info.site == "incehesap"
    assert info.title == "ASUS Dual RTX 4070 Super 12GB"
    assert info.price == 27499.0
    assert info.in_stock is True


def test_extract_vatan_selector_skips_old_price():
    html = """
    <html>
      <body>
        <h1 class="product-list__product-name">MSI 27 inç Gaming Monitör</h1>
        <div class="product-detail-price">
          <del><span class="product-list__price">12.999 TL</span></del>
          <span class="product-list__price">9.499 TL</span>
        </div>
      </body>
    </html>
    """
    info = extract_product_from_html(
        html, "https://www.vatanbilgisayar.com/msi-monitor.html"
    )
    assert info.site == "vatanbilgisayar"
    assert info.title == "MSI 27 inç Gaming Monitör"
    assert info.price == 9499.0


def test_extract_itopya_selector():
    html = """
    <html>
      <body>
        <h1 class="product-title">AMD Ryzen 7 7800X3D İşlemci</h1>
        <div class="old-price product-detail-price">18.999,00 TL</div>
        <div class="product-detail-price"><span class="price">15.799,90 TL</span></div>
      </body>
    </html>
    """
    info = extract_product_from_html(html, "https://www.itopya.com/ryzen-7-7800x3d")
    assert info.site == "itopya"
    assert info.title == "AMD Ryzen 7 7800X3D İşlemci"
    assert info.price == 15799.9


def test_extract_hepsiburada_embedded_fallback():
    html = """
    <html>
      <head><title>Logitech G Pro X Superlight - Hepsiburada</title></head>
      <body>
        <h1 data-test-id="title">Logitech G Pro X Superlight</h1>
        <script>window.utagData = {"currentPrice": "4.899,00"};</script>
      </body>
    </html>
    """
    info = extract_product_from_html(
        html, "https://www.hepsiburada.com/logitech-g-pro-p-HBCV1"
    )
    assert info.site == "hepsiburada"
    assert info.title == "Logitech G Pro X Superlight"
    assert info.price == 4899.0


def test_bot_protection_detected():
    cf_html = """
    <html>
      <head><title>Just a moment...</title></head>
      <body><div id="cf-browser-verification">Verify you are human</div></body>
    </html>
    """
    with pytest.raises(BotProtectionError):
        extract_product_from_html(cf_html, "https://www.itopya.com/ornek-urun")


def test_missing_price_raises_error():
    html = "<html><body><h1>Sadece Başlık</h1><p>Fiyat yok</p></body></html>"
    with pytest.raises(PriceFetchError):
        extract_product_from_html(html, "https://www.incehesap.com/urun")
