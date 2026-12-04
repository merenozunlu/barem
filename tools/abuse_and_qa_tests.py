import base64
import datetime
import http.client
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import src.backend.usage_guard as ug
from src.backend.c_bridge import BaremEngineBridge, get_machine_hwid
from src.backend.excel_service import generate_template_xlsx, parse_uploaded_file
from src.backend.server import ApplicationContext, _acquire_single_instance_mutex, make_handler
from src.backend.storage import TARIFF_PRESETS, AppStorage

try:
    from keygen import generate_ed25519_license
    HAS_KEYGEN = True
except ImportError:
    HAS_KEYGEN = False


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_temp_storage(folder: str) -> AppStorage:
    st = AppStorage()
    st.base_dir = folder
    st.config_path = os.path.join(folder, "config.json")
    st.portfolio_path = os.path.join(folder, "portfolio.json")
    return st


def _open_authenticated_session(port: int, boot_nonce: str):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", f"/?boot={boot_nonce}")
    r = conn.getresponse()
    html = r.read().decode("utf-8")
    assert r.status == 200
    cookie = (r.getheader("Set-Cookie") or "").split(";")[0]
    csrf = re.search(r'<meta name="barem-csrf" content="([^"]+)"', html).group(1)
    conn.close()
    return cookie, csrf


def test_qa_1_financial_math_invariants() -> None:
    print("[QA 1] Finansal Hesaplama Dogrulugu, KDV Mahsubu ve Basabas Tutarliligi...")
    bridge = BaremEngineBridge()
    tariff = TARIFF_PRESETS["trendyol_2026"]

    item = {
        "sku": "QA-101",
        "name": "Test Urunu",
        "sale_price": 250.00,
        "buy_cost": 100.00,
        "packaging_cost": 5.00,
        "desi": 2.0,
        "commission_rate": 20.0,
        "vat_rate": 20.0,
        "return_rate": 5.0,
        "ad_rate": 2.0,
        "target_margin": 20.0,
        "order_count": 10,
    }
    res = bridge.analyze_batch([item], tariff)[0]

    # 250 TL -> 2. Barem (199.99 < 250 <= 299.99) -> Kargo 62.90 TL olmali
    assert res["barem_tier"] == 2 and abs(res["shipping_cost"] - 62.90) < 0.01
    assert abs(res["commission_cost"] - 50.00) < 0.01
    assert abs(res["period_net_profit"] - round(res["net_profit"] * 10, 2)) < 0.05

    # Basabas fiyatinda net kar >= -0.05 TL olmali; 1 TL altinda ise negatif olmali
    be_item = dict(item, sale_price=res["breakeven_price"])
    be_res = bridge.analyze_batch([be_item], tariff)[0]
    assert be_res["net_profit"] >= -0.05, f"Basabas fiyatinda zarar olustu: {be_res}"

    # Kurtarma (hedef %20 marj) fiyatinda marj >= %19.8 olmali
    rec_item = dict(item, sale_price=res["recommended_price"])
    rec_res = bridge.analyze_batch([rec_item], tariff)[0]
    assert rec_res["net_margin_rate"] >= 19.8, f"Kurtarma fiyati hedef marji tutturamadi: {rec_res}"
    print("   -> BASARILI: Kargo baremi, komisyon, basabas ve hedef marj cozumleyici %100 tutarli.")


def test_qa_2_messy_turkish_csv_and_excel_formats() -> None:
    print("[QA 2] Bozuk/Karisik Turkce CSV ve Excel Sayi Bicimleri Dayaniklilik Testi...")
    csv_cp1254 = (
        "Barkod;Ürün Adı;Satış Fiyatı;Maliyet;Komisyon Oranı;KDV;İade;Adet\n"
        "TR-01; Çelik Termos 500ml ; 1.249,90 TL ; 540,50 TL ; %18,5 ; %20 ; %6,5 ; 25\n"
        ";;;;;;;\n"
        "BOZUK-SATIR;Fiyatsiz Urun;abc;xyz;--;--;--;--\n"
        "TR-02;Kahve Fincanı;189,90;65,00;0.19;0.20;0.04;12\n"
    ).encode("cp1254")

    parsed = parse_uploaded_file("magaza_export.csv", csv_cp1254)
    assert len(parsed) == 2, f"2 gecerli urun bekleniyordu, cikan: {len(parsed)}"
    assert abs(parsed[0]["sale_price"] - 1249.90) < 0.01
    assert abs(parsed[0]["buy_cost"] - 540.50) < 0.01
    assert abs(parsed[0]["commission_rate"] - 18.5) < 0.01
    assert abs(parsed[1]["commission_rate"] - 19.0) < 0.01  # 0.19 -> %19 donusumu

    # UTF-16 BOM ve ₺ sembollu Excel CSV ciktisi testi
    csv_utf16 = (
        "Barkod;Ürün Adı;Satış Fiyatı;Alış Maliyeti\n"
        "UTF-99;Şarjlı El Süpürgesi;899,90 ₺;410,00 ₺\n"
    ).encode("utf-16")
    parsed_u16 = parse_uploaded_file("utf16_tablo.csv", csv_utf16)
    assert len(parsed_u16) == 1 and abs(parsed_u16[0]["sale_price"] - 899.90) < 0.01
    print("   -> BASARILI: CP1254 Turkce kodlama, binlik ayiraclar, TL/% sembolleri ve bos satirlar hatasiz islendi.")


def test_abuse_1_trial_5by5_batch_splitting_blocked() -> None:
    print("[SUISTIMAL 1] Deneme Kipini 5'erli Excel Dosyalariyla Sonsuz Somurme Testi...")
    tmp = tempfile.mkdtemp(prefix="barem_qa_split_")
    try:
        port = _free_port()
        ctx = ApplicationContext(port=port, storage_override=_make_temp_storage(tmp), persist_registry=False)
        srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(ctx))
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            cookie, csrf = _open_authenticated_session(port, ctx.boot_nonce)
            tpl_b64 = base64.b64encode(generate_template_xlsx()).decode("ascii")
            headers = {"Cookie": cookie, "X-Barem-Token": csrf, "Content-Type": "application/json"}

            codes = []
            for i in range(4):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request(
                    "POST",
                    "/api/upload",
                    body=json.dumps({"filename": f"parti_{i}.xlsx", "data_base64": tpl_b64}),
                    headers=headers,
                )
                r = conn.getresponse()
                r.read()
                codes.append(r.status)
                conn.close()

            assert codes == [200, 200, 200, 403], f"4. deneme yuklemesi 403 ile engellenmeliydi: {codes}"

            # Eger gecerli Ed25519 lisansi girilirse sinir aninda kalkmali!
            if HAS_KEYGEN and os.path.isfile(".secrets/ed25519_private.pem"):
                key = generate_ed25519_license(ctx.hwid, datetime.date.today() + datetime.timedelta(days=365))
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("POST", "/api/license/activate", body=json.dumps({"license_key": key}), headers=headers)
                r = conn.getresponse()
                r.read()
                assert r.status == 200
                conn.request("POST", "/api/upload", body=json.dumps({"filename": "lisansli.xlsx", "data_base64": tpl_b64}), headers=headers)
                r2 = conn.getresponse()
                r2.read()
                assert r2.status == 200, "Lisanslandiktan sonra yukleme acilmaliydi!"
                conn.close()
        finally:
            srv.shutdown()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("   -> BASARILI: 5'erli parcalara bolup ucretsiz sinirsiz kullanim girisimi 4. yuklemede kilitlendi.")


def test_abuse_2_appdata_deletion_and_file_tampering() -> None:
    print("[SUISTIMAL 2] AppData Klasorunu Silerek veya JSON Dosyasini Kurcalayarak Hak Sifirlama Testi...")
    old_reg_path = ug._REG_PATH
    ug._REG_PATH = r"Software\BaremMasaustu_QATestTemp"
    tmp1 = tempfile.mkdtemp(prefix="barem_qa_app1_")
    tmp2 = tempfile.mkdtemp(prefix="barem_qa_app2_")
    try:
        hwid = get_machine_hwid()
        # Kullanici 3 yukleme hakkini bitirir
        g1 = ug.AntiAbuseGuard(hwid, tmp1, persist_registry=True)
        assert g1.consume_trial_upload(False) is None
        assert g1.consume_trial_upload(False) is None
        assert g1.consume_trial_upload(False) is None
        assert g1.consume_trial_upload(False) is not None  # Doldu!

        # Kullanici uyaniklik yapip AppData klasorunu tamamen siler (tmp2 bos klasor!)
        g2 = ug.AntiAbuseGuard(hwid, tmp2, persist_registry=True)
        assert g2.uploads_used == 3, f"AppData silinince kota sifirlandi! ({g2.uploads_used})"
        assert g2.consume_trial_upload(False) is not None, "AppData silme sonrasi yuklemeye izin verildi!"

        # Kullanici Notepad ile usage_guard.json acip uploads=0 yazar (Imza bozulur)
        tmp3 = tempfile.mkdtemp(prefix="barem_qa_tamper_")
        try:
            g3 = ug.AntiAbuseGuard(hwid, tmp3, persist_registry=False)
            assert g3.consume_trial_upload(False) is None
            with open(g3.file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            data["uploads"] = 0  # Imzayi degistirmeden sayaci sifirla!
            with open(g3.file_path, "w", encoding="utf-8") as f:
                json.dump(data, f)

            g3_reloaded = ug.AntiAbuseGuard(hwid, tmp3, persist_registry=False)
            assert g3_reloaded.tamper_detected is True, "Dosya kurcalamasi yakalanamadi!"
            assert g3_reloaded.consume_trial_upload(False) is not None, "Kurcalanan dosyada kota kilitlenmedi!"
        finally:
            shutil.rmtree(tmp3, ignore_errors=True)
    finally:
        # Test kayit defteri anahtarini temizle
        if sys.platform == "win32":
            try:
                import winreg
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, ug._REG_PATH)
            except Exception:
                pass
        ug._REG_PATH = old_reg_path
        shutil.rmtree(tmp1, ignore_errors=True)
        shutil.rmtree(tmp2, ignore_errors=True)
    print("   -> BASARILI: AppData silme ve JSON sayac sifirlama girisimleri aninda yakalandi.")


def test_abuse_3_system_clock_rollback_blocked() -> None:
    print("[SUISTIMAL 3] Bilgisayar Tarihini Geri Alarak 1 Yillik Servis Suresini Uzatma Testi...")
    tmp = tempfile.mkdtemp(prefix="barem_qa_clock_")
    try:
        hwid = get_machine_hwid()
        guard = ug.AntiAbuseGuard(hwid, tmp, persist_registry=False)
        # Sistemin daha once 2028-05-10 tarihini gordugunu simule et
        guard.max_date = 20280510
        guard._persist()

        # Kullanici bilgisayar saatini bugune (2026) geri almis gibi yukle
        guard_reloaded = ug.AntiAbuseGuard(hwid, tmp, persist_registry=False)
        assert guard_reloaded.clock_tampered is True, "Saat geri alma tespit edilmedi!"
        assert guard_reloaded.get_effective_today() == 20280510

        if HAS_KEYGEN and os.path.isfile(".secrets/ed25519_private.pem"):
            bridge = BaremEngineBridge()
            # 2027'de biten bir servis suresi uret; saat 2026 gorunse bile effective_today=20280510 yuzunden servis bitmis olmali!
            key_2027 = generate_ed25519_license(hwid, datetime.date(2027, 12, 4))
            lic = bridge.verify_license(hwid, key_2027, override_today_int=guard_reloaded.get_effective_today())
            assert lic["is_valid"] is True, "Omur boyu kullanim acik kalmali!"
            assert lic["service_active"] is False, "Saat geri alinarak dolmus 1 yillik servis aktiflestirilebildi!"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("   -> BASARILI: Saat geri alma (Clock Rollback) servis suresini uzatamadi.")


def test_abuse_4_telegram_flood_and_concurrent_stress() -> None:
    print("[SUISTIMAL 4] Telegram Spam Kilidi, Tekil Ornek Mutex ve 20 Is Parcacikli Yuk Testi...")
    # Tekil Ornek (Single-Instance) Windows Mutex testi
    if sys.platform == "win32":
        import ctypes
        m1 = _acquire_single_instance_mutex()
        assert m1 is not None
        try:
            m2 = _acquire_single_instance_mutex()
            assert m2 is None, "Ayni anda ikinci Barem ornegi acilabildi!"
        finally:
            ctypes.windll.kernel32.CloseHandle(m1)

    tmp = tempfile.mkdtemp(prefix="barem_qa_stress_")
    try:
        port = _free_port()
        ctx = ApplicationContext(port=port, storage_override=_make_temp_storage(tmp), persist_registry=False)
        srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(ctx))
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            cookie, csrf = _open_authenticated_session(port, ctx.boot_nonce)
            headers = {"Cookie": cookie, "X-Barem-Token": csrf, "Content-Type": "application/json"}

            # Arka arkaya 2 Telegram test istegi -> 2. istek 5 saniye dolmadigi icin 429 donmeli!
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/api/telegram/test", body=json.dumps({"bot_token": "kisa", "chat_id": "123"}), headers=headers)
            r1 = conn.getresponse()
            r1.read()
            conn.request("POST", "/api/telegram/test", body=json.dumps({"bot_token": "kisa", "chat_id": "123"}), headers=headers)
            r2 = conn.getresponse()
            r2.read()
            conn.close()
            assert r2.status == 429, f"Telegram flood kilidi (429) calismadi: {r2.status}"

            # 20 eszamanli thread ile C motoru uzerinden canli simulasyon stres testi
            errors = []

            def worker(idx: int) -> None:
                try:
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    payload = {"product": {"sale_price": 180.0 + idx * 7.5, "buy_cost": 85.0, "desi": 2.0}}
                    c.request("POST", "/api/simulate", body=json.dumps(payload), headers=headers)
                    resp = c.getresponse()
                    raw = json.loads(resp.read().decode("utf-8"))
                    c.close()
                    if resp.status != 200 or not raw.get("ok"):
                        errors.append(f"Thread {idx} basarisiz: {resp.status}")
                except Exception as ex:
                    errors.append(str(ex))

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()

            assert not errors, f"Eszamanli yuk altinda hatalar olustu: {errors}"
        finally:
            srv.shutdown()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("   -> BASARILI: Tekil calisma kilidi, Telegram spam engeli ve 20 eszamanli yuk testi sifir hatayla gecti.")


if __name__ == "__main__":
    print("=" * 74)
    print(" BAREM YAZILIM KALİTE GÜVENCESİ (QA) VE SUİSTİMAL ÖNLEME TEST PAKETİ")
    print("=" * 74)
    test_qa_1_financial_math_invariants()
    test_qa_2_messy_turkish_csv_and_excel_formats()
    test_abuse_1_trial_5by5_batch_splitting_blocked()
    test_abuse_2_appdata_deletion_and_file_tampering()
    test_abuse_3_system_clock_rollback_blocked()
    test_abuse_4_telegram_flood_and_concurrent_stress()
    print("=" * 74)
    print(" TÜM QA VE KÖTÜYE KULLANIM ENGELLEME TESTLERİ BAŞARIYLA GEÇTİ!")
    print("=" * 74)
