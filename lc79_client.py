from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import threading
import time
import unicodedata
from datetime import datetime
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageFont

try:
    import qrcode
except ImportError:
    qrcode = None

import config
from engine import sid_sort_key

log = logging.getLogger("lc79.client")


def md5_hex(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def norm_text(s: str) -> str:
    s = s.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return s.lower().strip()


def normalize_table(value: str | None) -> str | None:
    v = norm_text(str(value or "")).replace("_", "").replace(" ", "")
    if v in ("md5", "txmd5", "taixiumd5"):
        return "md5"
    if v in ("tx", "thuong", "taixiu", "taixiuthuong"):
        return "tx"
    if v in ("xd", "xocdia", "chanle", "chanlefull", "cl"):
        return "xd"
    return None


def parse_amount(raw: str | int | float) -> int:
    s = str(raw or "").lower().strip().replace(" ", "").replace(",", "")
    if s.count(".") == 1 and len(s.split(".")[-1]) == 3 and s.replace(".", "").isdigit():
        s = s.replace(".", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    mult = 1
    if s.endswith("k"):
        mult, s = 1_000, s[:-1]
    elif s.endswith("m") or s.endswith("tr"):
        mult = 1_000_000
        s = s[:-2] if s.endswith("tr") else s[:-1]
    elif s.endswith("d") or s.endswith("đ"):
        s = s[:-1]
    if not s:
        raise ValueError("Số tiền không hợp lệ")
    value = int(round(float(s) * mult))
    if value < 0:
        raise ValueError("Số tiền không được âm")
    return value


def parse_int_money(value: Any, default: int | None = 0) -> int | None:
    try:
        if value is None or value == "":
            return default
        if isinstance(value, str):
            value = value.replace(",", "").replace(".", "").strip()
        return int(float(value))
    except (TypeError, ValueError):
        return default


def find_nested_value(data: Any, keys: tuple[str, ...]) -> Any:
    wanted = {k.lower() for k in keys}
    stack = [data]
    while stack:
        cur = stack.pop(0)
        if isinstance(cur, dict):
            for k, v in cur.items():
                if str(k).lower() in wanted and v not in (None, ""):
                    return v
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


def unwrap_dict(data: Any) -> dict[str, Any]:
    cur = data
    for _ in range(4):
        if not isinstance(cur, dict):
            break
        nxt = None
        for key in ("data", "result", "profile", "user", "account"):
            if isinstance(cur.get(key), dict):
                nxt = cur[key]
                break
        if nxt is None:
            break
        cur = nxt
    return cur if isinstance(cur, dict) else {}


def unwrap_list(data: Any) -> list[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("data", "list", "items", "records", "banks", "bankList", "rows", "sessions", "result"):
            val = data.get(key)
            if isinstance(val, list):
                return val
            if isinstance(val, dict):
                found = unwrap_list(val)
                if found:
                    return found
        for val in data.values():
            if isinstance(val, list) and val and isinstance(val[0], dict):
                return val
    return []


def safe_message(data: Any) -> str:
    msg = find_nested_value(data, ("message", "msg", "error_description", "detail", "error"))
    text = str(msg or "").strip()
    text = re.sub(
        r"(?i)(access[_-]?token|refresh[_-]?token|session[_-]?key|authorization|jwt|token)\s*[:=]\s*[^,;\s]+",
        r"\1=[ẩn]",
        text,
    )
    text = re.sub(r"Bearer\s+[^\s,;]+", "Bearer [ẩn]", text, flags=re.I)
    return text[:220]


def is_auth_expired(status_code: int, data: Any) -> bool:
    if int(status_code or 0) in (401, 419):
        return True
    auth_codes = {"401", "419", "UNAUTHORIZED", "TOKEN_EXPIRED", "AUTH_EXPIRED", "JWT_EXPIRED"}
    auth_words = (
        "token expired",
        "jwt expired",
        "session expired",
        "unauthorized",
        "invalid token",
        "token invalid",
        "het phien",
        "hết phiên",
    )
    stack = [data]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for k, v in item.items():
                kl = str(k).lower()
                if kl in ("code", "status", "errorcode", "error_code") and str(v).upper() in auth_codes:
                    return True
                if kl in ("message", "msg", "error", "detail") and any(w in str(v).lower() for w in auth_words):
                    return True
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(item, list):
            stack.extend(item)
    return False


def decode_session_nickname(session_key: str, response_data: Any, fallback_username: str) -> str:
    if session_key:
        raw = str(session_key).strip()
        parts = raw.split(".")
        candidates = [parts[1]] if len(parts) == 3 else []
        candidates.extend([raw, raw.replace("-", "+").replace("_", "/")])
        for cand in candidates:
            try:
                norm_c = cand.replace("-", "+").replace("_", "/")
                norm_c += "=" * (-len(norm_c) % 4)
                decoded = json.loads(base64.b64decode(norm_c.encode("ascii")).decode("utf-8-sig"))
                nick = find_nested_value(decoded, ("nickname", "nickName", "nick_name"))
                if nick:
                    return str(nick).strip()
            except Exception:
                continue
    nick = find_nested_value(response_data, ("nickName", "nickname", "nick_name"))
    return str(nick or fallback_username).strip()


def normalize_linked_banks(raw: Any, bank_name_map: dict[str, str] | None = None) -> list[dict[str, Any]]:
    name_map = {k.upper(): v for k, v in (bank_name_map or {}).items()}
    rows = unwrap_list(raw)
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        it = {str(k).lower().replace("_", ""): v for k, v in item.items()}
        code = (
            it.get("type")
            or it.get("bankcode")
            or it.get("bank")
            or it.get("code")
            or it.get("bankname")
            or ""
        )
        number = (
            it.get("walletnumber")
            or it.get("accountnumber")
            or it.get("accountno")
            or it.get("number")
            or it.get("receiver")
            or it.get("cardnumber")
            or ""
        )
        owner = (
            it.get("walletname")
            or it.get("accountname")
            or it.get("ownername")
            or it.get("fullname")
            or it.get("name")
            or ""
        )
        code_s = str(code).strip().upper()
        number_s = str(number).strip()
        owner_s = str(owner).strip()
        if not (code_s and number_s):
            continue
        key = (code_s, number_s)
        if key in seen:
            continue
        seen.add(key)
        title = name_map.get(code_s) or str(it.get("short") or it.get("bankname") or code_s).strip()
        result.append({
            "index": len(result),
            "bankCode": code_s,
            "bankName": title,
            "accountNumber": number_s,
            "accountName": owner_s.upper() if owner_s else "—",
        })
    return result


def parse_deposit_payload(amount: int, raw: Any) -> dict[str, Any]:
    body = raw if isinstance(raw, dict) else {}
    info = body.get("data") if isinstance(body.get("data"), dict) else unwrap_dict(body)

    qr_raw = str(info.get("qr") or info.get("qrCode") or info.get("qr_code") or "").strip()
    bank = str(info.get("type") or info.get("bankCode") or info.get("bank_name") or info.get("bank") or "").strip()
    acc_name = str(info.get("name") or info.get("accountName") or info.get("account_name") or "").strip()
    acc_num = str(
        info.get("number")
        or info.get("accountNumber")
        or info.get("account_number")
        or info.get("stk")
        or info.get("receiver")
        or info.get("bankNumber")
        or ""
    ).strip()
    memo = str(info.get("msg") or info.get("message") or info.get("content") or info.get("code") or "").strip()
    pay_url = str(info.get("url") or info.get("payUrl") or "").strip()
    if pay_url and not pay_url.lower().startswith("https://"):
        pay_url = ""
    expired = parse_int_money(info.get("expired") or info.get("expireIn"), 300) or 300
    expired = max(60, min(int(expired), 3600))
    order_amount = parse_int_money(info.get("amount"), amount) or amount

    return {
        "amount": int(order_amount),
        "bank": bank,
        "account_name": acc_name,
        "account_number": acc_num,
        "message": memo,
        "content": memo,
        "qr": qr_raw,
        "url": pay_url,
        "expired": int(expired),
        "created_at": time.time(),
    }


def _decode_base64_image(data_str: str) -> bytes | None:
    s = str(data_str or "").strip()
    if not s:
        return None
    if s.startswith("data:image/"):
        s = s.split(",", 1)[-1]
    elif s.startswith("http://") or s.startswith("https://"):
        try:
            r = requests.get(s, timeout=10)
            if r.status_code == 200 and r.content[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1"):
                return r.content
        except Exception:
            return None
        return None
    try:
        s_pad = "".join(s.split())
        s_pad += "=" * ((4 - len(s_pad) % 4) % 4)
        raw = base64.b64decode(s_pad, validate=False)
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/truetype/remy-style-packs/OpenSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int) -> str:
    if not text:
        return ""
    if draw.textlength(text, font=font) <= max_w:
        return text
    out = text
    while len(out) > 4 and draw.textlength(out + "…", font=font) > max_w:
        out = out[:-1]
    return out + "…"


def build_qr_png(deposit: dict[str, Any]) -> bytes:
    qr_bytes = _decode_base64_image(deposit.get("qr", ""))
    qr_img: Image.Image | None = None
    if qr_bytes:
        try:
            qr_img = Image.open(io.BytesIO(qr_bytes)).convert("RGB")
        except Exception:
            qr_img = None

    if qr_img is None:
        qr_payload = (
            deposit.get("qr")
            if deposit.get("qr") and not str(deposit["qr"]).startswith("data:")
            else (
                deposit.get("url")
                or f"BANK:{deposit.get('bank', '')}|STK:{deposit.get('account_number', '')}|"
                f"AMT:{deposit.get('amount', 0)}|MSG:{deposit.get('message', '')}"
            )
        )
        if qrcode is None:
            raise RuntimeError("Thiếu thư viện qrcode để tạo ảnh QR")
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_H,
            box_size=10,
            border=2,
        )
        qr.add_data(str(qr_payload))
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color="#0f172a", back_color="#ffffff").convert("RGB")

    W, H = 760, 1040
    card = Image.new("RGB", (W, H), "#060b18")
    draw = ImageDraw.Draw(card)

    for y in range(H):
        t = y / max(1, H - 1)
        r = int(6 + (14 - 6) * t)
        g = int(11 + (26 - 11) * t)
        b = int(24 + (54 - 24) * t)
        draw.line([(0, y), (W, y)], fill=(r, g, b))

    f_title = _load_font(29, bold=True)
    f_sub = _load_font(18, bold=False)
    f_badge = _load_font(19, bold=True)
    f_amount = _load_font(38, bold=True)
    f_label = _load_font(18, bold=False)
    f_val = _load_font(22, bold=True)
    f_memo = _load_font(24, bold=True)
    f_foot = _load_font(16, bold=False)

    draw.rounded_rectangle([(24, 24), (W - 24, H - 24)], radius=34, fill="#0c152b", outline="#1e40af", width=2)

    draw.rounded_rectangle([(24, 24), (W - 24, 146)], radius=34, fill="#172f73")
    draw.rectangle([(24, 104), (W - 24, 146)], fill="#172f73")
    bar_w = (W - 48) // 3
    draw.rectangle([(24, 144), (24 + bar_w, 150)], fill="#06b6d4")
    draw.rectangle([(24 + bar_w, 144), (24 + bar_w * 2, 150)], fill="#3b82f6")
    draw.rectangle([(24 + bar_w * 2, 144), (W - 24, 150)], fill="#10b981")

    bank_str = str(deposit.get("bank") or "BANK").upper()
    draw.text((56, 68), "CHUYỂN KHOẢN NHANH 24/7", fill="#ffffff", anchor="lm", font=f_title)
    draw.text((56, 106), "LC79  •  Quét QR tự động điền đúng thông tin", fill="#bfdbfe", anchor="lm", font=f_sub)

    bw = max(118, int(draw.textlength(bank_str, font=f_badge)) + 36)
    bx2 = W - 52
    bx1 = bx2 - bw
    draw.rounded_rectangle([(bx1, 60), (bx2, 108)], radius=24, fill="#0f172a", outline="#38bdf8", width=2)
    draw.text(((bx1 + bx2) // 2, 84), bank_str, fill="#e0f2fe", anchor="mm", font=f_badge)

    qr_size = 392
    qx = (W - qr_size) // 2
    qy = 200
    pad = 26
    draw.rounded_rectangle(
        [(qx - pad + 4, qy - pad + 8), (qx + qr_size + pad + 4, qy + qr_size + pad + 8)],
        radius=28,
        fill="#050a14",
    )
    draw.rounded_rectangle(
        [(qx - pad, qy - pad), (qx + qr_size + pad, qy + qr_size + pad)],
        radius=28,
        fill="#ffffff",
        outline="#38bdf8",
        width=2,
    )
    qr_resized = qr_img.resize((qr_size, qr_size), Image.Resampling.NEAREST)
    card.paste(qr_resized, (qx, qy))

    tick_len, tick_w, c_tick = 32, 5, "#10b981"
    x0, y0, x1, y1 = qx - pad - 10, qy - pad - 10, qx + qr_size + pad + 10, qy + qr_size + pad + 10
    for (px, py, dx, dy) in (
        (x0, y0, tick_len, tick_len),
        (x1, y0, -tick_len, tick_len),
        (x0, y1, tick_len, -tick_len),
        (x1, y1, -tick_len, -tick_len),
    ):
        draw.line([(px, py), (px + dx, py)], fill=c_tick, width=tick_w)
        draw.line([(px, py), (px, py + dy)], fill=c_tick, width=tick_w)

    amount_int = int(deposit.get("amount") or 0)
    amount_str = f"{amount_int:,}".replace(",", ".") + " VNĐ"
    aw = max(290, int(draw.textlength(amount_str, font=f_amount)) + 68)
    ax1, ax2 = (W - aw) // 2, (W + aw) // 2
    ay1, ay2 = 648, 712
    draw.rounded_rectangle([(ax1, ay1), (ax2, ay2)], radius=32, fill="#062c22", outline="#10b981", width=2)
    draw.text((W // 2, (ay1 + ay2) // 2), amount_str, fill="#34d399", anchor="mm", font=f_amount)

    box_x1, box_x2 = 54, W - 54
    box_y1, box_y2 = 738, 948
    draw.rounded_rectangle([(box_x1, box_y1), (box_x2, box_y2)], radius=22, fill="#13203b", outline="#28406b", width=2)

    acc_num = str(deposit.get("account_number") or "").strip()
    stk_display = "Quét mã QR để xem STK" if (not acc_num or set(acc_num) == {"*"}) else acc_num
    acc_name = str(deposit.get("account_name") or "—").strip().upper()
    memo = str(deposit.get("message") or "—").strip()

    rows = [
        ("Ngân hàng nhận", bank_str),
        ("Số tài khoản", stk_display),
        ("Chủ tài khoản", acc_name),
    ]
    ry = box_y1 + 29
    for idx, (label, val) in enumerate(rows):
        draw.text((box_x1 + 24, ry), label, fill="#94a3b8", anchor="lm", font=f_label)
        val_fit = _fit_text(draw, val, f_val, 390)
        draw.text((box_x2 - 24, ry), val_fit, fill="#f8fafc", anchor="rm", font=f_val)
        if idx < len(rows) - 1:
            draw.line([(box_x1 + 20, ry + 22), (box_x2 - 20, ry + 22)], fill="#223557", width=1)
        ry += 44

    my1, my2 = box_y2 - 68, box_y2 - 14
    draw.rounded_rectangle([(box_x1 + 16, my1), (box_x2 - 16, my2)], radius=14, fill="#0b2847", outline="#38bdf8", width=2)
    draw.text((box_x1 + 32, (my1 + my2) // 2), "ND CK:", fill="#7dd3fc", anchor="lm", font=f_label)
    memo_fit = _fit_text(draw, memo, f_memo, 470)
    draw.text((box_x2 - 32, (my1 + my2) // 2), memo_fit, fill="#fde047", anchor="rm", font=f_memo)

    exp_ts = float(deposit.get("created_at") or time.time()) + int(deposit.get("expired") or 300)
    exp_str = datetime.fromtimestamp(exp_ts, tz=config.VN_TZ).strftime("%H:%M:%S %d/%m")
    draw.text(
        (W // 2, 974),
        "Vui lòng chuyển đúng số tiền & nội dung bắt buộc để cộng tiền tự động",
        fill="#cbd5e1",
        anchor="mm",
        font=f_foot,
    )
    draw.text((W // 2, 998), f"Mã QR có hiệu lực đến {exp_str} (VN)", fill="#64748b", anchor="mm", font=f_foot)

    out = io.BytesIO()
    card.save(out, format="PNG", optimize=True)
    return out.getvalue()


def parse_history_lines(data: Any) -> list[dict[str, Any]]:
    items = unwrap_list(data)
    out: list[dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        sid = it.get("id", it.get("session", it.get("Phien", it.get("sessionId"))))
        if sid is None:
            continue
        raw_res = norm_text(
            str(it.get("resultTruyenThong", it.get("Ket_qua", it.get("result", it.get("outcome", "")))))
        ).upper().replace(" ", "")
        if raw_res in ("TAI", "BIG", "OVER", "HIGH"):
            result = config.TAI
        elif raw_res in ("XIU", "SMALL", "UNDER", "LOW"):
            result = config.XIU
        else:
            continue
        dice = it.get("dices")
        if not isinstance(dice, (list, tuple)) or len(dice) != 3:
            dice = [it.get("Xuc_xac_1"), it.get("Xuc_xac_2"), it.get("Xuc_xac_3")]
        try:
            dice = [int(x) for x in dice]
            if len(dice) != 3 or any(x < 1 or x > 6 for x in dice):
                dice = []
        except (TypeError, ValueError):
            dice = []
        raw_tot = it.get("point", it.get("Tong", it.get("total")))
        try:
            total = int(raw_tot) if raw_tot is not None else (sum(dice) if dice else None)
        except (TypeError, ValueError):
            total = sum(dice) if dice else None
        try:
            nsid: Any = int(str(sid).strip())
        except (TypeError, ValueError):
            nsid = str(sid).strip()
        out.append({"session": nsid, "dice": dice, "total": total, "result": result})
    uniq = {r["session"]: r for r in out}
    return sorted(uniq.values(), key=lambda x: sid_sort_key(x["session"]))


def fetch_history(table: str, limit: int = 500) -> list[dict[str, Any]]:
    cfg = config.TABLES[table]
    headers = {"User-Agent": "Mozilla/5.0", "Origin": cfg["origin"]}
    for url in (cfg["history"], cfg.get("fallback", "")):
        if not url:
            continue
        try:
            resp = requests.get(url, headers=headers, timeout=12)
            if resp.status_code != 200:
                continue
            payload = resp.json()
            rows = parse_history_lines(payload)
            if rows:
                return rows[-limit:]
        except Exception as exc:
            log.warning("Lỗi tải lịch sử %s: %s", table, str(exc)[:100])
    return []


class LC79Client:

    def __init__(self, username: str = "", nickname: str = "", access_token: str = "", jwt: str = "", password_md5: str = ""):
        self.username = username
        self.nickname = nickname
        self.access_token = access_token
        self.jwt = jwt
        self.password_md5 = password_md5
        self._lock = threading.RLock()
        self.on_auth_rotated = None

    @classmethod
    def login(cls, username: str, password_plain: str, *, is_md5: bool = False) -> tuple["LC79Client | None", int, str]:
        username = str(username or "").strip()
        if not username or not password_plain:
            return None, 0, "Thiếu tài khoản hoặc mật khẩu"
        pw_md5 = str(password_plain).strip().lower() if is_md5 else md5_hex(password_plain)
        try:
            r1 = requests.get(
                config.LC79_LOGIN_URL,
                params={"c": "3", "un": username, "pw": pw_md5, "cp": "R", "cl": "R", "pf": "web", "at": ""},
                headers=dict(config.LC79_HEADERS),
                timeout=18,
            )
            try:
                body1 = r1.json()
            except ValueError:
                return None, 0, f"API đăng nhập trả dữ liệu lỗi (HTTP {r1.status_code})"
            if r1.status_code >= 400 or not isinstance(body1, dict) or (
                body1.get("success") is not True and str(body1.get("errorCode")) != "0"
            ):
                err_code = body1.get("errorCode") if isinstance(body1, dict) else ""
                code_map = {
                    1007: "Sai tài khoản hoặc mật khẩu",
                    1109: "Tài khoản đang bị khóa",
                    2001: "Tài khoản cần đổi biệt danh trên web game trước",
                }
                detail = code_map.get(int(err_code) if str(err_code).isdigit() else -1) or safe_message(body1) or "LC79 từ chối đăng nhập"
                return None, 0, detail

            access = str(body1.get("accessToken") or "").strip()
            sess_key = str(body1.get("sessionKey") or "").strip()
            if not access or not sess_key:
                return None, 0, "Thiếu accessToken/sessionKey ở bước 1"

            nickname = decode_session_nickname(sess_key, body1, username)

            r2 = requests.post(
                config.LC79_WLB + "/v1/lobby/auth/login",
                params={"cp": "R", "cl": "R", "pf": "web", "at": ""},
                headers=dict(config.LC79_HEADERS),
                json={"nickName": nickname, "accessToken": access},
                timeout=18,
            )
            try:
                body2 = r2.json()
            except ValueError:
                body2 = {"message": (r2.text or "")[:180]}
            if r2.status_code >= 400:
                return None, 0, safe_message(body2) or f"Lobby HTTP {r2.status_code}"
            b2_inner = unwrap_dict(body2)
            jwt = str(b2_inner.get("token") or b2_inner.get("jwt") or body2.get("token") or "").strip()
            if not jwt:
                return None, 0, safe_message(body2) or "Lobby không trả JWT"

            client = cls(username=username, nickname=nickname, access_token=access, jwt=jwt, password_md5=pw_md5)
            bal = client.get_balance()
            if bal is None:
                remote = body2.get("remoteLoginResp") if isinstance(body2, dict) else {}
                bal = parse_int_money(remote.get("money") if isinstance(remote, dict) else 0, 0) or 0
            return client, int(bal), ""
        except requests.RequestException:
            return None, 0, "Không kết nối được máy chủ LC79. Thử lại sau."
        except Exception as exc:
            log.warning("Login exception: %s", str(exc)[:120])
            return None, 0, "Đăng nhập thất bại. Vui lòng thử lại."

    def refresh_jwt(self) -> str:
        with self._lock:
            if self.jwt:
                try:
                    rr = requests.post(
                        config.LC79_WLB + "/v1/lobby/auth/refresh",
                        headers={**config.LC79_HEADERS, "Authorization": f"Bearer {self.jwt}"},
                        json={},
                        timeout=14,
                    )
                    if rr.status_code < 400:
                        data = rr.json()
                        new_jwt = str(unwrap_dict(data).get("token") or data.get("token") or "").strip()
                        if new_jwt:
                            self.jwt = new_jwt
                            if self.on_auth_rotated:
                                self.on_auth_rotated(self.username, self.nickname, self.access_token, self.jwt)
                            return self.jwt
                except Exception:
                    pass

            if self.password_md5 and self.username:
                r1 = requests.get(
                    config.LC79_LOGIN_URL,
                    params={"c": "3", "un": self.username, "pw": self.password_md5, "cp": "R", "cl": "R", "pf": "web", "at": ""},
                    headers=dict(config.LC79_HEADERS),
                    timeout=18,
                )
                b1 = r1.json()
                if r1.status_code >= 400 or (b1.get("success") is not True and str(b1.get("errorCode")) != "0"):
                    raise RuntimeError(safe_message(b1) or "Không cấp lại được AccessToken")
                self.access_token = str(b1.get("accessToken") or "").strip()
                self.nickname = decode_session_nickname(str(b1.get("sessionKey") or ""), b1, self.username)

            r2 = requests.post(
                config.LC79_WLB + "/v1/lobby/auth/login",
                params={"cp": "R", "cl": "R", "pf": "web", "at": ""},
                headers=dict(config.LC79_HEADERS),
                json={"nickName": self.nickname, "accessToken": self.access_token},
                timeout=18,
            )
            b2 = r2.json()
            if r2.status_code >= 400 or is_auth_expired(r2.status_code, b2):
                raise RuntimeError(safe_message(b2) or "Phiên LC79 hết hạn, vui lòng đăng nhập lại")
            new_jwt = str(unwrap_dict(b2).get("token") or b2.get("token") or "").strip()
            if not new_jwt:
                raise RuntimeError("Lobby không cấp JWT mới")
            self.jwt = new_jwt
            if self.on_auth_rotated:
                self.on_auth_rotated(self.username, self.nickname, self.access_token, self.jwt)
            return self.jwt

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        timeout: int = 15,
        retry_auth: bool = True,
    ) -> Any:
        def _do(tok: str):
            q = {"cp": "R", "cl": "R", "pf": "web", "at": tok}
            if params:
                q.update(params)
            headers = {**config.LC79_HEADERS, "Authorization": f"Bearer {tok}"}
            resp = requests.request(method.upper(), url, params=q, json=payload, headers=headers, timeout=timeout)
            try:
                body = resp.json()
            except ValueError:
                body = {"message": (resp.text or "")[:240]}
            return resp, body

        resp, body = _do(self.jwt)
        if is_auth_expired(resp.status_code, body) and retry_auth:
            new_tok = self.refresh_jwt()
            resp, body = _do(new_tok)
        if is_auth_expired(resp.status_code, body):
            raise RuntimeError("Phiên LC79 đã hết hạn. Vui lòng /login lại.")
        if resp.status_code >= 400:
            raise RuntimeError(safe_message(body) or f"LC79 HTTP {resp.status_code}")
        return body

    def get_balance(self) -> int | None:
        for url in (config.PROFILE_BALANCE_URL, config.ACCOUNT_URL):
            try:
                body = self.request("GET", url, timeout=10)
                val = parse_int_money(find_nested_value(body, ("balance", "money", "availableBalance")), None)
                if val is not None:
                    return val
            except Exception:
                continue
        return None

    def get_jackpots(self) -> dict[str, int]:
        try:
            body = self.request("GET", config.JACKPOT_REST_URL, timeout=10)
            out: dict[str, int] = {}
            if isinstance(body, dict):
                for k, v in body.items():
                    if isinstance(v, list) and len(v) >= 3 and v[2] is not None:
                        out[k] = int(round(float(v[2])))
            return out
        except Exception:
            return {}

    def change_password(self, current_plain: str, new_plain: str) -> str:
        if not current_plain or not new_plain:
            raise ValueError("Thiếu mật khẩu cũ hoặc mật khẩu mới")
        if len(new_plain) < 6:
            raise ValueError("Mật khẩu mới nên từ 6 ký tự trở lên")
        old_md5 = md5_hex(current_plain)
        new_md5 = md5_hex(new_plain)
        raw = self.request(
            "POST",
            config.CHANGE_PASSWORD_URL,
            payload={"currentPassword": old_md5, "newPassword": new_md5},
        )
        body = raw if isinstance(raw, dict) else {}
        if body.get("code") in (0, "0") or body.get("success") is True:
            self.password_md5 = new_md5
            return new_md5
        raise RuntimeError(safe_message(body) or "Đổi mật khẩu thất bại")

    def create_deposit(self, amount: int) -> dict[str, Any]:
        amt = int(amount)
        if amt < config.MIN_DEPOSIT_BANK:
            raise ValueError(f"Số tiền nạp tối thiểu {config.MIN_DEPOSIT_BANK:,}".replace(",", ".") + "đ")
        if amt > config.MAX_DEPOSIT_BANK:
            raise ValueError(f"Số tiền nạp tối đa {config.MAX_DEPOSIT_BANK:,}".replace(",", ".") + "đ")
        raw = self.request(
            "GET",
            config.CASH_IN_BANK_URL,
            params={"amount": amt},
            timeout=18,
        )
        body = raw if isinstance(raw, dict) else {}
        data_obj = body.get("data") if isinstance(body.get("data"), dict) else {}
        has_dep_fields = any(data_obj.get(k) for k in ("qr", "qrCode", "qr_code", "receiver", "number", "msg", "url"))
        ok = (
            body.get("code") in (0, 1, "0", "1")
            or body.get("success") is True
            or str(body.get("message", "")).lower() == "success"
            or has_dep_fields
        )
        if not ok:
            raise RuntimeError(safe_message(body) or "Không tạo được lệnh nạp")
        return parse_deposit_payload(amt, raw)

    def _get_bank_name_map(self) -> dict[str, str]:
        try:
            raw = self.request("GET", config.LIST_BANK_CASHOUT_URL, timeout=10)
            rows = unwrap_list(raw)
            out: dict[str, str] = {}
            for r in rows:
                if not isinstance(r, dict):
                    continue
                code = str(r.get("code") or r.get("bankCode") or r.get("type") or "").strip().upper()
                name = str(r.get("short") or r.get("name") or r.get("bankName") or "").strip()
                if code and name:
                    out[code] = name
            return out
        except Exception:
            return {}

    def get_linked_banks(self) -> list[dict[str, Any]]:
        raw = self.request("GET", config.WALLET_USED_URL, params={"type": "bank"}, timeout=12)
        banks = normalize_linked_banks(raw, bank_name_map=self._get_bank_name_map())
        if banks:
            return banks
        try:
            raw2 = self.request("GET", config.LIST_BANK_CASHOUT_URL, timeout=10)
            return normalize_linked_banks(raw2)
        except Exception:
            return []

    def get_withdraw_config(self) -> dict[str, Any]:
        minimum = config.MIN_WITHDRAW_BANK
        maximum = config.MAX_WITHDRAW_BANK
        need_otp = False
        denoms: list[int] = list(config.WITHDRAW_PRESETS)
        try:
            raw = self.request("POST", config.PAYMENT_CONFIG_URL, payload={}, timeout=12)
            cfg_min = parse_int_money(
                find_nested_value(raw, ("XUT_MIN_AMOUNT_CAN_WITHDRAW_BANK", "MIN_AMOUNT_CAN_WITHDRAW_BANK")), 0
            )
            cfg_max = parse_int_money(
                find_nested_value(raw, ("XUT_MAX_AMOUNT_CAN_WITHDRAW_BANK", "MAX_AMOUNT_CAN_WITHDRAW_BANK")), 0
            )
            if cfg_min and cfg_min > 0:
                minimum = int(cfg_min)
            if cfg_max and cfg_max > 0:
                maximum = int(cfg_max)
            otp_flag = find_nested_value(raw, ("NEED_CHECK_OTP_CASH_OUT",))
            if isinstance(otp_flag, bool):
                need_otp = otp_flag
            elif isinstance(otp_flag, str):
                need_otp = otp_flag.strip().lower() in ("true", "1", "yes")
            raw_denoms = find_nested_value(raw, ("MENH_GIA_RUT_BANK",))
            if isinstance(raw_denoms, list):
                parsed = sorted({n for n in (parse_int_money(x, 0) for x in raw_denoms) if n and n >= minimum})
                if parsed:
                    denoms = parsed
        except Exception as exc:
            log.warning("Không đọc được payment config: %s", str(exc)[:100])
        return {"denominations": denoms, "minimum": minimum, "maximum": maximum, "need_otp": need_otp}

    def request_otp_cash_out(self) -> dict[str, Any]:
        raw = self.request("GET", config.OTP_CASH_OUT_URL, timeout=12)
        return raw if isinstance(raw, dict) else {"message": str(raw)}

    def withdraw(self, amount: int, bank_index: int = 0, otp: str = "") -> dict[str, Any]:
        amt = int(amount)
        banks = self.get_linked_banks()
        if not banks:
            raise RuntimeError("Không tìm thấy ngân hàng đã liên kết (wallet-used trống).")
        bank = next((b for b in banks if b["index"] == bank_index), banks[0])
        cfg = self.get_withdraw_config()
        if cfg["minimum"] and amt < cfg["minimum"]:
            raise ValueError(f"Số tiền rút tối thiểu là {cfg['minimum']:,}".replace(",", ".") + "đ")
        if cfg["maximum"] and amt > cfg["maximum"]:
            raise ValueError(f"Số tiền rút tối đa là {cfg['maximum']:,}".replace(",", ".") + "đ")
        bal = self.get_balance()
        if bal is not None and amt > bal:
            raise ValueError(f"Số dư không đủ (hiện có {bal:,}".replace(",", ".") + "đ)")

        payload = {
            "type": bank["bankCode"].upper(),
            "number": bank["accountNumber"],
            "name": bank["accountName"].upper(),
            "amount": amt,
            "otp": str(otp or "").strip(),
        }
        raw = self.request("POST", config.CASH_OUT_BANK_URL, payload=payload, timeout=18)
        body = raw if isinstance(raw, dict) else {}
        code = body.get("code")
        ok = code in (0, 1, "0", "1") or body.get("success") is True
        if not ok:
            if str(code) == "-13":
                raise RuntimeError("Chủ tài khoản phải trùng với lần rút trước (mã -13).")
            raise RuntimeError(safe_message(body) or "LC79 từ chối lệnh rút")
        cur_money = parse_int_money(body.get("current_money"), None)
        return {
            "amount": amt,
            "bank": bank["bankCode"],
            "account_tail": bank["accountNumber"][-4:],
            "account_name": bank["accountName"],
            "message": safe_message(body) or "Lệnh rút đang được xử lý",
            "current_money": cur_money,
        }

    def get_xocdia_history(self, limit: int = 40) -> list[dict[str, Any]]:
        try:
            raw = self.request(
                "GET",
                config.XOCDIA_BET_HISTORY_URL,
                params={"page": 1, "limit": max(1, min(int(limit), 100))},
                timeout=12,
            )
            docs = raw.get("docs") if isinstance(raw, dict) else unwrap_list(raw)
            out: list[dict[str, Any]] = []
            for d in docs or []:
                if not isinstance(d, dict):
                    continue
                sid = d.get("session_id") or d.get("id")
                res = str(d.get("resultTruyenThong") or "").strip().lower()
                if sid is None or res not in (config.XD_CHAN, config.XD_LE):
                    continue
                out.append({
                    "session": sid,
                    "result": res,
                    "vi": str(d.get("resultVi") or "").strip().lower(),
                    "dices": list(d.get("dices") or []),
                })
            return sorted(out, key=lambda x: sid_sort_key(x["session"]))
        except Exception as exc:
            log.warning("Không tải được lịch sử Xóc Đĩa: %s", str(exc)[:100])
            return []

    def get_deposit_history(self, limit: int = 10, channel_id: int = 2) -> list[dict[str, Any]]:
        raw = self.request(
            "GET",
            config.LC79_WSSLOT + "/v1/lobby/transaction/history",
            params={"limit": max(1, min(limit, 30)), "channel_id": int(channel_id), "type": "DEPOSIT"},
        )
        rows = unwrap_list(raw)
        return [
            {
                "id": str(r.get("id") or ""),
                "amount": parse_int_money(r.get("amount"), 0) or 0,
                "status": str(r.get("status") or "Chờ xử lý"),
                "time": str(r.get("dateTime") or ""),
                "content": str(r.get("content") or r.get("reason") or ""),
            }
            for r in rows[:limit]
            if isinstance(r, dict)
        ]

    def get_withdraw_history(self, limit: int = 6) -> list[dict[str, Any]]:
        raw = self.request(
            "GET",
            config.LC79_WSSLOT + "/v1/lobby/transaction/history",
            params={"limit": max(1, min(limit, 30)), "channel_id": 2, "type": "WITHDRAW"},
        )
        rows = unwrap_list(raw)
        return [
            {
                "id": str(r.get("id") or ""),
                "amount": parse_int_money(r.get("amount"), 0) or 0,
                "status": str(r.get("status") or "Đang xử lý"),
                "time": str(r.get("dateTime") or ""),
                "reason": str(r.get("reason") or r.get("content") or ""),
            }
            for r in rows[:limit]
            if isinstance(r, dict)
        ]
