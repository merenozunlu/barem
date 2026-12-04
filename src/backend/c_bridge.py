import base64
import ctypes
import datetime
import hashlib
import math
import os
import re
import struct
import subprocess
import sys
from typing import Any, Dict, List

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

# SADECE ACIK ANAHTAR (PUBLIC KEY) MUSTERI UYGULAMASINDA BULUNUR.
# Ozel imzalama anahtari (Private Key) yalnizca saticinin bilgisayarindadir;
# Barem.exe tersine muhendislikle acilsa bile sahte lisans uretilmesi matematiksel olarak imkansizdir.
ED25519_PUBLIC_KEY_HEX = "a3876a2734fb2b699a2660de0f49f0d3832a37f37831a727723dc5b4cf5d143d"

STATUS_LABELS = {
    0: ("SAGLIKLI", "Sağlıklı Marj"),
    1: ("KRITIK", "Kritik Marj"),
    2: ("ZARARDA", "Zararına Satış"),
    3: ("BAREM_TUZAGI", "Barem Tuzağı"),
}


def safe_float(val: Any, default: float = 0.0, min_v: float = 0.0, max_v: float = 10_000_000.0) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f):
        return default
    return max(min_v, min(max_v, f))


def normalize_hwid_str(hwid: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (hwid or "").upper())


class CTariffConfig(ctypes.Structure):
    _fields_ = [
        ("tier1_limit", ctypes.c_double),
        ("tier1_shipping", ctypes.c_double),
        ("tier2_limit", ctypes.c_double),
        ("tier2_shipping", ctypes.c_double),
        ("base_desi_shipping", ctypes.c_double),
        ("per_extra_desi", ctypes.c_double),
        ("platform_service_fee", ctypes.c_double),
        ("service_vat_rate", ctypes.c_double),
    ]


class CProductInput(ctypes.Structure):
    _fields_ = [
        ("sale_price", ctypes.c_double),
        ("buy_cost", ctypes.c_double),
        ("packaging_cost", ctypes.c_double),
        ("desi", ctypes.c_double),
        ("commission_rate", ctypes.c_double),
        ("vat_rate", ctypes.c_double),
        ("return_rate", ctypes.c_double),
        ("ad_rate", ctypes.c_double),
        ("target_margin", ctypes.c_double),
        ("order_count", ctypes.c_int32),
    ]


class CProductResult(ctypes.Structure):
    _fields_ = [
        ("shipping_cost", ctypes.c_double),
        ("commission_cost", ctypes.c_double),
        ("service_fee", ctypes.c_double),
        ("ad_cost", ctypes.c_double),
        ("return_bleed_cost", ctypes.c_double),
        ("output_vat", ctypes.c_double),
        ("deductible_vat", ctypes.c_double),
        ("payable_vat", ctypes.c_double),
        ("total_deductions", ctypes.c_double),
        ("net_profit", ctypes.c_double),
        ("period_net_profit", ctypes.c_double),
        ("net_margin_rate", ctypes.c_double),
        ("roi_rate", ctypes.c_double),
        ("breakeven_price", ctypes.c_double),
        ("recommended_price", ctypes.c_double),
        ("barem_tier", ctypes.c_int32),
        ("barem_trap_detected", ctypes.c_int32),
        ("trap_optimal_price", ctypes.c_double),
        ("trap_extra_profit", ctypes.c_double),
        ("status_code", ctypes.c_int32),
    ]


class CLicenseStatus(ctypes.Structure):
    _fields_ = [
        ("is_valid", ctypes.c_int32),
        ("service_active", ctypes.c_int32),
        ("expiry_yyyymmdd", ctypes.c_int32),
        ("days_remaining", ctypes.c_int32),
    ]


def resource_path(rel_path: str) -> str:
    base_dir = getattr(sys, "_MEIPASS", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
    return os.path.join(base_dir, rel_path)


def get_machine_hwid() -> str:
    raw_seed = ""
    if sys.platform == "win32":
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
            )
            guid, _ = winreg.QueryValueEx(key, "MachineGuid")
            winreg.CloseKey(key)
            raw_seed = str(guid).strip()
        except Exception:
            pass

    if not raw_seed:
        try:
            out = subprocess.check_output(
                ["cmd", "/c", "vol", "C:"],
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            ).decode("utf-8", errors="ignore")
            raw_seed = out.strip()
        except Exception:
            raw_seed = os.environ.get("COMPUTERNAME", "BAREM-LOCAL-PC")

    digest = hashlib.sha256(("BAREM_HWID_V1:" + raw_seed).encode("utf-8")).hexdigest().upper()
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    num = int(digest[:16], 16)
    chars = []
    for _ in range(8):
        chars.append(alphabet[num & 31])
        num >>= 5
    code = "".join(chars)
    return f"{code[:4]}-{code[4:]}"


class BaremEngineBridge:
    def __init__(self) -> None:
        dll_path = resource_path(os.path.join("src", "core", "barem_engine.dll"))
        if not os.path.exists(dll_path):
            raise FileNotFoundError(f"C hesaplama motoru bulunamadi: {dll_path}")

        self._lib = ctypes.CDLL(dll_path)
        self._pub_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(ED25519_PUBLIC_KEY_HEX))
        self._bind_signatures()

    def _bind_signatures(self) -> None:
        self._lib.barem_analyze_product.argtypes = [
            ctypes.POINTER(CProductInput),
            ctypes.POINTER(CTariffConfig),
            ctypes.POINTER(CProductResult),
        ]
        self._lib.barem_analyze_product.restype = None

        self._lib.barem_analyze_batch.argtypes = [
            ctypes.POINTER(CProductInput),
            ctypes.c_int32,
            ctypes.POINTER(CTariffConfig),
            ctypes.POINTER(CProductResult),
        ]
        self._lib.barem_analyze_batch.restype = None

        self._lib.barem_simulate_price_curve.argtypes = [
            ctypes.POINTER(CProductInput),
            ctypes.POINTER(CTariffConfig),
            ctypes.c_double,
            ctypes.c_double,
            ctypes.c_int32,
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_int32),
        ]
        self._lib.barem_simulate_price_curve.restype = None

        self._lib.barem_evaluate_service_window.argtypes = [
            ctypes.c_int32,
            ctypes.c_int32,
            ctypes.POINTER(CLicenseStatus),
        ]
        self._lib.barem_evaluate_service_window.restype = None

    @staticmethod
    def _build_tariff(tariff: Dict[str, Any]) -> CTariffConfig:
        t1 = safe_float(tariff.get("tier1_limit"), 199.99, 0.0, 1_000_000.0)
        t2 = safe_float(tariff.get("tier2_limit"), 299.99, t1, 1_000_000.0)
        return CTariffConfig(
            tier1_limit=t1,
            tier1_shipping=safe_float(tariff.get("tier1_shipping"), 39.90, 0.0, 100_000.0),
            tier2_limit=t2,
            tier2_shipping=safe_float(tariff.get("tier2_shipping"), 62.90, 0.0, 100_000.0),
            base_desi_shipping=safe_float(tariff.get("base_desi_shipping"), 86.90, 0.0, 100_000.0),
            per_extra_desi=safe_float(tariff.get("per_extra_desi"), 12.50, 0.0, 50_000.0),
            platform_service_fee=safe_float(tariff.get("platform_service_fee"), 8.49, 0.0, 50_000.0),
            service_vat_rate=safe_float(tariff.get("service_vat_rate"), 20.0, 0.0, 100.0),
        )

    @staticmethod
    def _build_input(item: Dict[str, Any]) -> CProductInput:
        return CProductInput(
            sale_price=safe_float(item.get("sale_price"), 0.0, 0.0, 10_000_000.0),
            buy_cost=safe_float(item.get("buy_cost"), 0.0, 0.0, 10_000_000.0),
            packaging_cost=safe_float(item.get("packaging_cost"), 4.50, 0.0, 1_000_000.0),
            desi=safe_float(item.get("desi"), 1.0, 0.1, 5000.0),
            commission_rate=safe_float(item.get("commission_rate"), 18.0, 0.0, 95.0),
            vat_rate=safe_float(item.get("vat_rate"), 20.0, 0.0, 100.0),
            return_rate=safe_float(item.get("return_rate"), 5.0, 0.0, 80.0),
            ad_rate=safe_float(item.get("ad_rate"), 0.0, 0.0, 90.0),
            target_margin=safe_float(item.get("target_margin"), 20.0, 1.0, 70.0),
            order_count=int(safe_float(item.get("order_count"), 1.0, 1.0, 1_000_000.0)),
        )

    @staticmethod
    def _unpack_result(item: Dict[str, Any], res: CProductResult) -> Dict[str, Any]:
        code_key, code_label = STATUS_LABELS.get(res.status_code, ("SAGLIKLI", "Sağlıklı Marj"))
        tier_names = {1: "1. Barem Altı", 2: "2. Barem Altı", 3: "Tam Desi Tarifesi"}
        order_count = int(safe_float(item.get("order_count"), 1.0, 1.0, 1_000_000.0))
        sale_price = safe_float(item.get("sale_price"), 0.0, 0.0, 10_000_000.0)

        return {
            "id": str(item.get("id", ""))[:32],
            "sku": str(item.get("sku", "")).strip()[:64] or "SKU-BELIRSIZ",
            "name": str(item.get("name", "")).strip()[:180] or "İsimsiz Ürün",
            "category": str(item.get("category", "Genel")).strip()[:64] or "Genel",
            "sale_price": round(sale_price, 2),
            "buy_cost": round(safe_float(item.get("buy_cost"), 0.0), 2),
            "packaging_cost": round(safe_float(item.get("packaging_cost"), 4.50), 2),
            "desi": round(safe_float(item.get("desi"), 1.0, 0.1, 5000.0), 2),
            "commission_rate": round(safe_float(item.get("commission_rate"), 18.0, 0.0, 95.0), 2),
            "vat_rate": round(safe_float(item.get("vat_rate"), 20.0, 0.0, 100.0), 2),
            "return_rate": round(safe_float(item.get("return_rate"), 5.0, 0.0, 80.0), 2),
            "ad_rate": round(safe_float(item.get("ad_rate"), 0.0, 0.0, 90.0), 2),
            "target_margin": round(safe_float(item.get("target_margin"), 20.0, 1.0, 70.0), 2),
            "order_count": order_count,
            "period_revenue": round(sale_price * order_count, 2),
            "shipping_cost": res.shipping_cost,
            "commission_cost": res.commission_cost,
            "service_fee": res.service_fee,
            "ad_cost": res.ad_cost,
            "return_bleed_cost": res.return_bleed_cost,
            "output_vat": res.output_vat,
            "deductible_vat": res.deductible_vat,
            "payable_vat": res.payable_vat,
            "total_deductions": res.total_deductions,
            "net_profit": res.net_profit,
            "period_net_profit": res.period_net_profit,
            "net_margin_rate": res.net_margin_rate,
            "roi_rate": res.roi_rate,
            "breakeven_price": res.breakeven_price,
            "recommended_price": res.recommended_price,
            "barem_tier": int(res.barem_tier),
            "barem_tier_label": tier_names.get(int(res.barem_tier), "Tam Desi Tarifesi"),
            "barem_trap_detected": bool(res.barem_trap_detected),
            "trap_optimal_price": res.trap_optimal_price,
            "trap_extra_profit": res.trap_extra_profit,
            "status_code": int(res.status_code),
            "status_key": code_key,
            "status_label": code_label,
        }

    def analyze_batch(self, items: List[Dict[str, Any]], tariff: Dict[str, Any]) -> List[Dict[str, Any]]:
        safe_items = items[:50000]
        count = len(safe_items)
        if count == 0:
            return []

        c_tariff = self._build_tariff(tariff)
        InputArray = CProductInput * count
        ResultArray = CProductResult * count

        c_inputs = InputArray(*(self._build_input(it) for it in safe_items))
        c_results = ResultArray()

        self._lib.barem_analyze_batch(c_inputs, count, ctypes.byref(c_tariff), c_results)
        return [self._unpack_result(safe_items[i], c_results[i]) for i in range(count)]

    def analyze_single_with_curve(self, item: Dict[str, Any], tariff: Dict[str, Any]) -> Dict[str, Any]:
        c_tariff = self._build_tariff(tariff)
        c_in = self._build_input(item)
        c_res = CProductResult()
        self._lib.barem_analyze_product(ctypes.byref(c_in), ctypes.byref(c_tariff), ctypes.byref(c_res))
        analyzed = self._unpack_result(item, c_res)

        base_p = max(40.0, safe_float(item.get("sale_price"), 200.0, 1.0, 5_000_000.0))
        low_p = max(25.0, round((base_p * 0.55) / 5.0) * 5.0)
        high_p = max(low_p + 120.0, round((max(base_p, analyzed["recommended_price"]) * 1.30) / 5.0) * 5.0)
        steps = 25
        step_val = (high_p - low_p) / float(steps - 1)

        DoubleArr = ctypes.c_double * steps
        IntArr = ctypes.c_int32 * steps
        out_prices = DoubleArr()
        out_profits = DoubleArr()
        out_tiers = IntArr()

        self._lib.barem_simulate_price_curve(
            ctypes.byref(c_in),
            ctypes.byref(c_tariff),
            ctypes.c_double(low_p),
            ctypes.c_double(step_val),
            ctypes.c_int32(steps),
            out_prices,
            out_profits,
            out_tiers,
        )

        curve = [
            {
                "price": round(float(out_prices[i]), 2),
                "net_profit": round(float(out_profits[i]), 2),
                "tier": int(out_tiers[i]),
            }
            for i in range(steps)
        ]
        analyzed["curve"] = curve
        return analyzed

    def verify_license(self, hwid: str, license_key: str, override_today_int: int = 0) -> Dict[str, Any]:
        invalid = {
            "hwid": hwid,
            "is_valid": False,
            "service_active": False,
            "expiry_yyyymmdd": 0,
            "expiry_formatted": "",
            "days_remaining": 0,
        }
        if not hwid or not license_key or len(license_key) > 256:
            return invalid

        clean_key = re.sub(r"[\s\-]", "", license_key.strip().upper())
        if clean_key.startswith("BRM"):
            clean_key = clean_key[3:]

        # RFC4648 Base32 dolgu hizalamasi (68 bayt = 109 Base32 karakteri -> 112'ye tamamlanir)
        if len(clean_key) != 109 or not re.fullmatch(r"[A-Z2-7]+", clean_key):
            return invalid

        padded = clean_key + "==="
        try:
            raw_token = base64.b32decode(padded, casefold=False)
        except Exception:
            return invalid

        if len(raw_token) != 68:
            return invalid

        expiry_int = struct.unpack(">I", raw_token[:4])[0]
        signature = raw_token[4:]

        clean_hwid = normalize_hwid_str(hwid)
        signed_msg = f"BAREM_V2|{clean_hwid}|{expiry_int}".encode("ascii")

        try:
            self._pub_key.verify(signature, signed_msg)
        except InvalidSignature:
            return invalid

        if override_today_int > 0:
            today_int = int(override_today_int)
        else:
            today = datetime.date.today()
            today_int = today.year * 10000 + today.month * 100 + today.day
        c_status = CLicenseStatus()
        self._lib.barem_evaluate_service_window(
            ctypes.c_int32(expiry_int),
            ctypes.c_int32(today_int),
            ctypes.byref(c_status),
        )
        if not c_status.is_valid:
            return invalid

        y = expiry_int // 10000
        m = (expiry_int // 100) % 100
        d = expiry_int % 100
        return {
            "hwid": hwid,
            "is_valid": True,
            "service_active": bool(c_status.service_active),
            "expiry_yyyymmdd": int(c_status.expiry_yyyymmdd),
            "expiry_formatted": f"{d:02d}.{m:02d}.{y:04d}",
            "days_remaining": int(c_status.days_remaining),
        }
