import csv
import io
import math
import re
import uuid
import zipfile
from typing import Any, Dict, List, Optional

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

MAX_UPLOAD_BYTES = 10 * 1024 * 1024          # 10 MB ham dosya ust siniri
MAX_XLSX_UNCOMPRESSED = 35 * 1024 * 1024     # 35 MB acilmis ZIP ust siniri (ZIP Bombasi korumasi)
MAX_XLSX_MEMBERS = 120                       # Maksimum ZIP ic dosya sayisi
MAX_PARSE_ROWS = 20000                       # Maksimum satir sayisi
MAX_PARSE_COLS = 64                          # Maksimum sutun sayisi

TR_CHAR_MAP = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")

COLUMN_ALIASES: Dict[str, List[str]] = {
    "sku": ["barkod", "sku", "stokkodu", "urunbarkodu", "modelkodu", "kod"],
    "name": ["urunadi", "urun", "urunismi", "baslik", "modeladi", "aciklama", "name", "title"],
    "category": ["kategori", "grup", "departman", "category"],
    "sale_price": ["satisfiyati", "trendyolsatisfiyati", "psf", "fiyat", "satis", "birimsatis", "saleprice"],
    "buy_cost": ["alisfiyati", "maliyet", "birimmaliyet", "urunmaliyeti", "alis", "uretimmaliyeti", "cost"],
    "packaging_cost": ["paketleme", "paketmaliyeti", "kutu", "ambalaj", "paket"],
    "desi": ["desi", "kargodesisi", "hacim", "agirlik"],
    "commission_rate": ["komisyon", "komisyonorani", "kategorikomisyonu", "kesintiorani"],
    "vat_rate": ["kdv", "kdvorani", "vergiorani"],
    "return_rate": ["iade", "iadeorani", "tahminiiade"],
    "ad_rate": ["reklam", "reklamorani", "sponsorluk", "acos"],
    "target_margin": ["hedefkar", "hedefmarj", "karhedefi"],
    "order_count": ["adet", "siparisadedi", "satisadedi", "miktar", "siparis"],
}


def sanitize_spreadsheet_text(val: Any, max_len: int = 180) -> str:
    """Excel / CSV Formul Enjeksiyonunu (=CMD|..., +..., -..., @...) engeller."""
    s = str(val if val is not None else "").replace("\x00", "").strip()[:max_len]
    stripped_lead = s.lstrip()
    if stripped_lead and stripped_lead[0] in ("=", "+", "-", "@") or s.startswith(("\t", "\r", "\n")):
        return "'" + s
    return s


def _inspect_safe_xlsx_archive(raw_bytes: bytes) -> None:
    """openpyxl oncesinde ZIP bombasi, dizin gecisi ve XML Entity (XXE / Billion Laughs) taramasi yapar."""
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("Dosya boyutu 10 MB güvenlik sınırını aşıyor.")

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), mode="r")
    except zipfile.BadZipFile:
        raise ValueError("Geçersiz veya bozuk Excel (.xlsx) arşiv yapısı.")

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_XLSX_MEMBERS:
            raise ValueError("Excel arşivi izin verilenden fazla alt bileşen içeriyor.")

        total_uncompressed = 0
        for info in infos:
            fname = info.filename
            if ".." in fname or fname.startswith(("/", "\\")):
                raise ValueError("Excel arşivinde güvenli olmayan dosya yolu tespit edildi.")
            if info.file_size < 0:
                raise ValueError("Geçersiz arşiv boyutu bilgisi.")
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_XLSX_UNCOMPRESSED:
                raise ValueError("Excel sıkıştırma oranı güvenlik sınırını aşıyor (ZIP Bombası koruması).")
            if info.compress_size > 0 and info.file_size > 2 * 1024 * 1024:
                ratio = info.file_size / float(info.compress_size)
                if ratio > 120.0:
                    raise ValueError("Anormal sıkıştırma oranı tespit edildi ve engellendi.")

            low_name = fname.lower()
            if low_name.endswith((".xml", ".rels")):
                with zf.open(info, "r") as xml_stream:
                    # XML icinde DOCTYPE / ENTITY bildirimlerini kesin olarak reddet (XXE & Billion Laughs engeli)
                    read_so_far = 0
                    tail = b""
                    while True:
                        chunk = xml_stream.read(65536)
                        if not chunk:
                            break
                        read_so_far += len(chunk)
                        if read_so_far > MAX_XLSX_UNCOMPRESSED:
                            raise ValueError("XML bileşeni boyut sınırını aştı.")
                        window = (tail + chunk).upper()
                        if b"<!DOCTYPE" in window or b"<!ENTITY" in window:
                            raise ValueError("Güvenlik ihlali: Excel XML içinde yasaklı DOCTYPE/ENTITY tanımı engellendi.")
                        tail = chunk[-32:]


def _normalize_header(text: Any) -> str:
    if text is None:
        return ""
    s = str(text).strip()[:80].translate(TR_CHAR_MAP).lower()
    return re.sub(r"[^a-z0-9]", "", s)


def _parse_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else default
    s = str(val).strip()[:64]
    s = s.replace("TL", "").replace("₺", "").replace("%", "").strip()
    if not s:
        return default
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    s = re.sub(r"[^0-9.\-]", "", s)
    try:
        f = float(s)
        return f if math.isfinite(f) else default
    except ValueError:
        return default


def _map_headers(raw_headers: List[Any]) -> Dict[str, int]:
    mapping: Dict[str, int] = {}
    normalized = [_normalize_header(h) for h in raw_headers[:MAX_PARSE_COLS]]
    for field, aliases in COLUMN_ALIASES.items():
        for idx, col in enumerate(normalized):
            if not col:
                continue
            if col in aliases or any(col.startswith(a) for a in aliases):
                if idx not in mapping.values():
                    mapping[field] = idx
                    break
    return mapping


def _rows_to_items(rows: List[List[Any]], default_target_margin: float = 20.0) -> List[Dict[str, Any]]:
    if not rows:
        return []

    header_row_idx = 0
    best_map: Dict[str, int] = {}
    for candidate_idx in range(min(5, len(rows))):
        m = _map_headers(rows[candidate_idx])
        if len(m) > len(best_map):
            best_map = m
            header_row_idx = candidate_idx

    items: List[Dict[str, Any]] = []
    for r_idx, row in enumerate(rows[header_row_idx + 1 : header_row_idx + 1 + MAX_PARSE_ROWS], start=1):
        if not row or all(cell is None or str(cell).strip() == "" for cell in row[:MAX_PARSE_COLS]):
            continue

        def get_cell(field_name: str) -> Optional[Any]:
            c_idx = best_map.get(field_name)
            if c_idx is None or c_idx >= len(row):
                return None
            return row[c_idx]

        sale_price = max(0.0, min(10_000_000.0, _parse_float(get_cell("sale_price"), 0.0)))
        buy_cost = max(0.0, min(10_000_000.0, _parse_float(get_cell("buy_cost"), 0.0)))
        if sale_price <= 0.0 and buy_cost <= 0.0:
            continue

        sku_raw = get_cell("sku")
        name_raw = get_cell("name")
        cat_raw = get_cell("category")

        comm = _parse_float(get_cell("commission_rate"), 18.0)
        if 0 < comm < 1.0:
            comm *= 100.0

        vat = _parse_float(get_cell("vat_rate"), 20.0)
        if 0 < vat < 1.0:
            vat *= 100.0

        ret = _parse_float(get_cell("return_rate"), 5.0)
        if 0 < ret < 1.0:
            ret *= 100.0

        ad = _parse_float(get_cell("ad_rate"), 0.0)
        if 0 < ad < 1.0:
            ad *= 100.0

        items.append({
            "id": uuid.uuid4().hex[:10],
            "sku": str(sku_raw).replace("\x00", "").strip()[:64] if sku_raw else f"URN-{1000 + r_idx}",
            "name": str(name_raw).replace("\x00", "").strip()[:180] if name_raw else f"Ürün #{r_idx}",
            "category": str(cat_raw).replace("\x00", "").strip()[:64] if cat_raw else "Genel",
            "sale_price": sale_price,
            "buy_cost": buy_cost,
            "packaging_cost": max(0.0, min(1_000_000.0, _parse_float(get_cell("packaging_cost"), 4.50))),
            "desi": max(0.1, min(5000.0, _parse_float(get_cell("desi"), 1.5))),
            "commission_rate": max(0.0, min(95.0, comm)),
            "vat_rate": max(0.0, min(100.0, vat)),
            "return_rate": max(0.0, min(80.0, ret)),
            "ad_rate": max(0.0, min(90.0, ad)),
            "target_margin": max(1.0, min(70.0, _parse_float(get_cell("target_margin"), default_target_margin))),
            "order_count": max(1, min(1_000_000, int(_parse_float(get_cell("order_count"), 1)))),
        })

    return items


def parse_uploaded_file(filename: str, raw_bytes: bytes, default_target_margin: float = 20.0) -> List[Dict[str, Any]]:
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError("Dosya boyutu 10 MB güvenlik sınırını aşıyor.")

    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext not in ("xlsx", "xlsm", "csv"):
        raise ValueError("Yalnızca .xlsx, .xlsm ve .csv uzantılı dosyalar desteklenmektedir.")

    rows: List[List[Any]] = []
    if ext in ("xlsx", "xlsm"):
        _inspect_safe_xlsx_archive(raw_bytes)
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True, keep_links=False)
        try:
            ws = wb.active
            for r_idx, r in enumerate(ws.iter_rows(values_only=True)):
                if r_idx > MAX_PARSE_ROWS + 10:
                    break
                rows.append(list(r[:MAX_PARSE_COLS]))
        finally:
            wb.close()
    else:
        text = ""
        encodings = ("utf-16", "utf-8-sig", "cp1254", "latin-1") if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp1254", "latin-1")
        for enc in encodings:
            try:
                text = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        sample = text[:2048]
        delimiter = ";" if sample.count(";") >= sample.count(",") else ","
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        for r_idx, r in enumerate(reader):
            if r_idx > MAX_PARSE_ROWS + 10:
                break
            rows.append(r[:MAX_PARSE_COLS])

    return _rows_to_items(rows, default_target_margin=default_target_margin)


def generate_template_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Urun_Maliyet_Tablosu"

    headers = [
        "Barkod",
        "Ürün Adı",
        "Kategori",
        "Satış Fiyatı (TL)",
        "Alış Maliyeti (TL)",
        "Paketleme (TL)",
        "Desi",
        "Komisyon (%)",
        "KDV (%)",
        "İade Oranı (%)",
        "Reklam (%)",
        "Sipariş Adedi",
    ]
    ws.append(headers)

    header_fill = PatternFill("solid", fgColor="18191C")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(col_idx)].width = 18

    ws.column_dimensions["B"].width = 34
    sample_rows = [
        ["8690014201", "Bambu 6'lı Baharatlık Standlı Set", "Ev & Mutfak", 214.90, 96.00, 6.50, 3.0, 18.0, 20.0, 6.0, 3.0, 38],
        ["8690014202", "Oversize Üç İplik Şardonlu Sweatshirt", "Giyim", 339.90, 165.00, 5.00, 2.0, 21.5, 10.0, 14.0, 4.5, 64],
        ["8690014203", "C Vitamini Aydınlatıcı Yüz Serumu 30ml", "Kozmetik", 189.90, 52.00, 4.50, 0.5, 19.0, 20.0, 3.0, 5.0, 110],
    ]
    for r in sample_rows:
        ws.append(r)

    ws.row_dimensions[1].height = 26
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_analysis_xlsx(analyzed_items: List[Dict[str, Any]], store_name: str = "Mağaza") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Kar_ve_Kurtarma_Raporu"

    headers = [
        "Barkod / SKU",
        "Ürün Adı",
        "Mevcut Satış (TL)",
        "Alış + Paket (TL)",
        "Kargo Kesintisi (TL)",
        "İade Yanık Payı (TL)",
        "Komisyon + Hizmet (TL)",
        "Net KDV Ödemesi (TL)",
        "Sipariş Başı Net Kâr (TL)",
        "Net Marj (%)",
        "Adet",
        "Dönemlik Net Etki (TL)",
        "Başabaş Fiyatı (TL)",
        "Önerilen Kurtarma Fiyatı (TL)",
        "Barem Tuzağı Fırsatı",
        "Durum",
    ]
    ws.append(headers)

    header_fill = PatternFill("solid", fgColor="141517")
    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    thin_side = Side(style="thin", color="E2E0D8")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    fill_loss = PatternFill("solid", fgColor="FEF2F2")
    fill_trap = PatternFill("solid", fgColor="FFFBEB")
    fill_ok = PatternFill("solid", fgColor="F0FDF4")

    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col_idx)].width = 16

    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 34
    ws.column_dimensions["O"].width = 28
    ws.row_dimensions[1].height = 28

    for row_idx, it in enumerate(analyzed_items[:MAX_PARSE_ROWS], start=2):
        trap_note = (
            f"{it['trap_optimal_price']:.2f} TL yap -> +{it['trap_extra_profit']:.2f} TL ek kâr"
            if it.get("barem_trap_detected")
            else "-"
        )
        row_vals = [
            sanitize_spreadsheet_text(it["sku"], 64),
            sanitize_spreadsheet_text(it["name"], 180),
            float(it["sale_price"]),
            round(float(it["buy_cost"]) + float(it["packaging_cost"]), 2),
            float(it["shipping_cost"]),
            float(it["return_bleed_cost"]),
            round(float(it["commission_cost"]) + float(it["service_fee"]), 2),
            float(it["payable_vat"]),
            float(it["net_profit"]),
            float(it["net_margin_rate"]),
            int(it["order_count"]),
            float(it["period_net_profit"]),
            float(it["breakeven_price"]),
            float(it["recommended_price"]),
            trap_note,
            sanitize_spreadsheet_text(it["status_label"], 40),
        ]
        ws.append(row_vals)

        row_fill = None
        if it["status_key"] == "ZARARDA":
            row_fill = fill_loss
        elif it["status_key"] == "BAREM_TUZAGI":
            row_fill = fill_trap
        elif it["status_key"] == "SAGLIKLI":
            row_fill = fill_ok

        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.border = cell_border
            if row_fill:
                cell.fill = row_fill
            if col_idx in (1, 2, 15, 16):
                cell.data_type = "s"
            elif col_idx in (3, 4, 5, 6, 7, 8, 9, 10, 12, 13, 14):
                cell.number_format = "#,##0.00"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def get_sample_dataset() -> List[Dict[str, Any]]:
    raw = [
        {
            "sku": "TY-MUT-104",
            "name": "Bambu Kapaklı Borosilikat Yağdanlık 1000ml",
            "category": "Ev & Mutfak",
            "sale_price": 214.90,
            "buy_cost": 94.00,
            "packaging_cost": 7.50,
            "desi": 3.0,
            "commission_rate": 18.0,
            "vat_rate": 20.0,
            "return_rate": 6.5,
            "ad_rate": 2.5,
            "target_margin": 20.0,
            "order_count": 52,
        },
        {
            "sku": "TY-TEK-209",
            "name": "Üç İplik Şardonlu Oversize Kapüşonlu Sweatshirt",
            "category": "Tekstil",
            "sale_price": 349.90,
            "buy_cost": 178.00,
            "packaging_cost": 5.50,
            "desi": 2.5,
            "commission_rate": 21.5,
            "vat_rate": 10.0,
            "return_rate": 16.0,
            "ad_rate": 5.0,
            "target_margin": 18.0,
            "order_count": 85,
        },
        {
            "sku": "TY-KOZ-312",
            "name": "Niacinamide %10 Gözenek Sıkılaştırıcı Tonik 200ml",
            "category": "Kozmetik",
            "sale_price": 194.90,
            "buy_cost": 54.00,
            "packaging_cost": 4.50,
            "desi": 1.0,
            "commission_rate": 19.0,
            "vat_rate": 20.0,
            "return_rate": 3.0,
            "ad_rate": 6.0,
            "target_margin": 22.0,
            "order_count": 140,
        },
        {
            "sku": "TY-OTO-418",
            "name": "Manyetik Havalandırma Tipi Araç İçi Telefon Tutucu",
            "category": "Oto Aksesuar",
            "sale_price": 318.00,
            "buy_cost": 122.00,
            "packaging_cost": 4.00,
            "desi": 4.0,
            "commission_rate": 17.0,
            "vat_rate": 20.0,
            "return_rate": 4.5,
            "ad_rate": 2.0,
            "target_margin": 20.0,
            "order_count": 44,
        },
        {
            "sku": "TY-EV-501",
            "name": "Çift Kişilik Sıvı Geçirmez Kapitone Yatak Alezi",
            "category": "Ev Tekstili",
            "sale_price": 289.90,
            "buy_cost": 152.00,
            "packaging_cost": 5.00,
            "desi": 3.0,
            "commission_rate": 19.0,
            "vat_rate": 10.0,
            "return_rate": 9.0,
            "ad_rate": 3.5,
            "target_margin": 18.0,
            "order_count": 63,
        },
        {
            "sku": "TY-ELK-615",
            "name": "Type-C 45W Hızlı Şarj Adaptörü + Örgülü Kablo",
            "category": "Elektronik",
            "sale_price": 429.00,
            "buy_cost": 195.00,
            "packaging_cost": 5.00,
            "desi": 1.0,
            "commission_rate": 15.5,
            "vat_rate": 20.0,
            "return_rate": 7.0,
            "ad_rate": 3.0,
            "target_margin": 20.0,
            "order_count": 91,
        },
        {
            "sku": "TY-MUT-722",
            "name": "6 Parça Granit Görünümlü Sahan & Tava Seti",
            "category": "Ev & Mutfak",
            "sale_price": 699.00,
            "buy_cost": 430.00,
            "packaging_cost": 18.00,
            "desi": 7.0,
            "commission_rate": 17.5,
            "vat_rate": 20.0,
            "return_rate": 8.5,
            "ad_rate": 3.0,
            "target_margin": 18.0,
            "order_count": 29,
        },
        {
            "sku": "TY-PET-804",
            "name": "Otomatik Hazneli Kedi Köpek Tüy Toplama Tarağı",
            "category": "Evcil Hayvan",
            "sale_price": 169.90,
            "buy_cost": 58.00,
            "packaging_cost": 4.00,
            "desi": 1.0,
            "commission_rate": 20.0,
            "vat_rate": 20.0,
            "return_rate": 4.0,
            "ad_rate": 4.0,
            "target_margin": 20.0,
            "order_count": 76,
        },
    ]
    for item in raw:
        item["id"] = uuid.uuid4().hex[:10]
    return raw
