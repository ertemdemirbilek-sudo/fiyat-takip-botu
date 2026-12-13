"""Telegram Fiyat Takip Botu başlatma noktası."""

import sys

from fiyat_takip.bot import run


if __name__ == "__main__":
    try:
        run()
    except ValueError as err:
        print(f"\n[HATA] {err}\n")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nBot durduruldu.")
