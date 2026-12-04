import json
import os
import tempfile
from typing import Any, Dict, List

TARIFF_PRESETS: Dict[str, Dict[str, Any]] = {
    "trendyol_2026": {
        "preset_id": "trendyol_2026",
        "label": "Trendyol Pazaryeri (2026 Standart Barem)",
        "tier1_limit": 199.99,
        "tier1_shipping": 39.90,
        "tier2_limit": 299.99,
        "tier2_shipping": 62.90,
        "base_desi_shipping": 86.90,
        "per_extra_desi": 12.50,
        "platform_service_fee": 8.49,
        "service_vat_rate": 20.0,
    },
    "hepsiburada_2026": {
        "preset_id": "hepsiburada_2026",
        "label": "Hepsiburada (2026 Kargo Baremi)",
        "tier1_limit": 200.00,
        "tier1_shipping": 41.50,
        "tier2_limit": 300.00,
        "tier2_shipping": 64.90,
        "base_desi_shipping": 89.50,
        "per_extra_desi": 13.00,
        "platform_service_fee": 7.99,
        "service_vat_rate": 20.0,
    },
    "custom": {
        "preset_id": "custom",
        "label": "Özel Anlaşmalı Kargo / Pazaryeri",
        "tier1_limit": 199.99,
        "tier1_shipping": 39.90,
        "tier2_limit": 299.99,
        "tier2_shipping": 62.90,
        "base_desi_shipping": 86.90,
        "per_extra_desi": 12.50,
        "platform_service_fee": 8.49,
        "service_vat_rate": 20.0,
    },
}


def get_app_data_dir() -> str:
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    folder = os.path.join(appdata, "BaremMasaustu")
    os.makedirs(folder, exist_ok=True)
    return folder


def _atomic_write_json(target_path: str, payload: Any) -> None:
    folder = os.path.dirname(target_path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".barem_tmp_", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def mask_secret_token(token: str) -> str:
    t = (token or "").strip()
    if len(t) <= 10:
        return "••••••••" if t else ""
    return f"{t[:7]}••••••••{t[-3:]}"


class AppStorage:
    def __init__(self) -> None:
        self.base_dir = get_app_data_dir()
        self.config_path = os.path.join(self.base_dir, "config.json")
        self.portfolio_path = os.path.join(self.base_dir, "portfolio.json")

    def load_config(self) -> Dict[str, Any]:
        default_cfg: Dict[str, Any] = {
            "store_name": "Mağazam",
            "license_key": "",
            "active_preset": "trendyol_2026",
            "tariff": dict(TARIFF_PRESETS["trendyol_2026"]),
            "default_target_margin": 20.0,
            "telegram": {
                "bot_token": "",
                "chat_id": "",
            },
        }
        if not os.path.exists(self.config_path):
            return default_cfg
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                if isinstance(saved.get("store_name"), str):
                    default_cfg["store_name"] = saved["store_name"][:80]
                if isinstance(saved.get("license_key"), str):
                    default_cfg["license_key"] = saved["license_key"][:256]
                if isinstance(saved.get("active_preset"), str) and saved["active_preset"] in TARIFF_PRESETS:
                    default_cfg["active_preset"] = saved["active_preset"]
                if isinstance(saved.get("default_target_margin"), (int, float)):
                    default_cfg["default_target_margin"] = float(saved["default_target_margin"])
                if isinstance(saved.get("tariff"), dict):
                    for k in default_cfg["tariff"]:
                        if k in saved["tariff"]:
                            default_cfg["tariff"][k] = saved["tariff"][k]
                if isinstance(saved.get("telegram"), dict):
                    tg = saved["telegram"]
                    if isinstance(tg.get("bot_token"), str):
                        default_cfg["telegram"]["bot_token"] = tg["bot_token"][:120]
                    if isinstance(tg.get("chat_id"), str):
                        default_cfg["telegram"]["chat_id"] = tg["chat_id"][:40]
        except Exception:
            pass
        return default_cfg

    def save_config(self, cfg: Dict[str, Any]) -> None:
        _atomic_write_json(self.config_path, cfg)

    def load_portfolio(self) -> List[Dict[str, Any]]:
        if not os.path.exists(self.portfolio_path):
            return []
        try:
            with open(self.portfolio_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return [x for x in data[:50000] if isinstance(x, dict)]
        except Exception:
            pass
        return []

    def save_portfolio(self, items: List[Dict[str, Any]]) -> None:
        _atomic_write_json(self.portfolio_path, items[:50000])
