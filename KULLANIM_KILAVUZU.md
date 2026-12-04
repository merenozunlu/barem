# Barem Masaüstü — Kullanıcı Başlangıç ve Kullanım Kılavuzu

**Barem**, pazaryeri satıcılarının (Trendyol, Hepsiburada vb.) sipariş başı gerçek net kârını, KDV farkını, iade kaynaklı yanık kargo payını ve kargo baremi tuzaklarını tamamen kendi bilgisayarlarında hesaplamaları için tasarlanmıştır.

---

## 1. Kurulumsuz İlk Çalıştırma
1. İndirdiğiniz klasördeki `Barem.exe` dosyasına çift tıklayın (ek bir program veya Python kurmanıza gerek yoktur).
2. **Windows SmartScreen Notu:** İlk açılışta Windows mavi bilgi penceresi gösterirse **Ek bilgi** bağlantısına tıklayıp **Yine de çalıştır** seçeneğine basın. Sonraki açılışlarda bu ekran tekrar görünmez.

---

## 2. Ömür Boyu Lisans Aktivasyonu
1. Sol menünün altındaki **Tarife & Lisans** sekmesine tıklayın.
2. Ekranda yazan 8 haneli **Cihaz Kodunuzu (HWID)** *Kodu Kopyala* düğmesiyle kopyalayıp yazılım sağlayıcınıza gönderin.
3. Size iletilen `BRM-...` lisans anahtarını kutuya yapıştırıp **Lisansı Doğrula ve Etkinleştir** düğmesine tıklayın.
4. Sınırsız Excel satırı, renk kodlu Kurtarma Raporu (`.xlsx`) çıktısı ve Telegram rapor gönderimi anında açılır.

---

## 3. Excel / CSV Ürün Tablosu Yükleme
* Sağ üstteki **Örnek Excel Şablonu** düğmesiyle hazır tabloyu indirebilir veya kendi Excel/CSV dosyanızı doğrudan tablo alanına sürükleyip bırakabilirsiniz.
* **Temel Sütunlar:** `Barkod`, `Ürün Adı`, `Satış Fiyatı`, `Alış Maliyeti`.
* **Opsiyonel Sütunlar:** `Paketleme`, `Desi`, `Komisyon`, `KDV`, `İade Oranı`, `Reklam`, `Sipariş Adedi` (boş bırakılan alanlarda standart değerler kullanılır).

---

## 4. "Zararına Satış" ve "Barem Tuzağı" Nedir?
* **Zararına Satış:** Kargo, komisyon, iade kargo yanığı ve net KDV düşüldüğünde sipariş başı eksi yazan ürünlerdir. Yanındaki reçete fiyat düğmesiyle tek tıkta hedef marj fiyatına çekebilirsiniz.
* **Barem Tuzağı:** Barem üst sınırını (`199,99 TL` veya `299,99 TL`) az farkla aştığınız için bir üst kargo dilimine giren ürünlerdir. Satış fiyatını barem sınırına indirdiğinizde hem daha rekabetçi fiyata iner hem de sipariş başı **daha yüksek net kâr** elde edersiniz.

---

## 5. Maliyet Röntgeni, Simülatör ve Telegram
* **Maliyet Röntgeni:** Tablodaki herhangi bir satıra tıklayarak sağ çekmecede kuruşu kuruşuna tüm kesintileri görebilir ve canlı fiyat testi yapabilirsiniz.
* **Barem Simülatörü:** Yeni bir ürünü satışa açmadan önce 25 noktalı fiyat-kâr kırılım grafiğinde en kârlı fiyat noktasını bulabilirsiniz.
* **Telegram Uyarıları:** `@BotFather` üzerinden aldığınız Bot Token ve `@userinfobot` üzerinden aldığınız Chat ID bilgisini girerek tek tıkla telefonunuza zarar ve fiyat reçetesi gönderebilirsiniz.
* **Veri Gizliliği:** Tüm ayarlarınız ve ürün listeniz buluta gönderilmeden yalnızca kendi bilgisayarınızda (`%APPDATA%\BaremMasaustu`) saklanır.
