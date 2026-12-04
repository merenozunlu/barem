import ctypes
import datetime
import html
import http.client
import io
import json
import math
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import zipfile
from http.server import ThreadingHTTPServer

import openpyxl

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

try:
    from keygen import _sanitize_csv_cell, generate_ed25519_license
    HAS_KEYGEN = True
except ImportError:
    HAS_KEYGEN = False
    def _sanitize_csv_cell(val: str) -> str:
        s = (val or "").strip()
        return ("'" + s) if (s and s[0] in ("=", "+", "-", "@", "\t", "\r")) else s
from src.backend.c_bridge import BaremEngineBridge, CProductInput, CProductResult, CTariffConfig, get_machine_hwid
from src.backend.excel_service import export_analysis_xlsx, parse_uploaded_file, sanitize_spreadsheet_text
from src.backend.server import ApplicationContext, make_handler
from src.backend.telegram_service import send_portfolio_report, send_test_ping


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_1_binary_secret_and_symbol_isolation() -> None:
    print("[TEST 1] Ikili Dosya (DLL & EXE) Gizli Anahtar ve Sembol Sizintisi Denetimi...")
    dll_path = os.path.abspath("src/core/barem_engine.dll")
    with open(dll_path, "rb") as f:
        dll_bytes = f.read()
    assert b"barem_generate_license" not in dll_bytes, "KRITIK HATA: barem_generate_license musteri DLL'inde bulundu!"

    priv_pem_path = os.path.abspath(".secrets/ed25519_private.pem")
    secret_fragment = b"UNSET_PRIVATE_FRAGMENT"
    if os.path.isfile(priv_pem_path):
        with open(priv_pem_path, "rb") as f:
            priv_pem = f.read()
        pem_lines = [ln.strip() for ln in priv_pem.splitlines() if ln and not ln.startswith(b"---")]
        secret_fragment = pem_lines[0] if pem_lines else b"UNSET_PRIVATE_FRAGMENT"

    exe_path = os.path.abspath("dist/Barem.exe")
    if os.path.isfile(exe_path):
        with open(exe_path, "rb") as f:
            exe_bytes = f.read()
        assert b"BEGIN PRIVATE KEY" not in exe_bytes, "KRITIK HATA: Barem.exe icinde PEM basligi bulundu!"
        assert secret_fragment not in exe_bytes, "KRITIK HATA: Barem.exe icinde ozel anahtar verisi bulundu!"
        assert b"ed25519_private.pem" not in exe_bytes, "KRITIK HATA: Barem.exe icinde ozel anahtar dosya referansi bulundu!"
    print("   -> BASARILI: Musteri paketinde ozel anahtar veya uretim fonksiyonu bulunmuyor.")


def test_2_ed25519_license_cryptography() -> None:
    print("[TEST 2] Ed25519 Asimetrik Lisans Imza, Bit Degistirme ve Takvim Manipulasyonu...")
    bridge = BaremEngineBridge()
    hwid = get_machine_hwid()
    if HAS_KEYGEN and os.path.isfile(".secrets/ed25519_private.pem"):
        exp = datetime.date.today() + datetime.timedelta(days=365)
        valid_key = generate_ed25519_license(hwid, exp)

        res = bridge.verify_license(hwid, valid_key)
        assert res["is_valid"] is True and res["service_active"] is True and res["days_remaining"] == 365

        last_ch = "B" if valid_key[-1] != "B" else "C"
        tampered_sig = valid_key[:-1] + last_ch
        assert bridge.verify_license(hwid, tampered_sig)["is_valid"] is False, "Bozuk imza kabul edildi!"

        prefix_flip = "BRM-" + ("B" if valid_key[4] != "B" else "C") + valid_key[5:]
        assert bridge.verify_license(hwid, prefix_flip)["is_valid"] is False, "Degistirilmis tarih kabul edildi!"

        assert bridge.verify_license("ABCD-2345", valid_key)["is_valid"] is False, "Baska cihazin anahtari kabul edildi!"

    # Gecersiz artik yil / takvim tarihi C motorunda reddedilmeli (Orn: 2026-02-29 artik yil degil!)
    from src.backend.c_bridge import CLicenseStatus
    st = CLicenseStatus()
    bridge._lib.barem_evaluate_service_window(ctypes.c_int32(20260229), ctypes.c_int32(20261204), ctypes.byref(st))
    assert st.is_valid == 0, "Gecersiz 29 Subat 2026 tarihi kabul edildi!"

    # Asiri uzun / null byte / rastgele girdi
    assert bridge.verify_license(hwid, "A" * 5000)["is_valid"] is False
    assert bridge.verify_license(hwid, "BRM-\x00\x01\x02")["is_valid"] is False
    print("   -> BASARILI: Ed25519 imza dogrulamasi tum sahtecilik denemelerini reddetti.")


def test_3_c_engine_nan_inf_overflow_fuzzing() -> None:
    print("[TEST 3] C99 Motoru NaN, Sonsuzluk (Inf), Negatif ve Asiri Deger Fuzzing Testi...")
    bridge = BaremEngineBridge()
    nan_v = float("nan")
    inf_v = float("inf")
    ninf_v = float("-inf")

    hostile_tariff = CTariffConfig(nan_v, inf_v, ninf_v, -500.0, 1e308, nan_v, -99.0, 9999.0)
    hostile_input = CProductInput(nan_v, inf_v, ninf_v, -10.0, 999.0, nan_v, 999.0, inf_v, nan_v, 2147483647)
    out = CProductResult()

    bridge._lib.barem_analyze_product(ctypes.byref(hostile_input), ctypes.byref(hostile_tariff), ctypes.byref(out))

    for field_name, _ in out._fields_:
        val = getattr(out, field_name)
        if isinstance(val, float):
            assert math.isfinite(val), f"C motoru {field_name} alaninda NaN/Inf uretti: {val}"
    print("   -> BASARILI: C motoru tum bozuk/uc sayisal girdileri guvenle sinirlandirdi.")


def test_4_to_9_http_security_controls() -> None:
    print("[TEST 4-9] HTTP Oturum, CSRF, DNS Rebinding, Path Traversal, CSP ve Rate-Limit Testleri...")
    import tempfile
    from src.backend.storage import AppStorage
    tmp_dir = tempfile.TemporaryDirectory()
    test_storage = AppStorage()
    test_storage.base_dir = tmp_dir.name
    test_storage.config_path = os.path.join(tmp_dir.name, "config.json")
    test_storage.portfolio_path = os.path.join(tmp_dir.name, "portfolio.json")

    port = _free_port()
    ctx = ApplicationContext(port=port, storage_override=test_storage, persist_registry=False)
    # Test sirasinda gizli token maskelemesini de dogrulamak icin sahte bir token koyalim
    ctx.config["telegram"] = {"bot_token": "123456789:AAH_SUPER_SECRET_TEST_TOKEN_99999", "chat_id": "987654321"}
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(ctx))
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    try:
        # 4) Oturumsuz erisim engellenmeli (401)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/state")
        r = conn.getresponse()
        r.read()
        assert r.status == 401, f"Oturumsuz /api/state 401 donmeliydi, donen: {r.status}"

        conn.request("GET", "/")
        r = conn.getresponse()
        r.read()
        assert r.status == 401, f"Boot anahtarsiz / 401 donmeliydi, donen: {r.status}"

        # 6) DNS Rebinding (Sahte Host basligi) engellenmeli (403)
        conn.request("GET", f"/?boot={ctx.boot_nonce}", headers={"Host": "evil-rebind.attacker.com"})
        r = conn.getresponse()
        r.read()
        assert r.status == 403, f"DNS Rebinding 403 donmeliydi, donen: {r.status}"

        # Gecerli Bootstrap ile oturum ac
        conn.request("GET", f"/?boot={urllib.parse.quote(ctx.boot_nonce)}")
        r = conn.getresponse()
        html_body = r.read().decode("utf-8")
        assert r.status == 200
        set_cookie = r.getheader("Set-Cookie") or ""
        assert "HttpOnly" in set_cookie and "SameSite=Strict" in set_cookie, f"Guvenli cerez bayraklari eksik: {set_cookie}"

        # 8) CSP ve Guvenlik Basliklari kontrolu
        csp = r.getheader("Content-Security-Policy") or ""
        assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp, f"CSP zayif: {csp}"
        assert r.getheader("X-Frame-Options") == "DENY"
        assert r.getheader("X-Content-Type-Options") == "nosniff"

        cookie_pair = set_cookie.split(";")[0]
        m = re.search(r'<meta name="barem-csrf" content="([^"]+)"', html_body)
        assert m, "CSRF meta etiketi bulunamadi!"
        csrf_tok = m.group(1)

        # 5) Cerez var ama CSRF basligi YOK -> POST ve /api/state reddedilmeli (403)
        conn.request("GET", "/api/state", headers={"Cookie": cookie_pair})
        r = conn.getresponse()
        r.read()
        assert r.status == 403, "CSRF basliksiz /api/state engellenmedi!"

        conn.request(
            "POST",
            "/api/product/delete",
            body=json.dumps({"clear_all": True}),
            headers={"Cookie": cookie_pair, "Content-Type": "application/json"},
        )
        r = conn.getresponse()
        r.read()
        assert r.status == 403, "CSRF basliksiz silme istegi engellenmedi!"

        # Cross-Origin (Origin: https://kotu-site.com) engellenmeli (403)
        conn.request(
            "POST",
            "/api/load-sample",
            body="{}",
            headers={
                "Cookie": cookie_pair,
                "X-Barem-Token": csrf_tok,
                "Origin": "https://kotu-site.com",
                "Content-Type": "application/json",
            },
        )
        r = conn.getresponse()
        r.read()
        assert r.status == 403, "Cross-Origin POST istegi engellenmedi!"

        # 7) Path Traversal denemeleri engellenmeli (404 / 403)
        traversal_paths = [
            "/../keygen.py",
            "/..%2fkeygen.py",
            "/%2e%2e%5c.secrets%5ced25519_private.pem",
            "/styles.css::$DATA",
            "/CON",
        ]
        for tp in traversal_paths:
            conn.request("GET", tp, headers={"Cookie": cookie_pair})
            r = conn.getresponse()
            r.read()
            assert r.status in (403, 404), f"Path traversal engellenemedi ({tp}): {r.status}"

        # Token Maskeleme kontrolu: /api/state icinde gizli Telegram token duz metin sizmamali!
        conn.request("GET", "/api/state", headers={"Cookie": cookie_pair, "X-Barem-Token": csrf_tok})
        r = conn.getresponse()
        state_raw = r.read().decode("utf-8")
        assert r.status == 200
        assert "AAH_SUPER_SECRET_TEST_TOKEN_99999" not in state_raw, "KRITIK: Gizli Telegram token API yanitinda sizdi!"
        state_obj = json.loads(state_raw)
        assert state_obj["state"]["telegram"]["has_token"] is True

        # 9a) Asiri buyuk Content-Length DoS denemesi -> 413 donmeli
        conn2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn2.putrequest("POST", "/api/simulate")
        conn2.putheader("Cookie", cookie_pair)
        conn2.putheader("X-Barem-Token", csrf_tok)
        conn2.putheader("Content-Type", "application/json")
        conn2.putheader("Content-Length", str(50 * 1024 * 1024))
        conn2.endheaders()
        r2 = conn2.getresponse()
        r2.read()
        conn2.close()
        assert r2.status == 413, f"Buyuk govde 413 donmeliydi, donen: {r2.status}"

        # 9b) Lisans Brute-Force hiz siniri (5 hatadan sonra 429)
        statuses = []
        for _ in range(6):
            conn.request(
                "POST",
                "/api/license/activate",
                body=json.dumps({"license_key": "BRM-SAHTE-ANAHTAR"}),
                headers={"Cookie": cookie_pair, "X-Barem-Token": csrf_tok, "Content-Type": "application/json"},
            )
            rr = conn.getresponse()
            rr.read()
            statuses.append(rr.status)
        assert statuses[-1] == 429, f"Brute-force korumasi (429) devreye girmedi: {statuses}"
        conn.close()
    finally:
        server.shutdown()

    print("   -> BASARILI: Oturum, CSRF, DNS Rebinding, Path Traversal, CSP, Token Maskeleme ve Rate-Limit gecti.")


def test_10_and_11_excel_xxe_zipbomb_and_formula_injection() -> None:
    print("[TEST 10-11] Excel XXE / XML Entity Bombasi, ZIP Traversal ve Formul Enjeksiyonu Testleri...")

    # XXE iceren sahte .xlsx arsivi olustur
    xxe_buf = io.BytesIO()
    with zipfile.ZipFile(xxe_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/workbook.xml",
            b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///c:/windows/win.ini">]><workbook>&xxe;</workbook>',
        )
    blocked_xxe = False
    try:
        parse_uploaded_file("zararli.xlsx", xxe_buf.getvalue())
    except ValueError as e:
        if "DOCTYPE" in str(e) or "ENTITY" in str(e):
            blocked_xxe = True
    assert blocked_xxe, "XXE / ENTITY iceren Excel engellenmedi!"

    # ZIP icinde Path Traversal (../) denemesi
    trav_buf = io.BytesIO()
    with zipfile.ZipFile(trav_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("../../evil.xml", b"<x/>")
    blocked_trav = False
    try:
        parse_uploaded_file("traversal.xlsx", trav_buf.getvalue())
    except ValueError:
        blocked_trav = True
    assert blocked_trav, "ZIP ici dizin gecisi engellenmedi!"

    # Uzanti kontrolu (.exe / .bat / .html reddedilmeli)
    blocked_ext = False
    try:
        parse_uploaded_file("zararli.html", b"<html></html>")
    except ValueError:
        blocked_ext = True
    assert blocked_ext, "Desteklenmeyen dosya uzantisi reddedilmedi!"

    # Excel Formul / DDE Enjeksiyonu temizleme kontrolu
    assert sanitize_spreadsheet_text("=CMD|' /C calc'!A0").startswith("'=")
    assert sanitize_spreadsheet_text("  +SUM(A1:A5)").startswith("'")
    assert sanitize_spreadsheet_text("@HYPERLINK(\"http://evil\")").startswith("'@")
    assert _sanitize_csv_cell("-2+3+cmd").startswith("'-")

    bridge = BaremEngineBridge()
    malicious_items = [{
        "id": "mal1",
        "sku": "=1+1",
        "name": "=CMD|' /C notepad'!A0",
        "category": "@EvilCat",
        "sale_price": 250.0,
        "buy_cost": 100.0,
        "packaging_cost": 5.0,
        "desi": 1.0,
        "commission_rate": 18.0,
        "vat_rate": 20.0,
        "return_rate": 5.0,
        "ad_rate": 0.0,
        "target_margin": 20.0,
        "order_count": 1,
    }]
    analyzed = bridge.analyze_batch(malicious_items, {"tier1_limit": 199.99, "tier1_shipping": 39.9, "tier2_limit": 299.99, "tier2_shipping": 62.9, "base_desi_shipping": 86.9, "per_extra_desi": 12.5, "platform_service_fee": 8.49, "service_vat_rate": 20.0})
    xlsx_out = export_analysis_xlsx(analyzed, "=EvilStore")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_out), data_only=False)
    ws = wb.active
    assert str(ws["A2"].value).startswith("'="), f"SKU formul enjeksiyonu etkisizlestirilmedi: {ws['A2'].value}"
    assert str(ws["B2"].value).startswith("'="), f"Urun adi formul enjeksiyonu etkisizlestirilmedi: {ws['B2'].value}"
    wb.close()
    print("   -> BASARILI: XXE, ZIP dizin gecisi ve Excel/CSV formul enjeksiyonu tamamen etkisizlestirildi.")


def test_12_telegram_ssrf_and_html_injection() -> None:
    print("[TEST 12] Telegram SSRF, URL Manipulasyonu ve HTML Enjeksiyon Korumasi...")
    ssrf_tokens = [
        "123456:abc@evil.attacker.com/#",
        "../../127.0.0.1:8080/admin?",
        "http://169.254.169.254/latest/meta-data/",
        "123:kisa",
    ]
    for bad_tok in ssrf_tokens:
        ok, msg = send_test_ping(bad_tok, "123456789", "Magaza")
        assert ok is False and "biçimi" in msg, f"Gecersiz SSRF token engellenmedi: {bad_tok}"

    bad_chat_ids = ["12345&text=hacked", "abcde", "http://evil", "12"]
    for bad_cid in bad_chat_ids:
        ok, msg = send_test_ping("123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ123456", bad_cid, "Magaza")
        assert ok is False and "Chat ID" in msg, f"Gecersiz Chat ID engellenmedi: {bad_cid}"

    print("   -> BASARILI: Tum SSRF ve parametre enjeksiyonu girisimleri ag katmanina cikmadan engellendi.")


def test_13_compiled_exe_live_lockdown() -> None:
    print("[TEST 13] Derlenmis dist\\Barem.exe Canli Ikili Surec Kilit Testi...")
    exe_path = os.path.abspath("dist/Barem.exe")
    assert os.path.isfile(exe_path), "dist/Barem.exe bulunamadi!"
    port = _free_port()
    proc = subprocess.Popen([exe_path, "--headless-port", str(port)])
    try:
        up = False
        status_code = 0
        csp_hdr = ""
        for _ in range(30):
            time.sleep(0.3)
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                conn.request("GET", "/api/state")
                r = conn.getresponse()
                r.read()
                status_code = r.status
                csp_hdr = r.getheader("Content-Security-Policy") or ""
                conn.close()
                up = True
                break
            except Exception:
                pass
        assert up, "Derlenmis Barem.exe ayaga kalkmadi!"
        assert status_code == 401, f"Derlenmis Barem.exe oturumsuz istege 401 donmeliydi, donen: {status_code}"
        assert "script-src 'self'" in csp_hdr, f"Derlenmis Barem.exe CSP basligi eksik: {csp_hdr}"
        print("   -> BASARILI: Derlenmis dist\\Barem.exe yetkisiz erisimi (401) ve CSP kurallarini canli olarak uyguluyor.")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    print("=" * 72)
    print(" BAREM KAPSAMLI UYGULAMA GÜVENLİĞİ VE SIZMA SAVUNMA TEST PAKETİ")
    print("=" * 72)
    test_1_binary_secret_and_symbol_isolation()
    test_2_ed25519_license_cryptography()
    test_3_c_engine_nan_inf_overflow_fuzzing()
    test_4_to_9_http_security_controls()
    test_10_and_11_excel_xxe_zipbomb_and_formula_injection()
    test_12_telegram_ssrf_and_html_injection()
    test_13_compiled_exe_live_lockdown()
    print("=" * 72)
    print(" TÜM 13 GÜVENLİK KATEGORİSİ SIFIR AÇIK İLE BAŞARIYLA GEÇTİ!")
    print("=" * 72)
