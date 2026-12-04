#ifndef BAREM_ENGINE_H
#define BAREM_ENGINE_H

#include <stdint.h>

#ifdef _WIN32
    #define BAREM_API __declspec(dllexport)
#else
    #define BAREM_API
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* Durum kodlari (Risk siniflandirmasi) */
#define STATUS_HEALTHY      0   /* Saglikli kar marji */
#define STATUS_CRITICAL     1   /* Kritik dusuk marj (< %8) */
#define STATUS_LOSS         2   /* Net zararda satis! */
#define STATUS_BAREM_TRAP   3   /* Barem tuzagi: Fiyat dusurunce net kar artiyor! */

#define BAREM_MAX_BATCH     50000
#define BAREM_MAX_STEPS     500

/* Pazaryeri tarife ve barem yapilandirmasi */
typedef struct {
    double tier1_limit;          /* 1. Barem ust siniri (TL), orn: 199.99 */
    double tier1_shipping;       /* 1. Barem kargo kesintisi (KDV dahil TL), orn: 39.90 */
    double tier2_limit;          /* 2. Barem ust siniri (TL), orn: 299.99 */
    double tier2_shipping;       /* 2. Barem kargo kesintisi (KDV dahil TL), orn: 62.90 */
    double base_desi_shipping;   /* Barem ustu 0-2 desi baz kargo ucreti (TL), orn: 86.90 */
    double per_extra_desi;       /* 2 desiden sonraki her +1 desi ucreti (TL), orn: 12.50 */
    double platform_service_fee; /* Siparis basi platform hizmet bedeli (TL), orn: 8.49 */
    double service_vat_rate;     /* Kargo/Komisyon/Hizmet KDV orani (%), orn: 20.0 */
} TariffConfig;

/* Urun girdi verisi */
typedef struct {
    double sale_price;           /* Mevcut satis fiyati (KDV dahil TL) */
    double buy_cost;             /* Alis / uretim maliyeti (KDV dahil TL) */
    double packaging_cost;       /* Paketleme / kutu / etiket maliyeti (KDV dahil TL) */
    double desi;                 /* Urun kargo desisi */
    double commission_rate;      /* Kategori komisyon orani (%) */
    double vat_rate;             /* Urun satis/alis KDV orani (%), orn: 10 veya 20 */
    double return_rate;          /* Iade orani (%), orn: 7.5 */
    double ad_rate;              /* Reklam gider payi (%, ciro uzerinden) */
    double target_margin;        /* Hedeflenen net kar marji (%), orn: 20.0 */
    int32_t order_count;         /* Donemlik siparis adedi */
} ProductInput;

/* C motorunun urettigi detayli finansal analiz ciktisi */
typedef struct {
    double shipping_cost;        /* Uygulanan kargo kesintisi (TL) */
    double commission_cost;      /* Kategori komisyon kesintisi (TL) */
    double service_fee;          /* Platform hizmet bedeli (TL) */
    double ad_cost;              /* Reklam maliyeti (TL) */
    double return_bleed_cost;    /* Iade kaynakli yanik kargo/paket yukunun siparis payi (TL) */
    double output_vat;           /* Satis KDV tutari (TL) */
    double deductible_vat;       /* Indirilecek toplam KDV tutari (TL) */
    double payable_vat;          /* Devlete odenecek net KDV farki (TL) */
    double total_deductions;     /* Tum kesinti ve maliyetlerin toplami (TL) */
    double net_profit;           /* Siparis basi gercek net kar/zarar (TL) */
    double period_net_profit;    /* Siparis adedi x net kar (Donemlik toplam etki TL) */
    double net_margin_rate;      /* Net kar marji (%, ciroya oranla) */
    double roi_rate;             /* Sermaye getirisi ROI (%, alis+paket maliyetine oranla) */
    double breakeven_price;      /* Sifir zarar (basabas) satis fiyati (TL) */
    double recommended_price;    /* Hedef kar marjina ulastiran ideal kurtarma fiyati (TL) */
    int32_t barem_tier;          /* Hangi kargo bareminde: 1, 2 veya 3 (Tam tarife) */
    int32_t barem_trap_detected; /* 1 ise fiyati barem altina cekmek daha karlidir */
    double trap_optimal_price;   /* Barem tuzagi varsa cekilmesi gereken fiyat (TL) */
    double trap_extra_profit;    /* Barem altina cekildiginde siparis basi ekstra kar (TL) */
    int32_t status_code;         /* STATUS_* sabitlerinden biri */
} ProductResult;

/* Cevrimdisi Lisans Servis Takvimi Ciktisi */
typedef struct {
    int32_t is_valid;            /* 1: Gecerli Omur Boyu Lisans, 0: Gecersiz */
    int32_t service_active;      /* 1: 1 Yillik Servis/Guncelleme Aktif, 0: Suresi Dolmus */
    int32_t expiry_yyyymmdd;     /* Servis bitis tarihi (Orn: 20271204) */
    int32_t days_remaining;      /* Servis bitisine kalan gun sayisi */
} LicenseStatus;

/* Tekil urun analizi */
BAREM_API void barem_analyze_product(
    const ProductInput* input,
    const TariffConfig* tariff,
    ProductResult* out_result
);

/* Toplu urun analizi (Binlerce satiri tek seferde C hizinda isler) */
BAREM_API void barem_analyze_batch(
    const ProductInput* inputs,
    int32_t count,
    const TariffConfig* tariff,
    ProductResult* out_results
);

/* Fiyat egrisi simulasyonu (Belirli fiyat araligindaki kar kirilimlarini hesaplar) */
BAREM_API void barem_simulate_price_curve(
    const ProductInput* base_input,
    const TariffConfig* tariff,
    double start_price,
    double step_price,
    int32_t steps,
    double* out_prices,
    double* out_profits,
    int32_t* out_tiers
);

/* Takvim dogrulamasi ve kalan servis gunu hesaplayici (Ed25519 dogrulamasi sonrasi cagirilir) */
BAREM_API void barem_evaluate_service_window(
    int32_t expiry_yyyymmdd,
    int32_t today_yyyymmdd,
    LicenseStatus* out_status
);

#ifdef __cplusplus
}
#endif

#endif /* BAREM_ENGINE_H */
