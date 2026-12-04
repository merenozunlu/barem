import html
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Tuple

# Siki bicim dogrulamasi: SSRF ve URL / Path enjeksiyonunu %100 engeller
BOT_TOKEN_PATTERN = re.compile(r"^\d{6,16}:[A-Za-z0-9_-]{25,64}$")
CHAT_ID_PATTERN = re.compile(r"^-?\d{5,20}$")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Güvenlik nedeniyle yönlendirme (redirect) engellendi.", headers, fp)


def _send_telegram_message(bot_token: str, chat_id: str, html_text: str) -> Tuple[bool, str]:
    token = (bot_token or "").strip()
    cid = (chat_id or "").strip()

    if not token or not cid:
        return False, "Telegram Bot Token ve Chat ID alanları boş bırakılamaz."

    if not BOT_TOKEN_PATTERN.fullmatch(token):
        return False, "Geçersiz Telegram Bot Token biçimi (Örn: 123456789:AAH...)."

    if not CHAT_ID_PATTERN.fullmatch(cid):
        return False, "Geçersiz Chat ID biçimi. Yalnızca rakamlardan oluşmalıdır (Grup ID ise başında - olabilir)."

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "api.telegram.org":
        return False, "Güvenlik ihlali: Yalnızca resmi api.telegram.org adresine HTTPS isteği gönderilebilir."

    payload = json.dumps({
        "chat_id": cid,
        "text": html_text[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    ssl_ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl_ctx),
        _NoRedirectHandler(),
    )

    try:
        with opener.open(req, timeout=10) as resp:
            body = json.loads(resp.read(65536).decode("utf-8", errors="ignore"))
            if body.get("ok"):
                return True, "Telegram bildirimi başarıyla iletildi."
            desc = str(body.get("description", "Bilinmeyen hata")).replace(token, "[GIZLI]")
            return False, f"Telegram yanıt hatası: {desc}"
    except urllib.error.HTTPError as e:
        try:
            err_body = json.loads(e.read(16384).decode("utf-8", errors="ignore"))
            desc = str(err_body.get("description", f"HTTP {e.code}"))
        except Exception:
            desc = f"HTTP {e.code}"
        desc = desc.replace(token, "[GIZLI]")
        return False, f"Telegram bağlantı hatası: {desc}"
    except Exception as e:
        safe_err = str(e).replace(token, "[GIZLI]")
        return False, f"Ağ hatası: {safe_err}"


def send_test_ping(bot_token: str, chat_id: str, store_name: str) -> Tuple[bool, str]:
    safe_store = html.escape((store_name or "Mağazam")[:80], quote=True)
    msg = (
        f"<b>BAREM DENETİM BAĞLANTISI AKTİF</b>\n"
        f"Mağaza: <b>{safe_store}</b>\n\n"
        f"Bu mesaj Barem Masaüstü uygulamasından gönderilmiştir. "
        f"Zararına satış ve kargo baremi uyarılarınız bu kanala iletilecektir."
    )
    return _send_telegram_message(bot_token, chat_id, msg)


def send_portfolio_report(
    bot_token: str,
    chat_id: str,
    store_name: str,
    summary: Dict[str, Any],
    items: List[Dict[str, Any]],
) -> Tuple[bool, str]:
    safe_store = html.escape((store_name or "Mağazam")[:80], quote=True)
    losses = [x for x in items if x["status_key"] == "ZARARDA"]
    traps = [x for x in items if x["barem_trap_detected"]]

    lines = [
        "<b>BAREM KÂRLILIK &amp; KESİNTİ RAPORU</b>",
        f"Mağaza: <b>{safe_store}</b>",
        f"İncelenen Ürün: <b>{int(summary.get('total_products', 0))} SKU</b>",
        f"Dönemlik Net Sonuç: <b>{float(summary.get('period_net_profit', 0)):,.2f} TL</b>",
        "",
    ]

    if losses:
        lines.append(f"<b>ACİL MÜDAHALE — ZARARDAKİ ÜRÜNLER ({len(losses)})</b>")
        for it in losses[:6]:
            safe_sku = html.escape(str(it["sku"])[:32], quote=True)
            safe_name = html.escape(str(it["name"])[:32], quote=True)
            lines.append(
                f"• <code>{safe_sku}</code> {safe_name}\n"
                f"  Mevcut: {float(it['sale_price']):.2f} TL | Zarar: <b>{float(it['net_profit']):.2f} TL/ad</b>\n"
                f"  Kurtarma Fiyatı: <b>{float(it['recommended_price']):.2f} TL</b>"
            )
        lines.append("")

    if traps:
        lines.append(f"<b>BAREM TUZAĞI FIRSATLARI ({len(traps)})</b>")
        for it in traps[:5]:
            safe_sku = html.escape(str(it["sku"])[:32], quote=True)
            safe_name = html.escape(str(it["name"])[:32], quote=True)
            lines.append(
                f"• <code>{safe_sku}</code> {safe_name}\n"
                f"  {float(it['sale_price']):.2f} TL yerine <b>{float(it['trap_optimal_price']):.2f} TL</b> yapılırsa "
                f"sipariş başı <b>+{float(it['trap_extra_profit']):.2f} TL</b> ek net kâr!"
            )
        lines.append("")

    if not losses and not traps:
        lines.append("Tüm ürünleriniz pozitif net kâr bölgesinde görünüyor.")

    return _send_telegram_message(bot_token, chat_id, "\n".join(lines))
