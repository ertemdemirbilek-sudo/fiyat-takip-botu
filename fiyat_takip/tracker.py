"""Fiyat düşüş hesaplamaları ve bildirim karar mantığı."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PriceEvaluation:
    """Güncel fiyatın ilk fiyata göre değerlendirme sonucu."""

    drop_percent_actual: float
    target_price: float
    should_notify: bool
    new_last_alerted_price: float | None


def calculate_drop_percent(initial_price: float, current_price: float) -> float:
    """İlk fiyata göre yüzde düşüşü hesaplar.

    Pozitif değer indirim (düşüş), negatif değer zam (artış) anlamına gelir.
    """
    if initial_price <= 0:
        return 0.0
    return ((initial_price - current_price) / initial_price) * 100.0


def calculate_target_price(initial_price: float, drop_percent: float) -> float:
    """Belirtilen indirim yüzdesine karşılık gelen hedef fiyatı döner."""
    return round(initial_price * (1.0 - drop_percent / 100.0), 2)


def evaluate_price_drop(
    initial_price: float,
    current_price: float,
    drop_percent: float,
    last_alerted_price: float | None,
) -> PriceEvaluation:
    """Güncel fiyata göre bildirim gönderilip gönderilmeyeceğine karar verir.

    Kurallar:
    - Düşüş her zaman ilk eklenen fiyata (initial_price) göre hesaplanır.
    - Güncel fiyat hedef düşüş yüzdesine ulaşmışsa:
      - Daha önce hiç bildirim atılmadıysa bildirilir.
      - Daha önce bildirim atıldıysa, ancak fiyat daha da düştüyse (>= 0.01 TL)
        tekrar bildirilir; aynı fiyatta her 10 dakikada bir tekrar mesaj atılmaz.
    - Fiyat tekrar hedef eşiğinin üstüne çıkarsa last_alerted_price sıfırlanır,
      böylece ileride yeniden düştüğünde tekrar bildirim alırsınız.
    """
    actual_drop = calculate_drop_percent(initial_price, current_price)
    target_price = calculate_target_price(initial_price, drop_percent)

    meets_threshold = actual_drop >= (drop_percent - 1e-6)
    if not meets_threshold:
        return PriceEvaluation(
            drop_percent_actual=actual_drop,
            target_price=target_price,
            should_notify=False,
            new_last_alerted_price=None,
        )

    if last_alerted_price is None or current_price < (last_alerted_price - 0.01):
        return PriceEvaluation(
            drop_percent_actual=actual_drop,
            target_price=target_price,
            should_notify=True,
            new_last_alerted_price=current_price,
        )

    return PriceEvaluation(
        drop_percent_actual=actual_drop,
        target_price=target_price,
        should_notify=False,
        new_last_alerted_price=last_alerted_price,
    )


def format_price_tr(price: float) -> str:
    """Sayısal fiyatı Türkçe para birimi biçiminde döner (ör. 12.345,67 TL)."""
    formatted = f"{price:,.2f}"
    # İngilizce binlik/ondalık ayraçlarını Türkçeye çevir
    formatted = formatted.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{formatted} TL"
