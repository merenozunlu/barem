import base64
import hmac
import http.cookies
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

from src.backend.c_bridge import BaremEngineBridge, get_machine_hwid, resource_path, safe_float
from src.backend.excel_service import (
    export_analysis_xlsx,
    generate_template_xlsx,
    get_sample_dataset,
    parse_uploaded_file,
)
from src.backend.storage import TARIFF_PRESETS, AppStorage, get_app_data_dir, mask_secret_token
from src.backend.telegram_service import send_portfolio_report, send_test_ping
from src.backend.usage_guard import AntiAbuseGuard

DEMO_MAX_PRODUCTS = 5
MAX_JSON_BODY_BYTES = 14 * 1024 * 1024  # 14 MB ust sinir (Bellek DoS korumasi)
ALLOWED_STATIC_FILES = {
    "index.html": "text/html; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
}

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'none'"
)


class PayloadTooLargeError(Exception):
    pass


class ApplicationContext:
    def __init__(self, port: int, storage_override: Optional[AppStorage] = None, persist_registry: bool = True) -> None:
        self.lock = threading.Lock()
        self.port = port
        self.allowed_hosts = {f"127.0.0.1:{port}"}

        # Kriptografik oturum ve CSRF anahtarlari (Her baslatmada rastgele 256-bit uretilir)
        self.boot_nonce = secrets.token_urlsafe(32)
        self.session_cookie = secrets.token_urlsafe(32)
        self.csrf_token = secrets.token_urlsafe(32)

        self.engine = BaremEngineBridge()
        self.storage = storage_override or AppStorage()
        self.hwid = get_machine_hwid()
        self.guard = AntiAbuseGuard(self.hwid, self.storage.base_dir, persist_registry=persist_registry)
        self.config = self.storage.load_config()
        self.items = self.storage.load_portfolio()
        if not self.items:
            self.items = get_sample_dataset()
            self.storage.save_portfolio(self.items)

        self.last_activity = time.time()
        self.close_requested_at: Optional[float] = None
        self.should_exit = False

        # Lisans denemelerine ve Telegram flood saldirilarina karsi hiz siniri
        self.failed_license_attempts = 0
        self.license_lockout_until = 0.0
        self.last_telegram_at = 0.0

    def get_license_info(self) -> Dict[str, Any]:
        key = (self.config.get("license_key") or "").strip()
        effective_today = self.guard.get_effective_today()
        info = self.engine.verify_license(self.hwid, key, override_today_int=effective_today)
        info["masked_key"] = key if key else ""
        info["clock_tampered"] = self.guard.clock_tampered
        info["trial_quota"] = self.guard.get_trial_quota_info()
        return info

    def build_full_state(self) -> Dict[str, Any]:
        lic = self.get_license_info()
        tariff = self.config.get("tariff", TARIFF_PRESETS["trendyol_2026"])

        visible_items = self.items if lic["is_valid"] else self.items[:DEMO_MAX_PRODUCTS]
        hidden_demo_count = max(0, len(self.items) - len(visible_items))

        analyzed = self.engine.analyze_batch(visible_items, tariff)

        total_rev = sum(x["period_revenue"] for x in analyzed)
        period_net = sum(x["period_net_profit"] for x in analyzed)
        total_deductions_period = sum(
            (x["shipping_cost"] + x["commission_cost"] + x["service_fee"] + x["return_bleed_cost"] + x["ad_cost"]) * x["order_count"]
            for x in analyzed
        )
        loss_items = [x for x in analyzed if x["status_key"] == "ZARARDA"]
        trap_items = [x for x in analyzed if x["barem_trap_detected"]]
        critical_items = [x for x in analyzed if x["status_key"] == "KRITIK"]

        recoverable_potential = 0.0
        for x in analyzed:
            if x["barem_trap_detected"]:
                recoverable_potential += x["trap_extra_profit"] * x["order_count"]
            elif x["net_profit"] < 0:
                recoverable_potential += abs(x["net_profit"]) * x["order_count"]

        summary = {
            "total_products": len(analyzed),
            "hidden_demo_count": hidden_demo_count,
            "total_orders": sum(x["order_count"] for x in analyzed),
            "period_revenue": round(total_rev, 2),
            "period_net_profit": round(period_net, 2),
            "period_deductions": round(total_deductions_period, 2),
            "avg_margin": round((period_net / total_rev * 100.0), 2) if total_rev > 0 else 0.0,
            "loss_count": len(loss_items),
            "trap_count": len(trap_items),
            "critical_count": len(critical_items),
            "healthy_count": sum(1 for x in analyzed if x["status_key"] == "SAGLIKLI"),
            "recoverable_potential": round(recoverable_potential, 2),
        }

        raw_tg_token = self.config.get("telegram", {}).get("bot_token", "")
        return {
            "store_name": self.config.get("store_name", "Mağazam"),
            "default_target_margin": self.config.get("default_target_margin", 20.0),
            "active_preset": self.config.get("active_preset", "trendyol_2026"),
            "tariff": tariff,
            "presets": TARIFF_PRESETS,
            "license": lic,
            "demo_limit": DEMO_MAX_PRODUCTS,
            "telegram": {
                # Gizli Bot Token duz metin olarak DOM'a asla gonderilmez!
                "has_token": bool(raw_tg_token),
                "masked_token": mask_secret_token(raw_tg_token),
                "chat_id": self.config.get("telegram", {}).get("chat_id", ""),
            },
            "summary": summary,
            "items": analyzed,
        }


def make_handler(ctx: ApplicationContext):
    ui_root = os.path.realpath(resource_path(os.path.join("src", "ui")))

    class BaremRequestHandler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            # Slowloris / asili kalan soket saldirilarina karsi zaman asimi
            self.connection.settimeout(15.0)

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _write_security_headers(self) -> None:
            self.send_header("Content-Security-Policy", CSP_POLICY)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Cache-Control", "no-store, max-age=0")

        def _check_host_header(self) -> bool:
            """DNS Rebinding saldirilarini engeller."""
            host = (self.headers.get("Host") or "").strip().lower()
            return host in ctx.allowed_hosts

        def _has_valid_session_cookie(self) -> bool:
            raw_cookie = self.headers.get("Cookie") or ""
            if not raw_cookie:
                return False
            try:
                jar = http.cookies.SimpleCookie()
                jar.load(raw_cookie)
                morsel = jar.get("barem_sid")
                if not morsel:
                    return False
                return hmac.compare_digest(morsel.value, ctx.session_cookie)
            except Exception:
                return False

        def _has_valid_csrf(self, query_params: Optional[Dict[str, List[str]]] = None) -> bool:
            header_tok = (self.headers.get("X-Barem-Token") or "").strip()
            if header_tok and hmac.compare_digest(header_tok, ctx.csrf_token):
                return True
            if query_params and "t" in query_params:
                q_tok = (query_params["t"][0] or "").strip()
                if q_tok and hmac.compare_digest(q_tok, ctx.csrf_token):
                    return True
            return False

        def _check_origin_safe(self) -> bool:
            """Tarayici Origin / Sec-Fetch-Site basliklarini denetler."""
            sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_site and sec_site not in ("same-origin", "none"):
                return False
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin and origin != f"http://127.0.0.1:{ctx.port}":
                return False
            return True

        def _send_json(self, data: Dict[str, Any], status: int = 200) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self._write_security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(
            self,
            raw: bytes,
            content_type: str,
            filename: Optional[str] = None,
            set_session_cookie: bool = False,
        ) -> None:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self._write_security_headers()
            if set_session_cookie:
                self.send_header(
                    "Set-Cookie",
                    f"barem_sid={ctx.session_cookie}; HttpOnly; SameSite=Strict; Path=/",
                )
            if filename:
                safe_fn = "".join(c for c in filename if c.isalnum() or c in ("_", "-", "."))
                self.send_header("Content-Disposition", f'attachment; filename="{safe_fn}"')
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> Dict[str, Any]:
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except ValueError:
                raise ValueError("Geçersiz Content-Length başlığı.")
            if length < 0:
                raise ValueError("Negatif içerik boyutu kabul edilmez.")
            if length > MAX_JSON_BODY_BYTES:
                raise PayloadTooLargeError("Yüklenen veri boyutu güvenlik sınırını (10 MB) aşıyor.")
            if length == 0:
                return {}
            body = self.rfile.read(length)
            parsed = json.loads(body.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("JSON kök nesnesi sözlük (object) olmalıdır.")
            return parsed

        def do_GET(self) -> None:
            if not self._check_host_header() or not self._check_origin_safe():
                self._send_json({"ok": False, "error": "Yetkisiz ana bilgisayar veya kaynak erişimi engellendi."}, status=403)
                return

            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            # Ilk acilis (Bootstrap) veya mevcut gecerli oturum kontrolu
            boot_param = (qs.get("boot", [""])[0] or "").strip()
            is_boot_valid = bool(boot_param) and hmac.compare_digest(boot_param, ctx.boot_nonce)
            has_cookie = self._has_valid_session_cookie()

            if path == "/" and (is_boot_valid or has_cookie):
                ctx.last_activity = time.time()
                ctx.close_requested_at = None
                index_file = os.path.realpath(os.path.join(ui_root, "index.html"))
                with open(index_file, "r", encoding="utf-8") as f:
                    html = f.read()
                # CSRF anahtarini yalnizca yetkili oturum sayfasina gom
                html = html.replace("__BAREM_CSRF_TOKEN__", ctx.csrf_token)
                self._send_bytes(
                    html.encode("utf-8"),
                    "text/html; charset=utf-8",
                    set_session_cookie=True,
                )
                return

            if not has_cookie:
                self._send_json({"ok": False, "error": "Yetkisiz yerel oturum erişimi reddedildi."}, status=401)
                return

            ctx.last_activity = time.time()
            ctx.close_requested_at = None

            if path == "/api/state":
                if not self._has_valid_csrf(qs):
                    self._send_json({"ok": False, "error": "Eksik veya geçersiz güvenlik anahtarı (CSRF)."}, status=403)
                    return
                with ctx.lock:
                    self._send_json({"ok": True, "state": ctx.build_full_state()})
                return

            if path == "/api/export/template.xlsx":
                if not self._has_valid_csrf(qs):
                    self._send_json({"ok": False, "error": "Eksik veya geçersiz güvenlik anahtarı."}, status=403)
                    return
                xlsx_bytes = generate_template_xlsx()
                self._send_bytes(
                    xlsx_bytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "Barem_Urun_Maliyet_Sablonu.xlsx",
                )
                return

            if path == "/api/export/report.xlsx":
                if not self._has_valid_csrf(qs):
                    self._send_json({"ok": False, "error": "Eksik veya geçersiz güvenlik anahtarı."}, status=403)
                    return
                with ctx.lock:
                    lic = ctx.get_license_info()
                    if not lic["is_valid"]:
                        self._send_json(
                            {"ok": False, "error": "Toplu kurtarma raporu çıktısı Ömür Boyu Lisans gerektirir."},
                            status=403,
                        )
                        return
                    tariff = ctx.config.get("tariff", TARIFF_PRESETS["trendyol_2026"])
                    analyzed = ctx.engine.analyze_batch(ctx.items, tariff)
                    xlsx_bytes = export_analysis_xlsx(analyzed, ctx.config.get("store_name", "Magaza"))
                self._send_bytes(
                    xlsx_bytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "Barem_Kar_ve_Kurtarma_Rehberi.xlsx",
                )
                return

            # Siki Beyaz Liste (Whitelist) + realpath Path Traversal Korumasi
            rel = path.lstrip("/")
            if rel not in ALLOWED_STATIC_FILES:
                self._send_json({"ok": False, "error": "Dosya bulunamadı."}, status=404)
                return

            real_target = os.path.realpath(os.path.join(ui_root, rel))
            if os.path.commonpath([ui_root, real_target]) != ui_root or not os.path.isfile(real_target):
                self._send_json({"ok": False, "error": "Erişim reddedildi."}, status=403)
                return

            with open(real_target, "rb") as f:
                content = f.read()
            self._send_bytes(content, ALLOWED_STATIC_FILES[rel])

        def do_POST(self) -> None:
            if not self._check_host_header() or not self._check_origin_safe():
                self._send_json({"ok": False, "error": "Yetkisiz ana bilgisayar veya kaynak erişimi engellendi."}, status=403)
                return

            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if not self._has_valid_session_cookie() or not self._has_valid_csrf(qs):
                self._send_json({"ok": False, "error": "Yetkisiz istek veya geçersiz CSRF belirteci."}, status=403)
                return

            if path == "/api/heartbeat":
                ctx.last_activity = time.time()
                ctx.close_requested_at = None
                self._send_json({"ok": True})
                return

            if path == "/api/window-closed":
                ctx.close_requested_at = time.time()
                self._send_json({"ok": True})
                return

            ctx.last_activity = time.time()
            ctx.close_requested_at = None

            try:
                body = self._read_json()
            except PayloadTooLargeError as e:
                self._send_json({"ok": False, "error": str(e)}, status=413)
                return
            except Exception as e:
                self._send_json({"ok": False, "error": f"Geçersiz istek verisi: {e}"}, status=400)
                return

            if path == "/api/simulate":
                with ctx.lock:
                    lic = ctx.get_license_info()
                    quota_err = ctx.guard.consume_trial_simulation(lic["is_valid"])
                    if quota_err:
                        self._send_json({"ok": False, "error": quota_err}, status=403)
                        return
                    tariff = body.get("tariff") if isinstance(body.get("tariff"), dict) else ctx.config.get("tariff", TARIFF_PRESETS["trendyol_2026"])
                    product = body.get("product") if isinstance(body.get("product"), dict) else {}
                    result = ctx.engine.analyze_single_with_curve(product, tariff)
                self._send_json({"ok": True, "result": result})
                return

            if path == "/api/load-sample":
                with ctx.lock:
                    ctx.items = get_sample_dataset()
                    ctx.storage.save_portfolio(ctx.items)
                    state = ctx.build_full_state()
                self._send_json({"ok": True, "message": "Örnek mağaza verileri yüklendi.", "state": state})
                return

            if path == "/api/upload":
                filename = os.path.basename(str(body.get("filename", "tablo.xlsx")))[:120]
                b64 = str(body.get("data_base64", ""))
                try:
                    raw_bytes = base64.b64decode(b64, validate=True)
                    with ctx.lock:
                        lic = ctx.get_license_info()
                        quota_err = ctx.guard.consume_trial_upload(lic["is_valid"])
                        if quota_err:
                            self._send_json({"ok": False, "error": quota_err}, status=403)
                            return
                        default_margin = safe_float(ctx.config.get("default_target_margin"), 20.0, 1.0, 70.0)
                        parsed_items = parse_uploaded_file(filename, raw_bytes, default_target_margin=default_margin)
                        if not parsed_items:
                            self._send_json(
                                {
                                    "ok": False,
                                    "error": "Tabloda geçerli ürün satırı bulunamadı. Lütfen Satış Fiyatı ve Alış Maliyeti sütunlarını kontrol edin.",
                                },
                                status=400,
                            )
                            return
                        ctx.items = parsed_items
                        ctx.storage.save_portfolio(ctx.items)
                        state = ctx.build_full_state()
                        msg = f"{len(parsed_items)} ürün başarıyla içe aktarıldı."
                        if not lic["is_valid"] and len(parsed_items) > DEMO_MAX_PRODUCTS:
                            msg = (
                                f"{len(parsed_items)} ürün okundu (Deneme kipinde ilk {DEMO_MAX_PRODUCTS} ürün gösteriliyor; "
                                f"tümünü açmak için lisans anahtarınızı girin)."
                            )
                    self._send_json({"ok": True, "message": msg, "state": state})
                except ValueError as ve:
                    self._send_json({"ok": False, "error": str(ve)}, status=400)
                except Exception:
                    self._send_json({"ok": False, "error": "Dosya biçimi doğrulanamadı veya hasarlı."}, status=400)
                return

            if path == "/api/product/save":
                prod = body.get("product") if isinstance(body.get("product"), dict) else {}
                with ctx.lock:
                    lic = ctx.get_license_info()
                    quota_err = ctx.guard.consume_trial_save(lic["is_valid"])
                    if quota_err:
                        self._send_json({"ok": False, "error": quota_err}, status=403)
                        return
                    pid = str(prod.get("id") or "").strip()[:32]
                    clean_item = {
                        "id": pid or uuid.uuid4().hex[:10],
                        "sku": str(prod.get("sku", "")).strip()[:64] or "SKU-YENI",
                        "name": str(prod.get("name", "")).strip()[:180] or "Yeni Ürün",
                        "category": str(prod.get("category", "Genel")).strip()[:64] or "Genel",
                        "sale_price": safe_float(prod.get("sale_price"), 1.0, 0.01, 10_000_000.0),
                        "buy_cost": safe_float(prod.get("buy_cost"), 0.0, 0.0, 10_000_000.0),
                        "packaging_cost": safe_float(prod.get("packaging_cost"), 4.50, 0.0, 1_000_000.0),
                        "desi": safe_float(prod.get("desi"), 1.0, 0.1, 5000.0),
                        "commission_rate": safe_float(prod.get("commission_rate"), 18.0, 0.0, 95.0),
                        "vat_rate": safe_float(prod.get("vat_rate"), 20.0, 0.0, 100.0),
                        "return_rate": safe_float(prod.get("return_rate"), 5.0, 0.0, 80.0),
                        "ad_rate": safe_float(prod.get("ad_rate"), 0.0, 0.0, 90.0),
                        "target_margin": safe_float(prod.get("target_margin"), 20.0, 1.0, 70.0),
                        "order_count": int(safe_float(prod.get("order_count"), 1.0, 1.0, 1_000_000.0)),
                    }
                    updated = False
                    for idx, existing in enumerate(ctx.items):
                        if existing.get("id") == clean_item["id"]:
                            ctx.items[idx] = clean_item
                            updated = True
                            break
                    if not updated:
                        if not lic["is_valid"] and len(ctx.items) >= DEMO_MAX_PRODUCTS:
                            self._send_json(
                                {
                                    "ok": False,
                                    "error": f"Deneme kipinde en fazla {DEMO_MAX_PRODUCTS} ürün eklenebilir. Sınırsız kullanım için Ömür Boyu Lisans etkinleştirin.",
                                },
                                status=403,
                            )
                            return
                        ctx.items.insert(0, clean_item)

                    ctx.storage.save_portfolio(ctx.items)
                    state = ctx.build_full_state()
                self._send_json({"ok": True, "message": "Ürün bilgileri güncellendi.", "state": state})
                return

            if path == "/api/product/apply-fix":
                pid = str(body.get("id", ""))[:32]
                new_price = safe_float(body.get("new_price"), 0.0, 0.0, 10_000_000.0)
                with ctx.lock:
                    lic = ctx.get_license_info()
                    quota_err = ctx.guard.consume_trial_save(lic["is_valid"])
                    if quota_err:
                        self._send_json({"ok": False, "error": quota_err}, status=403)
                        return
                    if new_price > 0:
                        for it in ctx.items:
                            if it.get("id") == pid:
                                it["sale_price"] = round(new_price, 2)
                                break
                    ctx.storage.save_portfolio(ctx.items)
                    state = ctx.build_full_state()
                self._send_json({"ok": True, "message": f"Yeni satış fiyatı ({new_price:.2f} TL) uygulandı.", "state": state})
                return

            if path == "/api/product/delete":
                pid = str(body.get("id", ""))[:32]
                clear_all = bool(body.get("clear_all", False))
                with ctx.lock:
                    if clear_all:
                        ctx.items = []
                    else:
                        ctx.items = [x for x in ctx.items if x.get("id") != pid]
                    ctx.storage.save_portfolio(ctx.items)
                    state = ctx.build_full_state()
                self._send_json({"ok": True, "message": "Liste güncellendi.", "state": state})
                return

            if path == "/api/tariff/save":
                with ctx.lock:
                    preset_id = str(body.get("active_preset", "custom"))
                    if preset_id not in TARIFF_PRESETS:
                        preset_id = "custom"
                    store_name = str(body.get("store_name", ctx.config.get("store_name", "Mağazam"))).strip()[:80] or "Mağazam"
                    default_margin = safe_float(body.get("default_target_margin"), 20.0, 1.0, 70.0)
                    incoming_tariff = body.get("tariff") if isinstance(body.get("tariff"), dict) else {}

                    if preset_id in TARIFF_PRESETS and body.get("use_preset_defaults"):
                        new_tariff = dict(TARIFF_PRESETS[preset_id])
                    else:
                        base_t = dict(ctx.config.get("tariff", TARIFF_PRESETS["trendyol_2026"]))
                        for k in (
                            "tier1_limit",
                            "tier1_shipping",
                            "tier2_limit",
                            "tier2_shipping",
                            "base_desi_shipping",
                            "per_extra_desi",
                            "platform_service_fee",
                            "service_vat_rate",
                        ):
                            if k in incoming_tariff:
                                base_t[k] = safe_float(incoming_tariff[k], float(base_t[k]), 0.0, 1_000_000.0)
                        base_t["preset_id"] = preset_id
                        base_t["label"] = TARIFF_PRESETS.get(preset_id, TARIFF_PRESETS["custom"])["label"]
                        new_tariff = base_t

                    ctx.config["store_name"] = store_name
                    ctx.config["active_preset"] = preset_id
                    ctx.config["default_target_margin"] = default_margin
                    ctx.config["tariff"] = new_tariff
                    ctx.storage.save_config(ctx.config)
                    state = ctx.build_full_state()
                self._send_json({"ok": True, "message": "Barem ve pazaryeri tarifesi kaydedildi.", "state": state})
                return

            if path == "/api/license/activate":
                raw_key = str(body.get("license_key", "")).strip().upper()[:256]
                with ctx.lock:
                    now = time.time()
                    if now < ctx.license_lockout_until:
                        wait_s = int(ctx.license_lockout_until - now) + 1
                        self._send_json(
                            {"ok": False, "error": f"Çok fazla hatalı lisans denemesi yapıldı. Lütfen {wait_s} saniye bekleyin."},
                            status=429,
                        )
                        return

                    if not raw_key:
                        ctx.config["license_key"] = ""
                        ctx.storage.save_config(ctx.config)
                        state = ctx.build_full_state()
                        self._send_json({"ok": True, "message": "Lisans anahtarı kaldırıldı.", "state": state})
                        return

                    check = ctx.engine.verify_license(ctx.hwid, raw_key)
                    if not check["is_valid"]:
                        ctx.failed_license_attempts += 1
                        if ctx.failed_license_attempts >= 5:
                            ctx.license_lockout_until = now + 15.0
                            ctx.failed_license_attempts = 0
                        self._send_json(
                            {
                                "ok": False,
                                "error": f"Lisans imzası bu cihaz kodu ({ctx.hwid}) için geçersiz. Lütfen anahtarınızı kontrol edin.",
                            },
                            status=400,
                        )
                        return

                    ctx.failed_license_attempts = 0
                    ctx.config["license_key"] = raw_key
                    ctx.storage.save_config(ctx.config)
                    state = ctx.build_full_state()
                self._send_json(
                    {
                        "ok": True,
                        "message": f"Ömür Boyu Lisans (Ed25519) doğrulandı! Servis desteği {check['expiry_formatted']} tarihine kadar aktif.",
                        "state": state,
                    }
                )
                return

            if path == "/api/telegram/save":
                incoming_tok = str(body.get("bot_token", "")).strip()[:120]
                clear_tok = bool(body.get("clear_token", False))
                chat_id = str(body.get("chat_id", "")).strip()[:40]
                with ctx.lock:
                    existing_tok = ctx.config.get("telegram", {}).get("bot_token", "")
                    final_tok = "" if clear_tok else (incoming_tok if incoming_tok else existing_tok)
                    ctx.config["telegram"] = {"bot_token": final_tok, "chat_id": chat_id}
                    ctx.storage.save_config(ctx.config)
                    state = ctx.build_full_state()
                self._send_json({"ok": True, "message": "Telegram bağlantı ayarları kaydedildi.", "state": state})
                return

            if path == "/api/telegram/test":
                incoming_tok = str(body.get("bot_token", "")).strip()[:120]
                chat_id = str(body.get("chat_id", "")).strip()[:40]
                with ctx.lock:
                    now_tg = time.time()
                    if now_tg - ctx.last_telegram_at < 5.0:
                        self._send_json({"ok": False, "error": "Çok sık Telegram isteği gönderildi. Lütfen 5 saniye bekleyin."}, status=429)
                        return
                    ctx.last_telegram_at = now_tg
                    existing_tok = ctx.config.get("telegram", {}).get("bot_token", "")
                    use_tok = incoming_tok if incoming_tok else existing_tok
                    ctx.config["telegram"] = {"bot_token": use_tok, "chat_id": chat_id}
                    ctx.storage.save_config(ctx.config)
                    store_name = ctx.config.get("store_name", "Mağazam")
                    state = ctx.build_full_state()
                ok, msg = send_test_ping(use_tok, chat_id, store_name)
                if ok:
                    self._send_json({"ok": True, "message": msg, "state": state})
                else:
                    self._send_json({"ok": False, "error": msg}, status=400)
                return

            if path == "/api/telegram/send-report":
                with ctx.lock:
                    lic = ctx.get_license_info()
                    if not lic["is_valid"]:
                        self._send_json(
                            {"ok": False, "error": "Telegram toplu zarar raporu gönderimi için Ömür Boyu Lisans gereklidir."},
                            status=403,
                        )
                        return
                    now_tg = time.time()
                    if now_tg - ctx.last_telegram_at < 5.0:
                        self._send_json({"ok": False, "error": "Çok sık Telegram raporu gönderildi. Lütfen 5 saniye bekleyin."}, status=429)
                        return
                    ctx.last_telegram_at = now_tg
                    full = ctx.build_full_state()
                    tg = ctx.config.get("telegram", {})
                    raw_tok = tg.get("bot_token", "")
                    raw_cid = tg.get("chat_id", "")
                ok, msg = send_portfolio_report(
                    raw_tok,
                    raw_cid,
                    full["store_name"],
                    full["summary"],
                    full["items"],
                )
                self._send_json({"ok": ok, "message" if ok else "error": msg}, status=200 if ok else 400)
                return

            self._send_json({"ok": False, "error": "Bilinmeyen API uç noktası"}, status=404)

    return BaremRequestHandler


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _find_app_browser() -> Optional[str]:
    candidates = [
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _acquire_single_instance_mutex():
    """Ayni bilgisayarda ayni anda 10 tane Barem.exe acilip kaynak tuketilmesini onler."""
    if sys.platform != "win32":
        return True
    import ctypes
    kernel32 = ctypes.windll.kernel32
    mutex = kernel32.CreateMutexW(None, False, "Local\\BaremMasaustuSingleInstance_v1")
    last_err = kernel32.GetLastError()
    if last_err == 183:  # ERROR_ALREADY_EXISTS
        return None
    return mutex


def launch_desktop_app(headless_test_port: Optional[int] = None, boot_token_override: Optional[str] = None) -> None:
    instance_mutex = None
    if headless_test_port is None:
        instance_mutex = _acquire_single_instance_mutex()
        if instance_mutex is None:
            return

    port = headless_test_port or _find_free_port()
    ctx = ApplicationContext(port=port)
    if boot_token_override:
        ctx.boot_nonce = boot_token_override

    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(ctx))
    server.daemon_threads = True

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    launch_url = f"http://127.0.0.1:{port}/?boot={urllib.parse.quote(ctx.boot_nonce)}"

    if headless_test_port is not None:
        try:
            while not ctx.should_exit:
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
        return

    browser_exe = _find_app_browser()
    window_proc: Optional[subprocess.Popen] = None

    if browser_exe:
        profile_dir = os.path.join(get_app_data_dir(), "WindowShell")
        os.makedirs(profile_dir, exist_ok=True)
        args = [
            browser_exe,
            f"--app={launch_url}",
            f"--user-data-dir={profile_dir}",
            "--window-size=1400,880",
            "--disable-extensions",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        creationflags = 0x08000000 if sys.platform == "win32" else 0
        window_proc = subprocess.Popen(args, creationflags=creationflags)
    else:
        webbrowser.open(launch_url)

    try:
        while True:
            time.sleep(0.5)
            if window_proc is not None and window_proc.poll() is not None:
                time.sleep(0.6)
                if ctx.close_requested_at is not None or (time.time() - ctx.last_activity > 1.2):
                    break
                window_proc = None

            if ctx.close_requested_at is not None and (time.time() - ctx.close_requested_at > 2.2):
                break
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
