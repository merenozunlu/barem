# Barem — Pazaryeri Hakediş, Kargo Baremi ve Net Kâr Denetçisi

**Barem**, e-ticaret pazaryeri satıcılarının (Trendyol, Hepsiburada vb.) sipariş başı gerçek net kârını, KDV mahsuplaşmasını, iade kaynaklı gizli kargo kaybını ve **kargo baremi tuzaklarını** çevrimdışı olarak analiz eden hibrit (**C99 + Python**) masaüstü uygulamasıdır.

## Mimari Yapı

```mermaid
flowchart LR
    UI["Masaüstü Arayüzü (HTML/CSS/JS)"] <--> API["Yerel Mikro Sunucu (Python)"]
    API <--> DLL["barem_engine.dll (C99 Hesaplama & Lisans Çekirdeği)"]
    API <--> XLSX["Türkçe Excel / CSV Okuyucu & Raporlayıcı"]
    API --> TG["Telegram Uyarı Servisi"]
```

## Öne Çıkan Mühendislik Özellikleri

* **C99 Finansal Hesaplama Çekirdeği (`src/core/barem_engine.c`):**
  * Kargo baremi basamaklarında (`1. Barem`, `2. Barem`, `Tam Desi Tarifesi`) süreksiz (piecewise) başabaş ve hedef marj fiyat optimizasyonu.
  * **Barem Tuzağı Tespiti:** Satış fiyatını barem sınırının hemen altına çekerek sipariş başı net kârın artırılabildiği ürünleri otomatik yakalar.
  * **İade Yanık Maliyet Dağılımı & KDV Mahsuplaşması:** İade oranına bağlı gidiş-dönüş kargo kaybını ve indirilecek gider KDV farkını kuruş hassasiyetinde hesaplar.
* **Çevrimdışı Cihaz Kodu (HWID) Lisanslama:**
  * Sunucu maliyeti olmadan `SplitMix64` ve `FNV-1a` tabanlı kriptografik imza ile cihaza özel **Ömür Boyu Kullanım + 1 Yıl Servis Desteği** anahtar doğrulaması.
* **Sıfır Kurulum `.exe` Dağıtımı:**
  * Müşteri bilgisayarında Python veya ek derleyici gerektirmeden tek dosya (`Barem.exe`) olarak çalışır.

## Kaynaktan Derleme

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

Derleme tamamlandığında `dist\` klasöründe iki çalıştırılabilir dosya üretilir:
1. **`dist\Barem.exe`** — Müşteriye teslim edilen masaüstü yazılımı.
2. **`dist\BaremLisansUretici.exe`** — Sadece yazılım sahibinde kalan, müşterinin Cihaz Koduna (HWID) göre `BRM-XXXX-XXXX-XXXX-XXXX` lisans anahtarı üreten yönetici aracı.
