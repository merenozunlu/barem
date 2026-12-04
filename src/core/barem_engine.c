#include "barem_engine.h"
#include <math.h>
#include <string.h>

/* =========================================================================
 * BAREM FINANSAL HESAPLAMA MOTORU (GUVENLIK SERTLESTIRILMIS C99 SURUMU)
 * -------------------------------------------------------------------------
 * Savunma Katmanlari:
 * 1. NaN / +Inf / -Inf girdi enjeksiyonuna karsi isfinite() bariyeri.
 * 2. Tamsayi ve kayan nokta tasma (overflow) sinirlandirmasi.
 * 3. Toplu analiz ve simulasyon dizilerinde ust sinir (DoS korumasi).
 * 4. Lisans uretim algoritmasi musteri DLL'inden tamamen cikarilmistir
 *    (Ed25519 acik anahtar imzasi katmanina tasinmistir).
 * ========================================================================= */

static double sanitize_double(double val, double min_val, double max_val, double fallback) {
    if (!isfinite(val)) {
        return fallback;
    }
    if (val < min_val) return min_val;
    if (val > max_val) return max_val;
    return val;
}

static int32_t sanitize_int(int32_t val, int32_t min_val, int32_t max_val) {
    if (val < min_val) return min_val;
    if (val > max_val) return max_val;
    return val;
}

static double round_kurus(double val) {
    if (!isfinite(val)) return 0.0;
    return floor(val * 100.0 + (val >= 0.0 ? 0.5 : -0.5)) / 100.0;
}

static void sanitize_tariff(const TariffConfig* raw, TariffConfig* safe) {
    safe->tier1_limit = sanitize_double(raw->tier1_limit, 0.0, 1000000.0, 199.99);
    safe->tier1_shipping = sanitize_double(raw->tier1_shipping, 0.0, 100000.0, 39.90);
    safe->tier2_limit = sanitize_double(raw->tier2_limit, safe->tier1_limit, 1000000.0, 299.99);
    safe->tier2_shipping = sanitize_double(raw->tier2_shipping, 0.0, 100000.0, 62.90);
    safe->base_desi_shipping = sanitize_double(raw->base_desi_shipping, 0.0, 100000.0, 86.90);
    safe->per_extra_desi = sanitize_double(raw->per_extra_desi, 0.0, 50000.0, 12.50);
    safe->platform_service_fee = sanitize_double(raw->platform_service_fee, 0.0, 50000.0, 8.49);
    safe->service_vat_rate = sanitize_double(raw->service_vat_rate, 0.0, 100.0, 20.0);
}

static void sanitize_product(const ProductInput* raw, ProductInput* safe) {
    safe->sale_price = sanitize_double(raw->sale_price, 0.0, 10000000.0, 0.0);
    safe->buy_cost = sanitize_double(raw->buy_cost, 0.0, 10000000.0, 0.0);
    safe->packaging_cost = sanitize_double(raw->packaging_cost, 0.0, 1000000.0, 0.0);
    safe->desi = sanitize_double(raw->desi, 0.01, 5000.0, 1.0);
    safe->commission_rate = sanitize_double(raw->commission_rate, 0.0, 95.0, 18.0);
    safe->vat_rate = sanitize_double(raw->vat_rate, 0.0, 100.0, 20.0);
    safe->return_rate = sanitize_double(raw->return_rate, 0.0, 80.0, 0.0);
    safe->ad_rate = sanitize_double(raw->ad_rate, 0.0, 90.0, 0.0);
    safe->target_margin = sanitize_double(raw->target_margin, 0.0, 75.0, 20.0);
    safe->order_count = sanitize_int(raw->order_count, 1, 1000000);
}

static double compute_shipping(double sale_price, double desi, const TariffConfig* t, int32_t* out_tier) {
    if (sale_price <= t->tier1_limit) {
        if (out_tier) *out_tier = 1;
        return t->tier1_shipping;
    }
    if (sale_price <= t->tier2_limit) {
        if (out_tier) *out_tier = 2;
        return t->tier2_shipping;
    }
    if (out_tier) *out_tier = 3;
    double extra_desi = (desi > 2.0) ? (desi - 2.0) : 0.0;
    return t->base_desi_shipping + (extra_desi * t->per_extra_desi);
}

static void evaluate_at_price(
    double price,
    const ProductInput* in,
    const TariffConfig* t,
    ProductResult* res
) {
    price = sanitize_double(price, 0.0, 10000000.0, 0.0);
    int32_t tier = 3;
    double shipping = compute_shipping(price, in->desi, t, &tier);
    double commission = price * (in->commission_rate / 100.0);
    double service_fee = t->platform_service_fee;
    double ad_cost = price * (in->ad_rate / 100.0);

    double r = in->return_rate / 100.0;
    if (r > 0.80) r = 0.80;
    double return_incident_loss = (shipping * 1.85) + (in->packaging_cost * 0.50);
    double return_bleed = (r > 0.0) ? ((r / (1.0 - r)) * return_incident_loss) : 0.0;

    double prod_vat_div = 1.0 + (in->vat_rate / 100.0);
    double serv_vat_div = 1.0 + (t->service_vat_rate / 100.0);

    double output_vat = price - (price / prod_vat_div);
    double buy_vat = in->buy_cost - (in->buy_cost / prod_vat_div);

    double vatable_expenses = shipping + commission + service_fee + in->packaging_cost + ad_cost + return_bleed;
    double expense_vat = vatable_expenses - (vatable_expenses / serv_vat_div);

    double deductible_vat = buy_vat + expense_vat;
    double payable_vat = (output_vat > deductible_vat) ? (output_vat - deductible_vat) : 0.0;

    double total_deductions = in->buy_cost
                            + in->packaging_cost
                            + shipping
                            + commission
                            + service_fee
                            + ad_cost
                            + return_bleed
                            + payable_vat;

    double net_profit = price - total_deductions;

    res->shipping_cost = round_kurus(shipping);
    res->commission_cost = round_kurus(commission);
    res->service_fee = round_kurus(service_fee);
    res->ad_cost = round_kurus(ad_cost);
    res->return_bleed_cost = round_kurus(return_bleed);
    res->output_vat = round_kurus(output_vat);
    res->deductible_vat = round_kurus(deductible_vat);
    res->payable_vat = round_kurus(payable_vat);
    res->total_deductions = round_kurus(total_deductions);
    res->net_profit = round_kurus(net_profit);
    res->barem_tier = tier;

    res->period_net_profit = round_kurus(net_profit * (double)in->order_count);
    res->net_margin_rate = (price > 0.01) ? round_kurus((net_profit / price) * 100.0) : 0.0;

    double invested = in->buy_cost + in->packaging_cost;
    res->roi_rate = (invested > 0.01) ? round_kurus((net_profit / invested) * 100.0) : 0.0;
}

static double solve_price_for_margin(
    const ProductInput* in,
    const TariffConfig* t,
    double desired_margin_pct
) {
    ProductResult tmp;
    double target_ratio = sanitize_double(desired_margin_pct, 0.0, 75.0, 0.0) / 100.0;

    /* Komisyon + reklam + hedef marj %96'yi asiyorsa matematiksel ust sinir korumasi */
    double variable_take = (in->commission_rate + in->ad_rate) / 100.0 + target_ratio;
    if (variable_take >= 0.96) {
        target_ratio = (0.95 - (in->commission_rate + in->ad_rate) / 100.0);
        if (target_ratio < 0.0) target_ratio = 0.0;
    }

    double bounds[3][2] = {
        { 1.0, t->tier1_limit },
        { t->tier1_limit + 0.01, t->tier2_limit },
        { t->tier2_limit + 0.01, 5000000.0 }
    };

    for (int seg = 0; seg < 3; seg++) {
        double lo = bounds[seg][0];
        double hi = bounds[seg][1];
        if (hi <= lo) continue;

        evaluate_at_price(hi, in, t, &tmp);
        if (tmp.net_profit < hi * target_ratio) {
            continue;
        }

        for (int iter = 0; iter < 45; iter++) {
            double mid = 0.5 * (lo + hi);
            evaluate_at_price(mid, in, t, &tmp);
            if (tmp.net_profit >= mid * target_ratio) {
                hi = mid;
            } else {
                lo = mid;
            }
        }
        return round_kurus(ceil(hi * 10.0) / 10.0);
    }

    return round_kurus(in->sale_price * 1.5 + in->buy_cost);
}

BAREM_API void barem_analyze_product(
    const ProductInput* input,
    const TariffConfig* tariff,
    ProductResult* out_result
) {
    if (!input || !tariff || !out_result) return;
    memset(out_result, 0, sizeof(ProductResult));

    ProductInput safe_in;
    TariffConfig safe_t;
    sanitize_product(input, &safe_in);
    sanitize_tariff(tariff, &safe_t);

    evaluate_at_price(safe_in.sale_price, &safe_in, &safe_t, out_result);

    out_result->breakeven_price = solve_price_for_margin(&safe_in, &safe_t, 0.0);
    out_result->recommended_price = solve_price_for_margin(&safe_in, &safe_t, safe_in.target_margin);

    out_result->barem_trap_detected = 0;
    out_result->trap_optimal_price = 0.0;
    out_result->trap_extra_profit = 0.0;

    double candidate_caps[2] = { safe_t.tier1_limit, safe_t.tier2_limit };
    for (int i = 0; i < 2; i++) {
        if (candidate_caps[i] < 1.0) continue;
        double cap_price = floor(candidate_caps[i] * 10.0) / 10.0;
        if (safe_in.sale_price > candidate_caps[i] && safe_in.sale_price <= candidate_caps[i] * 1.35) {
            ProductResult cap_res;
            evaluate_at_price(cap_price, &safe_in, &safe_t, &cap_res);
            double extra = cap_res.net_profit - out_result->net_profit;
            if (extra >= 1.00 && extra > out_result->trap_extra_profit) {
                out_result->barem_trap_detected = 1;
                out_result->trap_optimal_price = round_kurus(cap_price);
                out_result->trap_extra_profit = round_kurus(extra);
            }
        }
    }

    if (out_result->net_profit < 0.0) {
        out_result->status_code = STATUS_LOSS;
    } else if (out_result->barem_trap_detected) {
        out_result->status_code = STATUS_BAREM_TRAP;
    } else if (out_result->net_margin_rate < 8.0) {
        out_result->status_code = STATUS_CRITICAL;
    } else {
        out_result->status_code = STATUS_HEALTHY;
    }
}

BAREM_API void barem_analyze_batch(
    const ProductInput* inputs,
    int32_t count,
    const TariffConfig* tariff,
    ProductResult* out_results
) {
    if (!inputs || !tariff || !out_results || count <= 0) return;
    int32_t safe_count = (count > BAREM_MAX_BATCH) ? BAREM_MAX_BATCH : count;
    for (int32_t i = 0; i < safe_count; i++) {
        barem_analyze_product(&inputs[i], tariff, &out_results[i]);
    }
}

BAREM_API void barem_simulate_price_curve(
    const ProductInput* base_input,
    const TariffConfig* tariff,
    double start_price,
    double step_price,
    int32_t steps,
    double* out_prices,
    double* out_profits,
    int32_t* out_tiers
) {
    if (!base_input || !tariff || !out_prices || !out_profits || !out_tiers || steps <= 0) return;
    int32_t safe_steps = (steps > BAREM_MAX_STEPS) ? BAREM_MAX_STEPS : steps;

    ProductInput safe_in;
    TariffConfig safe_t;
    sanitize_product(base_input, &safe_in);
    sanitize_tariff(tariff, &safe_t);

    double s_start = sanitize_double(start_price, 1.0, 5000000.0, 50.0);
    double s_step = sanitize_double(step_price, 0.01, 100000.0, 10.0);

    ProductResult tmp;
    for (int32_t i = 0; i < safe_steps; i++) {
        double p = round_kurus(s_start + (s_step * (double)i));
        evaluate_at_price(p, &safe_in, &safe_t, &tmp);
        out_prices[i] = p;
        out_profits[i] = tmp.net_profit;
        out_tiers[i] = tmp.barem_tier;
    }
}

/* Artik yil ve takvim gunu dogrulamasi */
static int is_valid_calendar_date(int y, int m, int d) {
    if (y < 2024 || y > 2150 || m < 1 || m > 12 || d < 1) return 0;
    static const int month_days[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    int max_d = month_days[m - 1];
    if (m == 2 && ((y % 4 == 0 && y % 100 != 0) || (y % 400 == 0))) {
        max_d = 29;
    }
    return (d <= max_d) ? 1 : 0;
}

static int32_t date_to_days(int32_t yyyymmdd) {
    int y = yyyymmdd / 10000;
    int m = (yyyymmdd / 100) % 100;
    int d = yyyymmdd % 100;
    if (m <= 2) { y -= 1; m += 12; }
    return 365 * y + y / 4 - y / 100 + y / 400 + (153 * (m - 3) + 2) / 5 + d - 1;
}

BAREM_API void barem_evaluate_service_window(
    int32_t expiry_yyyymmdd,
    int32_t today_yyyymmdd,
    LicenseStatus* out_status
) {
    if (!out_status) return;
    memset(out_status, 0, sizeof(LicenseStatus));

    int ey = expiry_yyyymmdd / 10000;
    int em = (expiry_yyyymmdd / 100) % 100;
    int ed = expiry_yyyymmdd % 100;

    int ty = today_yyyymmdd / 10000;
    int tm = (today_yyyymmdd / 100) % 100;
    int td = today_yyyymmdd % 100;

    if (!is_valid_calendar_date(ey, em, ed) || !is_valid_calendar_date(ty, tm, td)) {
        return;
    }

    int32_t rem = date_to_days(expiry_yyyymmdd) - date_to_days(today_yyyymmdd);
    out_status->is_valid = 1;
    out_status->expiry_yyyymmdd = expiry_yyyymmdd;
    out_status->days_remaining = rem;
    out_status->service_active = (rem >= 0) ? 1 : 0;
}
