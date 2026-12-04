import datetime
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

try:
    from keygen import generate_ed25519_license
    HAS_LOCAL_KEYGEN = True
except ImportError:
    HAS_LOCAL_KEYGEN = False
from src.backend.c_bridge import BaremEngineBridge, get_machine_hwid
from src.backend.excel_service import (
    export_analysis_xlsx,
    generate_template_xlsx,
    get_sample_dataset,
    parse_uploaded_file,
)
from src.backend.storage import TARIFF_PRESETS


def run_tests() -> None:
    print("1) C Motoru ve Barem Tuzagi Testi...")
    bridge = BaremEngineBridge()
    tariff = TARIFF_PRESETS["trendyol_2026"]
    samples = get_sample_dataset()
    analyzed = bridge.analyze_batch(samples, tariff)
    assert len(analyzed) == len(samples)
    first = analyzed[0]
    assert first["barem_trap_detected"] is True and first["trap_extra_profit"] > 0
    print(f"   [OK] {first['sku']} barem tuzagi yakalandi: {first['sale_price']} TL -> {first['trap_optimal_price']} TL (+{first['trap_extra_profit']} TL/ad)")

    print("2) Ed25519 Cevrimdisi Lisans ve 1 Yil Servis Testi...")
    hwid = get_machine_hwid()
    if HAS_LOCAL_KEYGEN and os.path.isfile(".secrets/ed25519_private.pem"):
        exp_active = datetime.date.today() + datetime.timedelta(days=365)
        key_active = generate_ed25519_license(hwid, exp_active)
        v_ok = bridge.verify_license(hwid, key_active)
        assert v_ok["is_valid"] is True and v_ok["service_active"] is True and v_ok["days_remaining"] == 365
        assert bridge.verify_license("ZZZZ-9999", key_active)["is_valid"] is False

        exp_past = datetime.date.today() - datetime.timedelta(days=15)
        key_past = generate_ed25519_license(hwid, exp_past)
        v_past = bridge.verify_license(hwid, key_past)
        assert v_past["is_valid"] is True and v_past["service_active"] is False
        print(f"   [OK] Cihaz Kodu: {hwid} | Ed25519 Anahtari Dogrulandi.")
    else:
        assert bridge.verify_license(hwid, "BRM-SAHTE-ANAHTAR")["is_valid"] is False
        print(f"   [OK] Cihaz Kodu: {hwid} | Sahte anahtar reddedildi (Acik anahtar dogrulamasi aktif).")

    print("3) Excel (.xlsx) Okuma ve Rapor Uretimi Testi...")
    tpl_bytes = generate_template_xlsx()
    parsed = parse_uploaded_file("sablon.xlsx", tpl_bytes)
    assert len(parsed) == 3
    rep_bytes = export_analysis_xlsx(analyzed, "Test Magazasi")
    assert len(rep_bytes) > 3000
    print(f"   [OK] Sablon okuma ({len(parsed)} urun) ve Kurtarma Raporu ({len(rep_bytes)} bayt) basarili.")


if __name__ == "__main__":
    run_tests()
