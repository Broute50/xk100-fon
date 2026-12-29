# XK100 Şampiyonlar Fonu — Günlük Kullanım ve Mobil Kurulum Rehberi

## 1. Her Akşam Nasıl Çalıştırılır?
Her işlem günü Borsa İstanbul kapandıktan sonra (**18:10 sonrası**) klasördeki şu dosyaya **çift tıklamanız** yeterlidir:
- **`Gunu_Kapat_Guncelle.command`**

Bu dosya otomatik olarak:
1. 100 `XK100` hissesinin güncel kapanış fiyatlarını Yahoo Finance üzerinden çeker (~5 saniye).
2. `1.000.000 TL` başlangıç kasalı, maksimum **5 açık pozisyonlu** sanal fonun muhasebesini işler:
   - Önceki akşamdan bekleyen `SAT` veya `AL` sinyali varsa günün gerçek BIST **Açılış (`Open`)** fiyatından (`%0.1` komisyonla) gerçekleştirir.
   - Bu akşam yeni oluşan `▲ AL` veya `▼ SAT` sinyallerini **"Yarın Sabah Açılış İçin Bekleyen Emirler"** listesine ekler.
   - Hiç işlem olmasa bile **"Günlük Defter"** sekmesine o gün kontrol edildiğini ve alım/satım yapılmadığını kaydeder.
3. Web sayfasını (`docs/index.html`) günceller, bilgisayarınızda açar ve GitHub bağlantınız varsa otomatik olarak telefonunuzdaki linke gönderir (`git push`).

*(Not: Aynı akşam birden fazla kez çift tıklarsanız mükerrer işlem yapmaz; yalnızca fiyatları ve son kontrol saatini tazeler.)*

---

## 2. Sunucusuz Ücretsiz Mobil Erişim Kurulumu (GitHub Pages — Tek Seferlik 2 Dakika)

Sunucuya veya ücretli hosting'e ihtiyacınız yoktur. GitHub Pages `docs/` klasörünüzü ücretsiz olarak sabit bir web adresine dönüştürür:

1. [github.com/new](https://github.com/new) adresinden yeni bir depo (örneğin `xk100-fon`) oluşturun (**Create repository**).
2. Mac'te **Terminal** açıp aşağıdaki 2 komutu (kendi GitHub kullanıcı adınızı yazarak) bir kez çalıştırın:
   ```zsh
   cd /Users/talhaaltun/Desktop/sma_python
   git remote add origin https://github.com/KULLANICI_ADINIZ/xk100-fon.git
   git push -u origin main
   ```
3. GitHub deponuzda **Settings → Pages** menüsüne girin:
   - **Branch:** `main` seçin, yanındaki klasörü **`/docs`** olarak değiştirip **Save** butonuna basın.
4. ~1 dakika sonra sayfanız şu adreste yayına girer:
   `https://KULLANICI_ADINIZ.github.io/xk100-fon/`

Artık her akşam `Gunu_Kapat_Guncelle.command` dosyasına çift tıkladığınızda telefonunuzdaki bu adres otomatik güncellenir!

---

## 3. Telefon Ana Ekranına Uygulama Gibi Ekleme (PWA)
- **iPhone (Safari):** GitHub Pages linkinizi Safari'de açın → Alt ortadaki **Paylaş** ikonuna dokunun → **"Ana Ekrana Ekle"** (*Add to Home Screen*) seçin.
- **Android (Chrome):** Linki Chrome'da açın → Sağ üst `⋮` menüsünden **"Ana ekrana ekle / Uygulamayı yükle"** seçin.

Tam ekran, adres çubuksuz gerçek bir mobil fon uygulaması gibi açılacaktır.

---

## 4. Fonu Sıfırlamak İsterseniz
Fonu herhangi bir tarihte tekrar `1.000.000 TL` nakit kasayla sıfırdan başlatmak isterseniz Terminal'de:
```zsh
cd /Users/talhaaltun/Desktop/sma_python
./.venv/bin/python fund_manager.py --reset
```
komutunu çalıştırmanız yeterlidir.
