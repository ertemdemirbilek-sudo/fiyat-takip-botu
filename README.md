# Telegram Fiyat Takip Botu

**Vatan Bilgisayar, İtopya, Akakçe, Gaming.Gen.TR, GameGaraj** (ve erişime açık olduğunda İncehesap ile Hepsiburada) üzerindeki ürünlerin fiyatlarını **10 dakikada bir** kontrol eden ve fiyat **ürünü ilk eklediğiniz fiyata göre** belirlediğiniz yüzde oranında düştüğünde Telegram üzerinden anında bildirim gönderen bot.

---

## Adım 1: Telegram Bot Token'ı Alma (`@BotFather`)

1. Telegram uygulamasını (telefon veya bilgisayar) açın.
2. Arama kutusuna **`@BotFather`** yazın ve mavi tikli resmi **BotFather** hesabına girin.
3. Sohbette **`/newbot`** yazıp gönderin.
4. Botunuza görünür bir **isim** verin (örneğin: `Fiyat Takip Botum`).
5. Botunuza **`bot` ile biten** benzersiz bir **kullanıcı adı** verin (örneğin: `benim_fiyat_takip_bot` veya `gunden_fiyat_bot`).
6. BotFather size şu şekilde bir **HTTP API Token** verecektir:
   ```text
   1234567890:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   ```
   Bu kodu kopyalayın (kimseyle paylaşmayın).

---

## Adım 2: Token'ı `.env` Dosyasına Yapıştırma

1. Proje klasöründeki `.env` dosyasını Not Defteri ile açın.
2. `TELEGRAM_BOT_TOKEN=` satırındaki `BURAYA_BOTFATHER_TOKEN_YAZIN` kısmını silip kendi token'ınızı yapıştırın:
   ```env
   TELEGRAM_BOT_TOKEN=1234567890:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   CHECK_INTERVAL_MINUTES=10
   ```
3. Dosyayı kaydedip kapatın (`Ctrl + S`).

---

## Adım 3: Botu Çalıştırma

Proje klasöründeki **`baslat.bat`** dosyasına çift tıklayın.

Siyah pencerede `Bot başlatılıyor... Kontrol aralığı: 10 dakika` yazısını gördüğünüzde botunuz çalışıyor demektir. *(Bilgisayarınız ve bu pencere açık kaldığı sürece 10 dakikada bir kontrol yapacaktır.)*

---

## Adım 4: Telegram'dan Kullanma

BotFather'ın size verdiği bot linkine (ör. `t.me/kullanici_adiniz_bot`) tıklayıp **Başlat** (`/start`) deyin.

### Komutlar

#### DDR5 RAM (16 / 24 / 32 / 48 GB) Otomatik Takibi
Botu ilk kez `/start` ile başlattığınızda **16GB, 24GB, 32GB ve 48GB DDR5 RAM** takibi otomatik olarak açılır (varsayılan `%10` düşüş hedefi).

- `/ddr5 [yüzde]` — DDR5 RAM takibini açar ve hemen tarar (ör. `/ddr5 10`).
- `/ddr5liste` — Takip edilen tüm DDR5 RAM'lerin özetini ve kapasite başına en uygun modelleri gösterir.
- `/ddr5liste 16` / `24` / `32` / `48` — Sadece seçtiğiniz kapasitedeki DDR5 RAM'leri en ucuzdan pahalıya listeler.
- `/ddr5oran <yüzde>` — Tüm DDR5 RAM'ler için hedef indirim yüzdesini günceller (ör. `/ddr5oran 15`).
- `/ddr5kapat` — Otomatik DDR5 RAM takibini duraklatır.

#### Tekil Ürün Takibi
- `/ekle <ürün_linki> <yüzde>` — Tekil ürün ekler. Mevcut fiyatı **başlangıç fiyatı** olarak kaydeder.
  - Örnek: `/ekle https://www.vatanbilgisayar.com/ornek-urun.html 10`
  - *(Fiyat ilk eklediğiniz tutardan %10 veya daha fazla düştüğünde bildirim gelir.)*
- `/liste` — Tekil takip ettiğiniz tüm ürünleri listeler.
- `/oran <id> <yeni_yüzde>` — Bir ürünün hedef indirim oranını değiştirir (ör. `/oran 1 15`).
- `/sifirla <id>` — Ürünün o anki fiyatını yeni başlangıç fiyatı olarak kaydeder.
- `/sil <id>` — Ürünü takipten çıkarır (ör. `/sil 1`).

#### Genel Komutlar
- `/kontrol` — 10 dakikalık süreyi beklemeden hem tekil ürünleri hem DDR5 RAM'leri hemen kontrol eder.
- `/id` — Kendi Telegram kullanıcı ID'nizi gösterir.
- `/yardim` — Tüm komutları özetler.

---

## İsteğe Bağlı: Botu Sadece Kendinize Kilitleme

Başka kimsenin botunuza ürün eklememesi için:
1. Botunuza Telegram'dan `/id` yazın ve gelen **Kullanıcı ID** numarasını kopyalayın.
2. `.env` dosyasındaki `ALLOWED_USER_IDS=` satırına o numarayı yazın (ör. `ALLOWED_USER_IDS=987654321`).
3. Botu kapatıp `baslat.bat` ile yeniden başlatın.

---

## Önemli Not (Bot Koruması Hakkında)

Özellikle Hepsiburada ve İncehesap zaman zaman otomatik erişimlere karşı güvenlik/bot doğrulaması uygulayabilmektedir. Böyle bir durum yaşandığında bot engeli aşmaya çalışmaz; bunun yerine Akakçe üzerinden mağaza fiyatlarını dolaylı olarak izler ve erişilemeyen siteleri özetlerde açıkça bildirir.

---

## 7/24 Ücretsiz Çalıştırma (GitHub Actions — 10 Dakikada Bir)

Bilgisayarınız kapalıyken botun **her 10 dakikada bir** otomatik tarama yapması için:

1. **GitHub hesabı açın** (`github.com`) ve sağ üstten **`+` → New repository** ile yeni bir depo oluşturun.
   - Depo görünürlüğünü **Public** seçin *(Public depolarda GitHub Actions dakikası tamamen sınırsız ve ücretsizdir; token kesinlikle kodun içinde değil, gizli Secrets bölümünde tutulur)*.
   - **Önemli:** `.env` ve `.venv` klasörünü kesinlikle yüklemeyin (`.gitignore` bunları zaten hariç tutar).
2. `fiyat-takip-botu` klasöründeki dosyaları (`.github/workflows/fiyat-takip.yml`, `fiyat_takip/`, `run_once.py`, `bot.py`, `requirements.txt` vb.) bu depoya yükleyin.
3. GitHub deponuzda **Settings → Secrets and variables → Actions → New repository secret** yolunu açın ve şu sırrı ekleyin:
   - **Name:** `TELEGRAM_BOT_TOKEN`
   - **Secret:** `@BotFather`'dan aldığınız bot token'ı
   - *(İsteğe bağlı olarak bota `/id` yazıp aldığınız numarayı `TELEGRAM_CHAT_ID` ve `ALLOWED_USER_IDS` olarak da ekleyebilirsiniz.)*
4. Depoda **Actions** sekmesine girin → soldan **Fiyat Takip Botu (10 Dakikada Bir)** iş akışına tıklayın → **Run workflow** butonuna basın.
5. Telegram'da botunuza `/start` yazın (veya `TELEGRAM_CHAT_ID` eklediyseniz ilk tarama özeti otomatik gelecektir).
6. **Önemli:** GitHub Actions çalışırken bilgisayarınızdaki `baslat.bat` penceresini **kapalı** tutun (aynı token ile iki yerden birden dinleme çakışmasın).

