"""DDR5 RAM (16/24/32/48 GB) katalog filtresi, tarayıcı ve veritabanı testleri."""

from pathlib import Path

import pytest

from fiyat_takip.catalog_scanner import (
    detect_ddr5_ram_capacity_gb,
    is_target_ddr5_ram,
    parse_akakce_ddr5_cards,
    parse_gamegaraj_ddr5_cards,
    parse_gaminggentr_ddr5_cards,
    parse_itopya_ddr5_cards,
    parse_vatan_ddr5_cards,
)
from fiyat_takip.storage import ProductStorage


@pytest.mark.parametrize(
    ("title", "expected_gb"),
    [
        ("GSKILL 16GB (1x16GB) Ripjaws S5 Siyah DDR5 6000MHz CL36 PC Ram", 16),
        ("Lexar 16GB (2x8GB) THOR 2.0 6000MHz CL38 DDR5 Dual Kit Ram", 16),
        ("Crucial 24GB (1x24GB) DDR5 5600MHz CL46 Notebook Ram", 24),
        ("GSKILL 32GB (2x16) Ripjaws S5 DDR5 6000MHz CL36 Dual Kit Ram", 32),
        ("CORSAIR 32GB (2x16GB) Vengeance RGB DDR5 6400MHz Ram", 32),
        ("GSKILL 48GB (2x24GB) TRIDENT Z5 SİYAH DDR5 6800MHz CL34 PC Ram", 48),
        # Hedef dışı büyük kitler yanlışlıkla 32 veya 48 sanılmamalı!
        ("GSKILL 64GB (2x32GB) TRIDENT Z5 RGB BEYAZ DDR5 6000MHz Ram", 64),
        ("GSKILL 96GB (2x48GB) TRIDENT Z5 SİYAH DDR5 6800MHz PC Ram", 96),
        ("CORSAIR 128GB (4x32GB) Vengeance DDR5 5600MHz Ram", 128),
        # DDR4 reddedilmeli
        ("GSKILL 32GB (2x16GB) RipjawsV DDR4 3600MHz Ram", None),
    ],
)
def test_detect_ddr5_ram_capacity_gb(title, expected_gb):
    assert detect_ddr5_ram_capacity_gb(title) == expected_gb


def test_is_target_ddr5_ram_filters_only_16_24_32_48():
    assert is_target_ddr5_ram("CORSAIR 16GB DDR5 6000MHz") == 16
    assert is_target_ddr5_ram("Crucial 24GB DDR5 5600MHz") == 24
    assert is_target_ddr5_ram("GSKILL 32GB (2x16GB) DDR5 6000MHz") == 32
    assert is_target_ddr5_ram("GSKILL 48GB (2x24GB) DDR5 6800MHz") == 48
    assert is_target_ddr5_ram("GSKILL 64GB (2x32GB) DDR5 6000MHz") is None
    assert is_target_ddr5_ram("GSKILL 96GB (2x48GB) DDR5 6800MHz") is None
    assert is_target_ddr5_ram("CORSAIR 8GB DDR5 4800MHz") is None
    assert is_target_ddr5_ram("GSKILL 16GB DDR4 3200MHz") is None


def test_parse_vatan_ddr5_cards_filters_and_reads_basket_price():
    html = """
    <html><body>
      <div class="product-list product-list--list-page">
        <a class="product-list-link" href="/gskill-32gb-ddr5.html">
          <div class="product-list__product-name">GSKILL 32GB (2x16GB) DDR5 6000MHz Ram</div>
        </a>
        <div class="price-basket-camp--new-price">12.499TL</div>
        <div class="product-list__price">13.999</div>
      </div>
      <div class="product-list product-list--list-page">
        <a class="product-list-link" href="/gskill-64gb-ddr5.html">
          <div class="product-list__product-name">GSKILL 64GB (2x32GB) DDR5 6000MHz Ram</div>
        </a>
        <div class="product-list__price">29.999</div>
      </div>
    </body></html>
    """
    items, total = parse_vatan_ddr5_cards(html)
    assert total == 2
    assert len(items) == 1
    assert items[0].capacity_gb == 32
    assert items[0].price == 12499.0
    assert items[0].url == "https://www.vatanbilgisayar.com/gskill-32gb-ddr5.html"


def test_parse_itopya_ddr5_cards_uses_discounted_strong_price():
    html = """
    <html><body>
      <div class="product">
        <a class="title" href="/corsair-16gb-ddr5_u123">CORSAIR Vengeance 16GB DDR5 6000MHz Ram</a>
        <span class="product-price">
          <span class="old-price">8.999,00 TL</span>
          <strong>7.499,50 TL</strong>
        </span>
      </div>
      <div class="product">
        <a class="title" href="/gskill-96gb-ddr5_u456">GSKILL 96GB (2x48GB) DDR5 6000MHz Ram</a>
        <span class="product-price"><strong>49.999,00 TL</strong></span>
      </div>
    </body></html>
    """
    items, total = parse_itopya_ddr5_cards(html)
    assert total == 2
    assert len(items) == 1
    assert items[0].capacity_gb == 16
    assert items[0].price == 7499.5
    assert items[0].url == "https://www.itopya.com/corsair-16gb-ddr5_u123"


def test_parse_akakce_ddr5_cards_strips_offer_count_span():
    html = """
    <html><body>
      <ul id="CPL">
        <li>
          <a href="/ram/en-ucuz-patriot-32gb-ddr5-fiyati,123.html">
            <h3 class="pn_v8">Patriot Viper Venom 32 GB (2x16) 6000 MHz CL30 DDR5 Ram</h3>
          </a>
          <span class="pt_v9"> 35.999<i>,00 TL </i><span>+26 FİYAT</span></span>
        </li>
        <li>
          <a href="/ram/en-ucuz-gskill-64gb-ddr5-fiyati,456.html">
            <h3 class="pn_v8">G.Skill 64 GB (2x32) 6000 MHz DDR5 Ram</h3>
          </a>
          <span class="pt_v9"> 82.000<i>,00 TL </i><span>+5 FİYAT</span></span>
        </li>
      </ul>
    </body></html>
    """
    items, total = parse_akakce_ddr5_cards(html)
    assert total == 2
    assert len(items) == 1
    assert items[0].site == "akakce"
    assert items[0].capacity_gb == 32
    assert items[0].price == 35999.0


def test_parse_gaminggentr_ddr5_cards_skips_outofstock_and_uses_sale_price():
    html = """
    <html><body>
      <ul>
        <li class="product instock">
          <a href="https://www.gaming.gen.tr/urun/1/crucial-16gb-ddr5/">
            <h2 class="woocommerce-loop-product__title">Crucial Pro 16GB (1x16GB) 6400MHz DDR5 Ram</h2>
          </a>
          <span class="price">
            <del><span class="woocommerce-Price-amount">19.999,00 ₺</span></del>
            <ins><span class="woocommerce-Price-amount">17.499,00 ₺</span></ins>
          </span>
        </li>
        <li class="product outofstock">
          <a href="https://www.gaming.gen.tr/urun/2/out-of-stock/">
            <h2 class="woocommerce-loop-product__title">Corsair 32GB (2x16GB) DDR5 Ram</h2>
          </a>
          <span class="price"><span class="woocommerce-Price-amount">34.000,00 ₺</span></span>
        </li>
      </ul>
    </body></html>
    """
    items, total = parse_gaminggentr_ddr5_cards(html)
    assert total == 2
    assert len(items) == 1
    assert items[0].site == "gaminggentr"
    assert items[0].capacity_gb == 16
    assert items[0].price == 17499.0


def test_parse_gamegaraj_ddr5_cards_skips_linethrough_and_unpriced():
    html = """
    <html><body>
      <div class="rounded-sm border border-gray-200 bg-white shadow-sm">
        <a href="/bilgisayar-parcalari/xpg-48gb-ddr5/">XPG Lancer 48GB (2x24GB) 6400MHz DDR5 Ram</a>
        <p class="text-l line-through text-gray-600">68.999,00 TL</p>
        <p class="text-3xl font-extrabold text-gray-900">62.499,00 TL</p>
      </div>
      <div class="rounded-sm border border-gray-200 bg-white shadow-sm">
        <a href="/bilgisayar-parcalari/twinmos-16gb-ddr5/">TwinMOS 16GB 5600MHz DDR5 Ram</a>
        <span>Yakında Stoklarda</span>
      </div>
    </body></html>
    """
    items, total = parse_gamegaraj_ddr5_cards(html)
    assert total == 2
    assert len(items) == 1
    assert items[0].site == "gamegaraj"
    assert items[0].capacity_gb == 48
    assert items[0].price == 62499.0


def test_storage_ddr5_watch_and_drop_notification(tmp_path: Path):
    storage = ProductStorage(tmp_path / "ddr5.db")
    watch = storage.enable_ddr5_watch(chat_id=999, drop_percent=10.0)
    assert watch.enabled is True
    assert watch.drop_percent == 10.0

    # 1. İlk tarama: yeni ürün eklenir, bildirim gönderilmez
    item1, is_new, ev1 = storage.upsert_ddr5_scan_item(
        chat_id=999,
        site="itopya",
        url="https://www.itopya.com/ram-32gb_u1",
        title="GSKILL 32GB (2x16GB) DDR5 6000MHz",
        capacity_gb=32,
        current_price=10000.0,
        drop_percent=10.0,
    )
    assert is_new is True
    assert ev1.should_notify is False
    assert item1.initial_price == 10000.0

    # 2. Sonraki tarama: fiyat %12 düştü -> bildirim tetiklenir
    item2, is_new2, ev2 = storage.upsert_ddr5_scan_item(
        chat_id=999,
        site="itopya",
        url="https://www.itopya.com/ram-32gb_u1",
        title="GSKILL 32GB (2x16GB) DDR5 6000MHz",
        capacity_gb=32,
        current_price=8800.0,
        drop_percent=10.0,
    )
    assert is_new2 is False
    assert ev2.should_notify is True
    assert item2.last_price == 8800.0
    assert item2.initial_price == 10000.0

    # 3. 10 dakika sonra aynı fiyatta -> tekrar spam yapılmaz
    _, _, ev3 = storage.upsert_ddr5_scan_item(
        chat_id=999,
        site="itopya",
        url="https://www.itopya.com/ram-32gb_u1",
        title="GSKILL 32GB (2x16GB) DDR5 6000MHz",
        capacity_gb=32,
        current_price=8800.0,
        drop_percent=10.0,
    )
    assert ev3.should_notify is False

    stats = storage.get_ddr5_stats(999)
    assert stats["by_capacity"]["32"] == 1
    assert stats["by_site"]["itopya"] == 1

    assert storage.disable_ddr5_watch(999) is True
    assert storage.get_active_ddr5_watches() == []
