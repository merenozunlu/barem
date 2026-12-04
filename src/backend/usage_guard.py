import datetime
import hashlib
import hmac
import json
import os
import sys
from typing import Any, Dict, Optional

# Deneme kipi adil kullanim kotalari (Sifir ucretle sonsuz 5'erli parcalama somurusunu engeller)
TRIAL_MAX_UPLOADS = 3
TRIAL_MAX_PRODUCT_SAVES = 8
TRIAL_MAX_SIMULATIONS = 150

_GUARD_SECRET = b"BAREM_USAGE_INTEGRITY_GUARD_2026_V1"
_REG_PATH = r"Software\BaremMasaustu"
_REG_VAL_NAME = "IntegrityState"


def _today_int() -> int:
    d = datetime.date.today()
    return d.year * 10000 + d.month * 100 + d.day


def _sign_guard_payload(hwid: str, max_date: int, uploads: int, saves: int, sims: int) -> str:
    msg = f"{hwid}|{max_date}|{uploads}|{saves}|{sims}".encode("utf-8")
    key = hashlib.sha256(_GUARD_SECRET + hwid.encode("utf-8")).digest()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def _read_registry_state() -> Optional[Dict[str, Any]]:
    if sys.platform != "win32":
        return None
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REG_PATH, 0, winreg.KEY_READ)
        raw, _ = winreg.QueryValueEx(k, _REG_VAL_NAME)
        winreg.CloseKey(k)
        obj = json.loads(str(raw))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _write_registry_state(state_obj: Dict[str, Any]) -> None:
    if sys.platform != "win32":
        return
    try:
        import winreg
        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, _REG_PATH)
        winreg.SetValueEx(k, _REG_VAL_NAME, 0, winreg.REG_SZ, json.dumps(state_obj, separators=(",", ":")))
        winreg.CloseKey(k)
    except Exception:
        pass


class AntiAbuseGuard:
    """
    Kullanici kotuye kullanimini (suistimali) engelleyen koruma katmani:
    1. Sistem saatini geri alma (Clock Rollback) tespiti: En yuksek gorulen tarihi
       monotonik olarak hem AppData'da hem Windows Kayit Defteri'nde imzali saklar.
    2. Deneme kipini 5'erli Excel dosyalariyla sonsuza dek somurme veya AppData klasorunu
       silerek deneme hakkini sifirlama girisimlerini engeller.
    3. Imzali veri kurcalanirsa (Notepad ile sayac sifirlama) kurcalamayi yakalar ve kotayi kilitler.
    """

    def __init__(self, hwid: str, storage_dir: str, persist_registry: bool = True) -> None:
        self.hwid = hwid
        self.file_path = os.path.join(storage_dir, "usage_guard.json")
        self.persist_registry = persist_registry
        self.clock_tampered = False
        self.tamper_detected = False

        self.max_date = _today_int()
        self.uploads_used = 0
        self.saves_used = 0
        self.sims_used = 0

        self._load_and_reconcile()

    def _verify_record(self, rec: Optional[Dict[str, Any]]) -> Optional[Dict[str, int]]:
        if not isinstance(rec, dict):
            return None
        try:
            md = int(rec.get("max_date", 0))
            up = int(rec.get("uploads", 0))
            sv = int(rec.get("saves", 0))
            sm = int(rec.get("sims", 0))
            sig = str(rec.get("sig", ""))
        except (TypeError, ValueError):
            self.tamper_detected = True
            return None

        expected = _sign_guard_payload(self.hwid, md, up, sv, sm)
        if not hmac.compare_digest(sig, expected):
            self.tamper_detected = True
            return None
        return {"max_date": md, "uploads": up, "saves": sv, "sims": sm}

    def _load_and_reconcile(self) -> None:
        file_rec = None
        if os.path.isfile(self.file_path):
            try:
                with open(self.file_path, "r", encoding="utf-8") as f:
                    file_rec = json.load(f)
            except Exception:
                self.tamper_detected = True

        valid_file = self._verify_record(file_rec) if file_rec is not None else None
        reg_raw = _read_registry_state() if self.persist_registry else None
        valid_reg = self._verify_record(reg_raw) if reg_raw is not None else None

        # Eger dosya veya kayit defteri elle kurcalandiysa deneme kotalarini aninda doldur!
        if self.tamper_detected:
            self.uploads_used = TRIAL_MAX_UPLOADS
            self.saves_used = TRIAL_MAX_PRODUCT_SAVES
            self.sims_used = TRIAL_MAX_SIMULATIONS

        # AppData silinse bile Kayit Defteri'ndeki yuksek sayac korunur (Max birlestirme)
        for src in (valid_file, valid_reg):
            if src:
                self.max_date = max(self.max_date, src["max_date"])
                self.uploads_used = max(self.uploads_used, src["uploads"])
                self.saves_used = max(self.saves_used, src["saves"])
                self.sims_used = max(self.sims_used, src["sims"])

        real_today = _today_int()
        if real_today < self.max_date:
            self.clock_tampered = True
        else:
            self.max_date = real_today

        self._persist()

    def _persist(self) -> None:
        sig = _sign_guard_payload(self.hwid, self.max_date, self.uploads_used, self.saves_used, self.sims_used)
        obj = {
            "max_date": self.max_date,
            "uploads": self.uploads_used,
            "saves": self.saves_used,
            "sims": self.sims_used,
            "sig": sig,
        }
        os.makedirs(os.path.dirname(self.file_path), exist_ok=True)
        tmp = self.file_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, self.file_path)

        if self.persist_registry:
            _write_registry_state(obj)

    def get_effective_today(self) -> int:
        real_today = _today_int()
        if real_today < self.max_date:
            self.clock_tampered = True
            return self.max_date
        if real_today > self.max_date:
            self.max_date = real_today
            self._persist()
        return self.max_date

    def consume_trial_upload(self, is_licensed: bool) -> Optional[str]:
        if is_licensed:
            return None
        if self.uploads_used >= TRIAL_MAX_UPLOADS:
            return (
                f"Deneme kipindeki {TRIAL_MAX_UPLOADS} adet tablo yükleme hakkınız doldu. "
                f"Sınırsız Excel/CSV analizi için Ömür Boyu Lisans anahtarınızı etkinleştirin."
            )
        self.uploads_used += 1
        self._persist()
        return None

    def consume_trial_save(self, is_licensed: bool) -> Optional[str]:
        if is_licensed:
            return None
        if self.saves_used >= TRIAL_MAX_PRODUCT_SAVES:
            return (
                f"Deneme kipindeki {TRIAL_MAX_PRODUCT_SAVES} adet ürün ekleme/düzenleme hakkınız doldu. "
                f"Sınırsız kullanım için Ömür Boyu Lisans anahtarınızı etkinleştirin."
            )
        self.saves_used += 1
        self._persist()
        return None

    def consume_trial_simulation(self, is_licensed: bool) -> Optional[str]:
        if is_licensed:
            return None
        if self.sims_used >= TRIAL_MAX_SIMULATIONS:
            return (
                "Deneme kipindeki ücretsiz simülasyon kotanız tamamlandı. "
                "Sınırsız simülasyon için Ömür Boyu Lisans anahtarınızı etkinleştirin."
            )
        self.sims_used += 1
        self._persist()
        return None

    def get_trial_quota_info(self) -> Dict[str, Any]:
        return {
            "uploads_remaining": max(0, TRIAL_MAX_UPLOADS - self.uploads_used),
            "uploads_max": TRIAL_MAX_UPLOADS,
            "saves_remaining": max(0, TRIAL_MAX_PRODUCT_SAVES - self.saves_used),
            "saves_max": TRIAL_MAX_PRODUCT_SAVES,
            "sims_remaining": max(0, TRIAL_MAX_SIMULATIONS - self.sims_used),
            "sims_max": TRIAL_MAX_SIMULATIONS,
            "clock_tampered": self.clock_tampered,
            "tamper_detected": self.tamper_detected,
        }
