@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".env" (
    echo [UYARI] .env dosyasi bulunamadi!
    echo Lutfen .env.example dosyasini .env olarak kopyalayip TELEGRAM_BOT_TOKEN degerini girin.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [HATA] Python sanal ortami ^(.venv^) bulunamadi!
    pause
    exit /b 1
)

echo Telegram Fiyat Takip Botu baslatiliyor...
echo Durdurmak icin Ctrl+C tuslarina basabilirsiniz.
echo.
".venv\Scripts\python.exe" bot.py
pause
