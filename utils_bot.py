from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import io
import requests
try:
    import qrcode
except Exception:
    qrcode = None
from requests.adapters import HTTPAdapter

import config
import ui
from lc79_client import LC79Client

try:
    from PIL import Image, ImageEnhance, ImageOps
except ImportError:
    Image = None
    ImageEnhance = None
    ImageOps = None

try:
    import pytesseract
except ImportError:
    pytesseract = None

try:
    from telethon import TelegramClient, events, functions
    from telethon.errors import FloodWaitError, SessionPasswordNeededError
    from telethon.sessions import StringSession
except ImportError:
    TelegramClient = None
    events = None
    functions = None
    FloodWaitError = Exception
    SessionPasswordNeededError = Exception
    StringSession = None

log = logging.getLogger("utils_bot")

ZAKA_BOT_USERNAME = "zakadeep_bot"
ZAKA_BOT_ID = 8814228345
XNB_BOT_USERNAME = "XNB77_bot"
XNB_BOT_ID = 9110388178
TKGM_BOT_USERNAME = "tkgame"
TKGM_BOT_ID = 8415539106

LC79_CODE_CHANNEL = "@codelaucuagame"
LC79_CODE_CHANNEL_ID = -1002237214360
TKGM_CODE_CHANNEL = "@TkGameChannel"
TKGM_CODE_CHANNEL_ID = -1004461619286

REQUIRED_CHANNELS = [
    ("@XNB77", -1004393702278),
    ("@zaka", -1004480076762),
    (LC79_CODE_CHANNEL, LC79_CODE_CHANNEL_ID),
    (TKGM_CODE_CHANNEL, TKGM_CODE_CHANNEL_ID),
]
BDSD_GROUP_ID = -1003806492891
KEEP_CHAT_IDS = {
    BDSD_GROUP_ID,
    -1004393702278,
    -1004480076762,
    LC79_CODE_CHANNEL_ID,
    TKGM_CODE_CHANNEL_ID,
    ZAKA_BOT_ID,
    XNB_BOT_ID,
    TKGM_BOT_ID,
}
KEEP_USERNAMES = {
    "xnb77",
    "zaka",
    "codelaucuagame",
    "tkgamechannel",
    "zakadeep_bot",
    "xnb77_bot",
    "tkgame",
}

PROTECTED_PHONE_SUFFIX = "327387944"
PROTECTED_USERNAMES = {"saiginh200"}

PING_INTERVAL_SEC = 300
CHECKIN_HOUR_VN = 12
CHECKIN_MINUTE_VN = 0
AUTOCODE_PRICE = 5555
AUTOCODE_BANK_NAME = "TPBank"
AUTOCODE_BANK_BIN = "970423"
AUTOCODE_STK = "24032506210"
AUTOCODE_OWNER = "HOANG THANH TUNG"
AUTOCODE_QR_COOLDOWN = 60.0
AUTOCODE_QR_TTL = 600.0
MAX_REDEEM_ACCOUNTS_USER = 2
LC79_REDEEM_URL = "https://gameapi.tele68.com/v1/giftcode/redemption?cp=R&cl=R&pf=web&at="

VI_LANG_KEYWORDS = ("tiếng việt", "tieng viet", "vietnamese", "🇻🇳")
DAILY_MENU_KEYWORDS = (
    "6m/ngày", "6m/day", "nhận 6m", "nhan 6m", "6m",
    "daily", "reward", "gift", "check-in", "checkin",
    "每日", "签到", "领取", "奖励", "禮包", "領取", "獎勵",
    "매일", "보상", "출석", "報酬", "受け取", "デイリー",
    "ежеднев", "награда", "подарок",
    "recompensa", "diari", "récompense", "quotidien",
    "belohnung", "täglich", "premi", "مكافأة", "يومي",
    "รางวัล", "รายวัน", "hadiah", "harian", "ödül", "günlük",
    "🎁",
)
CLAIM_BTN_KEYWORDS = (
    "claim daily", "claim", "6,000,000", "6000000",
    "nhận hàng ngày", "nhận 6m", "nhan 6m", "nhận ngay",
    "领取", "簽到", "領取", "立即领取", "签到",
    "받기", "수령", "受け取る", "受領",
    "забрать", "получить", "reclamar", "réclamer",
    "einlösen", "abholen", "resgatar", "riscatta",
    "استلام", "รับ", "klaim", "al", "🎁",
)

TKGM_RE = re.compile(r"TKGM[A-Z0-9]{1,4}-[A-Z0-9]{6}-[A-Z0-9]{6}")
INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
URL_RE = re.compile(r"https?://\S+|t\.me/\S+", re.I)


def _norm_digits(s: str) -> str:
    return re.sub(r"\D", "", str(s or ""))


def is_protected_account(phone: str = "", username: str = "") -> bool:
    digits = _norm_digits(phone)
    if digits and digits.endswith(PROTECTED_PHONE_SUFFIX):
        return True
    uname = str(username or "").strip().lstrip("@").lower()
    if uname and uname in PROTECTED_USERNAMES:
        return True
    return False


def _btn_matches(text: str, keywords: tuple[str, ...]) -> bool:
    low = str(text or "").strip().lower()
    return any(kw in low for kw in keywords)


def fix_hex_ocr(s: str) -> str:
    t = s.upper().replace(" ", "")
    parts = t.split("-")
    if len(parts) == 3:
        trans = str.maketrans({"O": "0", "Q": "0", "I": "1", "L": "1", "S": "5"})
        parts[1] = parts[1].translate(trans)
        parts[2] = parts[2].translate(trans)
        return "-".join(parts)
    return t


def extract_tkgm_codes(text: str) -> list[str]:
    clean = INVISIBLE_RE.sub("", str(text or "")).upper()
    clean = re.sub(r"\s*-\s*", "-", clean)
    found: list[str] = []
    for m in re.finditer(r"TKG[A-Z0-9]{1,5}-[A-Z0-9]{5,7}-[A-Z0-9]{5,7}", clean):
        cand = fix_hex_ocr(m.group(0))
        if TKGM_RE.fullmatch(cand) and cand not in found:
            found.append(cand)
    return found


os.environ.setdefault("OMP_THREAD_LIMIT", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

_TKGM_OCR_CFG = "--oem 1 --psm 6 --dpi 150 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"


def _prep_tkgm_col(col_img: Any) -> Any:
    g = col_img.convert("L")
    # Keep width compact for Render Free CPU (prevents multi-minute thrashing)
    if g.width > 620:
        nh = max(1, int(g.height * (620 / g.width)))
        g = g.resize((620, nh), Image.BILINEAR)
    g = ImageOps.autocontrast(g, cutoff=1)
    # Invert dark navy background so text is dark on white for Tesseract
    mean_px = sum(g.resize((24, 24)).getdata()) / 576.0
    if mean_px < 120:
        g = ImageOps.invert(g)
    g = g.point(lambda p: 0 if p < 145 else 255)
    return g


def extract_tkgm_col_from_image(img_bytes: bytes, side: str = "left") -> tuple[list[str], int]:
    t0 = time.time()
    if not img_bytes or Image is None or pytesseract is None:
        return [], 0
    try:
        os.environ["OMP_THREAD_LIMIT"] = "1"
        img = Image.open(io.BytesIO(img_bytes))
        w, h = img.size
        box = img.crop((0, int(h * 0.17), w, int(h * 0.86)))
        bw, bh = box.size
        if side == "left":
            col = box.crop((0, 0, int(bw * 0.51), bh))
        elif side == "right":
            col = box.crop((int(bw * 0.49), 0, bw, bh))
        else:
            col = box
        proc = _prep_tkgm_col(col)
        raw = pytesseract.image_to_string(proc, config=_TKGM_OCR_CFG, timeout=15)
        codes = extract_tkgm_codes(raw)
        return codes, int((time.time() - t0) * 1000)
    except Exception as exc:
        log.warning("TKGM OCR (%s) err: %s", side, str(exc)[:120])
        return [], int((time.time() - t0) * 1000)


def extract_tkgm_codes_from_image(img_bytes: bytes) -> tuple[list[str], int]:
    t0 = time.time()
    c1, _ = extract_tkgm_col_from_image(img_bytes, "left")
    c2, _ = extract_tkgm_col_from_image(img_bytes, "right")
    codes: list[str] = []
    for c in c1 + c2:
        if c not in codes:
            codes.append(c)
    return codes, int((time.time() - t0) * 1000)


def extract_lc79_codes(text: str) -> list[str]:
    clean = INVISIBLE_RE.sub("", str(text or ""))
    clean = URL_RE.sub(" ", clean)
    drop4 = bool(re.search(r"bỏ\s*4\s*(?:chữ|ký tự|kí tự)\s*đầu", clean, re.I))
    out: list[str] = []
    for raw in re.findall(r"\b[A-Za-z0-9]{6,20}\b", clean):
        up = raw.upper()
        if up.isdigit() or up.startswith("TKGM") or up in {"HTTPS", "HTTP", "LC79", "GIFTCODE", "CODE", "MINIGAME"}:
            continue
        if not any(ch.isalpha() for ch in up):
            continue
        cands = [up]
        if up.startswith("LC79") and len(up) >= 10:
            cands.append(up[4:])
        elif drop4 and len(up) >= 10:
            cands.insert(0, up[4:])
        for c in cands:
            if 6 <= len(c) <= 16 and c not in out:
                out.append(c)
    return out[:6]



def _emv_tlv(tag: str, val: str) -> str:
    return f"{tag}{len(val):02d}{val}"


def _crc16_ccitt(data: str) -> str:
    crc = 0xFFFF
    for b in data.encode("utf-8"):
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def build_vietqr_payload(bank_bin: str, stk: str, amount: int, memo: str) -> str:
    acc_info = _emv_tlv("00", "A000000727") + _emv_tlv(
        "01", _emv_tlv("00", bank_bin) + _emv_tlv("01", stk)
    ) + _emv_tlv("02", "QRIBFTTA")
    add_data = _emv_tlv("08", memo[:50])
    body = (
        _emv_tlv("00", "01")
        + _emv_tlv("01", "12")
        + _emv_tlv("38", acc_info)
        + _emv_tlv("53", "704")
        + _emv_tlv("54", str(int(amount)))
        + _emv_tlv("58", "VN")
        + _emv_tlv("62", add_data)
        + "6304"
    )
    return body + _crc16_ccitt(body)


def build_tpbank_qr_png(tg_id: int) -> bytes:
    memo = f"autocode{tg_id}"
    payload = build_vietqr_payload(AUTOCODE_BANK_BIN, AUTOCODE_STK, AUTOCODE_PRICE, memo)
    if qrcode is None or Image is None:
        try:
            url = (
                f"https://img.vietqr.io/image/{AUTOCODE_BANK_BIN}-{AUTOCODE_STK}-compact2.png"
                f"?amount={AUTOCODE_PRICE}&addInfo={memo}&accountName=HOANG%20THANH%20TUNG"
            )
            r = requests.get(url, timeout=8)
            if r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n":
                return r.content
        except Exception:
            pass
        return b""
    from PIL import ImageDraw, ImageFont
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
    qr.add_data(payload)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#111827", back_color="#FFFFFF").convert("RGB").resize((420, 420))

    w, h = 560, 740
    card = Image.new("RGB", (w, h), "#0F172A")
    draw = ImageDraw.Draw(card)
    draw.rectangle([0, 0, w, 92], fill="#5B21B6")
    draw.rectangle([0, 92, w, 98], fill="#F59E0B")
    try:
        f_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 28)
        f_sub = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 19)
        f_lbl = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 21)
    except Exception:
        f_title = f_sub = f_lbl = ImageFont.load_default()

    draw.text((w // 2, 34), "TPBANK  •  VIETQR", fill="#FFFFFF", font=f_title, anchor="mm")
    draw.text((w // 2, 68), "TIEN ICH AUTO CODE LC79  •  5.555 VND/NGAY", fill="#FDE68A", font=f_sub, anchor="mm")

    draw.rounded_rectangle([54, 122, w - 54, 574], radius=24, fill="#FFFFFF", outline="#F59E0B", width=3)
    card.paste(qr_img, ((w - 420) // 2, 138))

    draw.text((w // 2, 606), f"STK: {AUTOCODE_STK}", fill="#F8FAFC", font=f_title, anchor="mm")
    draw.text((w // 2, 642), f"CHU TK: {AUTOCODE_OWNER}", fill="#CBD5E1", font=f_sub, anchor="mm")
    draw.text((w // 2, 678), "SO TIEN: 5.555 VND", fill="#34D399", font=f_lbl, anchor="mm")
    draw.text((w // 2, 710), f"NOI DUNG: {memo}", fill="#FBBF24", font=f_lbl, anchor="mm")

    buf = io.BytesIO()
    card.save(buf, format="PNG")
    return buf.getvalue()



def parse_incoming_amount_vnd(text: str) -> int:
    """Parse incoming credit (+amount VND/VNĐ/đ/d), ignoring outgoing debits (-)."""
    raw = str(text or "")
    m = re.search(r"\+\s*([0-9][0-9.,\s]{0,20})\s*(?:VND|VNĐ|đ|d)\b", raw, flags=re.IGNORECASE)
    if not m:
        return 0
    digits = re.sub(r"[.,\s]", "", m.group(1))
    try:
        val = int(digits)
        return val if val > 0 else 0
    except ValueError:
        return 0


def parse_bdsd_autocode(text: str) -> tuple[int, int] | None:
    """Return (tg_user_id, incoming_amount) if message matches incoming +amount and AUTOCODE<id>."""
    amount = parse_incoming_amount_vnd(text)
    if amount < AUTOCODE_PRICE:
        return None
    norm = re.sub(r"\s+", " ", str(text or "").upper()).strip()
    # Match full Telegram user ID (word boundary avoids autocode123 matching autocode1234)
    m = re.search(r"\bAUTOCODE\s*([0-9]{5,15})\b", norm)
    if not m:
        return None
    try:
        uid = int(m.group(1))
    except ValueError:
        return None
    return (uid, amount) if uid > 0 else None


class UtilsStore:
    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or config.DB_PATH
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path, timeout=15)
        c.row_factory = sqlite3.Row
        return c

    def _init_db(self) -> None:
        with self._lock, self._conn() as c:
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS tg_accounts (
                    tg_user_id INTEGER PRIMARY KEY,
                    owner_id INTEGER NOT NULL,
                    phone TEXT DEFAULT '',
                    username TEXT DEFAULT '',
                    display_name TEXT DEFAULT '',
                    session_str TEXT NOT NULL,
                    is_protected INTEGER DEFAULT 0,
                    xnb_lang_set INTEGER DEFAULT 0,
                    last_checkin_day TEXT DEFAULT '',
                    last_status TEXT DEFAULT '',
                    created_at REAL DEFAULT 0
                )
                """
            )
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS redeem_accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    password_md5 TEXT NOT NULL,
                    nickname TEXT DEFAULT '',
                    jwt TEXT DEFAULT '',
                    access_token TEXT DEFAULT '',
                    balance INTEGER DEFAULT 0,
                    last_result TEXT DEFAULT 'Sẵn sàng',
                    owner_id INTEGER DEFAULT 0,
                    updated_at REAL DEFAULT 0
                )
                """
            )
            try:
                c.execute("ALTER TABLE redeem_accounts ADD COLUMN owner_id INTEGER DEFAULT 0")
            except Exception:
                pass
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS ping_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id INTEGER NOT NULL,
                    url TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    last_status TEXT DEFAULT 'Chờ ping',
                    last_ms INTEGER DEFAULT 0,
                    last_checked REAL DEFAULT 0,
                    fail_count INTEGER DEFAULT 0
                )
                """
            )
            c.execute("CREATE TABLE IF NOT EXISTS checkin_meta (k TEXT PRIMARY KEY, v TEXT DEFAULT '')")
            c.execute("CREATE TABLE IF NOT EXISTS paid_users (tg_user_id INTEGER PRIMARY KEY, expires_at REAL DEFAULT 0, updated_at REAL DEFAULT 0)")
            c.execute("CREATE TABLE IF NOT EXISTS bdsd_processed (msg_key TEXT PRIMARY KEY, tg_user_id INTEGER DEFAULT 0, amount INTEGER DEFAULT 0, created_at REAL DEFAULT 0)")
            c.commit()

    # --- Shared Telegram accounts ---
    def save_tg_account(self, *, tg_user_id: int, owner_id: int, phone: str, username: str, display_name: str, session_str: str) -> bool:
        prot = 1 if is_protected_account(phone, username) else 0
        with self._lock, self._conn() as c:
            c.execute(
                """
                INSERT INTO tg_accounts (tg_user_id, owner_id, phone, username, display_name, session_str, is_protected, xnb_lang_set, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                ON CONFLICT(tg_user_id) DO UPDATE SET
                    owner_id=excluded.owner_id, phone=excluded.phone, username=excluded.username,
                    display_name=excluded.display_name, session_str=excluded.session_str, is_protected=excluded.is_protected
                """,
                (tg_user_id, owner_id, phone, username, display_name, session_str, prot, time.time()),
            )
            c.commit()
        return bool(prot)

    def list_tg_accounts(self) -> list[dict[str, Any]]:
        with self._lock, self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM tg_accounts ORDER BY is_protected DESC, created_at ASC").fetchall()]

    def delete_tg_account(self, tg_user_id: int) -> bool:
        with self._lock, self._conn() as c:
            row = c.execute("SELECT is_protected, phone, username FROM tg_accounts WHERE tg_user_id=?", (tg_user_id,)).fetchone()
            if not row or row["is_protected"] or is_protected_account(row["phone"], row["username"]):
                return False
            c.execute("DELETE FROM tg_accounts WHERE tg_user_id=?", (tg_user_id,))
            c.commit()
            return True

    def mark_xnb_lang_set(self, tg_user_id: int) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE tg_accounts SET xnb_lang_set=1 WHERE tg_user_id=?", (tg_user_id,))
            c.commit()

    def update_checkin_status(self, tg_user_id: int, day_str: str, status: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE tg_accounts SET last_checkin_day=?, last_status=? WHERE tg_user_id=?", (day_str, status[:240], tg_user_id))
            c.commit()

    # --- LC79 Game Redeem accounts ---
    def save_redeem_account(self, *, username: str, password_md5: str, nickname: str, jwt: str, access_token: str, balance: int, owner_id: int = 0) -> None:
        with self._lock, self._conn() as c:
            c.execute(
                """
                INSERT INTO redeem_accounts (username, password_md5, nickname, jwt, access_token, balance, last_result, owner_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'Sẵn sàng', ?, ?)
                ON CONFLICT(username) DO UPDATE SET
                    password_md5=excluded.password_md5, nickname=excluded.nickname, jwt=excluded.jwt,
                    access_token=excluded.access_token, balance=excluded.balance,
                    owner_id=CASE WHEN excluded.owner_id > 0 THEN excluded.owner_id ELSE redeem_accounts.owner_id END,
                    updated_at=excluded.updated_at
                """,
                (username, password_md5, nickname, jwt, access_token, int(balance), int(owner_id), time.time()),
            )
            c.commit()

    def list_redeem_accounts(self, owner_id: int | None = None) -> list[dict[str, Any]]:
        with self._lock, self._conn() as c:
            if owner_id is not None:
                return [dict(r) for r in c.execute("SELECT * FROM redeem_accounts WHERE owner_id=? ORDER BY id ASC", (int(owner_id),)).fetchall()]
            return [dict(r) for r in c.execute("SELECT * FROM redeem_accounts ORDER BY id ASC").fetchall()]

    def count_redeem_accounts(self, owner_id: int) -> int:
        with self._lock, self._conn() as c:
            row = c.execute("SELECT COUNT(*) AS cnt FROM redeem_accounts WHERE owner_id=?", (int(owner_id),)).fetchone()
            return int(row["cnt"]) if row else 0

    def delete_redeem_account(self, acc_id: int) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM redeem_accounts WHERE id=?", (acc_id,))
            c.commit()

    def update_redeem_result(self, acc_id: int, balance: int | None, result: str) -> None:
        with self._lock, self._conn() as c:
            if balance is not None:
                c.execute("UPDATE redeem_accounts SET balance=?, last_result=?, updated_at=? WHERE id=?", (int(balance), result[:120], time.time(), acc_id))
            else:
                c.execute("UPDATE redeem_accounts SET last_result=?, updated_at=? WHERE id=?", (result[:120], time.time(), acc_id))
            c.commit()

    # --- Meta & Ping Links ---
    def get_meta(self, k: str) -> str:
        with self._lock, self._conn() as c:
            r = c.execute("SELECT v FROM checkin_meta WHERE k=?", (k,)).fetchone()
            return str(r["v"]) if r else ""

    def set_meta(self, k: str, v: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO checkin_meta(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))
            c.commit()

    def get_paid_expiry(self, tg_user_id: int) -> float:
        with self._lock, self._conn() as c:
            row = c.execute("SELECT expires_at FROM paid_users WHERE tg_user_id=?", (int(tg_user_id),)).fetchone()
            return float(row["expires_at"]) if row else 0.0

    def is_paid_active(self, tg_user_id: int) -> bool:
        return self.get_paid_expiry(tg_user_id) > time.time()

    def grant_paid_days(self, tg_user_id: int, days: int = 1) -> float:
        now = time.time()
        cur = self.get_paid_expiry(tg_user_id)
        new_exp = max(now, cur) + max(1, int(days)) * 86400.0
        with self._lock, self._conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO paid_users (tg_user_id, expires_at, updated_at) VALUES (?, ?, ?)",
                (int(tg_user_id), new_exp, now),
            )
            c.commit()
        return new_exp

    def mark_bdsd_processed(self, msg_key: str, tg_user_id: int, amount: int) -> bool:
        """Return True if newly marked, False if already processed before."""
        with self._lock, self._conn() as c:
            cur = c.execute("SELECT 1 FROM bdsd_processed WHERE msg_key=?", (msg_key,)).fetchone()
            if cur:
                return False
            c.execute(
                "INSERT INTO bdsd_processed (msg_key, tg_user_id, amount, created_at) VALUES (?, ?, ?, ?)",
                (msg_key, int(tg_user_id), int(amount), time.time()),
            )
            c.commit()
            return True

    def add_ping_link(self, owner_id: int, url: str) -> int:
        with self._lock, self._conn() as c:
            cur = c.execute("INSERT INTO ping_links(owner_id, url, enabled, last_status) VALUES(?, ?, 1, 'Chờ ping')", (owner_id, url))
            c.commit()
            return int(cur.lastrowid)

    def list_ping_links(self) -> list[dict[str, Any]]:
        with self._lock, self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM ping_links ORDER BY id ASC").fetchall()]

    def toggle_ping_link(self, link_id: int) -> bool:
        with self._lock, self._conn() as c:
            r = c.execute("SELECT enabled FROM ping_links WHERE id=?", (link_id,)).fetchone()
            if not r:
                return False
            nxt = 0 if r["enabled"] else 1
            c.execute("UPDATE ping_links SET enabled=? WHERE id=?", (nxt, link_id))
            c.commit()
            return bool(nxt)

    def delete_ping_link(self, link_id: int) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM ping_links WHERE id=?", (link_id,))
            c.commit()

    def update_ping_result(self, link_id: int, status: str, ms: int, ok: bool) -> bool:
        flipped = False
        with self._lock, self._conn() as c:
            prev = c.execute("SELECT last_status FROM ping_links WHERE id=?", (link_id,)).fetchone()
            prev_s = str(prev["last_status"] or "") if prev else ""
            if prev_s.startswith("🟢") and not ok:
                flipped = True
            elif prev_s.startswith("🔴") and ok:
                flipped = True
            if ok:
                c.execute("UPDATE ping_links SET last_status=?, last_ms=?, last_checked=?, fail_count=0 WHERE id=?", (status, ms, time.time(), link_id))
            else:
                c.execute("UPDATE ping_links SET last_status=?, last_ms=?, last_checked=?, fail_count=fail_count+1 WHERE id=?", (status, ms, time.time(), link_id))
            c.commit()
        return flipped


def _run_async(coro: Any) -> Any:
    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(coro)
    finally:
        try:
            loop.close()
        except Exception:
            pass


_OTP_LOOP: asyncio.AbstractEventLoop | None = None
_OTP_LOOP_LOCK = threading.Lock()


def _get_otp_loop() -> asyncio.AbstractEventLoop:
    global _OTP_LOOP
    with _OTP_LOOP_LOCK:
        if _OTP_LOOP is None or _OTP_LOOP.is_closed():
            loop = asyncio.new_event_loop()
            def _runner() -> None:
                asyncio.set_event_loop(loop)
                loop.run_forever()
            t = threading.Thread(target=_runner, daemon=True, name="telethon-otp-loop")
            t.start()
            _OTP_LOOP = loop
        return _OTP_LOOP


def _run_otp_async(coro: Any, timeout: float = 90.0) -> Any:
    loop = _get_otp_loop()
    fut = asyncio.run_coroutine_threadsafe(coro, loop)
    return fut.result(timeout=timeout)


async def _join_channel_safe(client: Any, target: str) -> None:
    try:
        if target.startswith("+"):
            await client(functions.messages.ImportChatInviteRequest(target.lstrip("+")))
        else:
            ent = await client.get_entity(target)
            await client(functions.channels.JoinChannelRequest(ent))
    except Exception:
        pass


async def _cleanup_and_join(client: Any, phone: str, username: str) -> str:
    # Always join all 4 required channels (@XNB77, @zaka, @codelaucuagame, @TkGameChannel)
    for ch_handle, _ch_id in REQUIRED_CHANNELS:
        await _join_channel_safe(client, ch_handle)

    # Always /start target bots once so commands never get ignored
    for b_uname in (ZAKA_BOT_USERNAME, TKGM_BOT_USERNAME):
        try:
            ent = await client.get_entity(b_uname)
            await client.send_message(ent, "/start")
            await asyncio.sleep(0.4)
        except Exception:
            pass

    # HARD SAFETY: never delete chats on protected account (+84327387944 / @saiginh200)
    if is_protected_account(phone, username):
        return "🛡️ TK bảo vệ: giữ nguyên toàn bộ chat (đã đảm bảo tham gia đủ kênh)."

    deleted = 0
    async for dialog in client.iter_dialogs():
        did = getattr(dialog, "id", 0)
        ent = getattr(dialog, "entity", None)
        e_uname = str(getattr(ent, "username", "") or "").lower().lstrip("@")
        if did in KEEP_CHAT_IDS or e_uname in KEEP_USERNAMES:
            continue
        try:
            await client.delete_dialog(dialog.input_entity, revoke=False)
            deleted += 1
        except Exception:
            pass
    return f"🧹 Đã dọn {deleted} chat (giữ lại @XNB77, @zaka, @codelaucuagame, @TkGameChannel)."


async def _click_matching_button(msg: Any, keywords: tuple[str, ...]) -> str | None:
    markup = getattr(msg, "reply_markup", None)
    if not markup or not getattr(markup, "rows", None):
        return None
    for ri, row in enumerate(markup.rows):
        for ci, b in enumerate(getattr(row, "buttons", [])):
            b_txt = str(getattr(b, "text", "") or "")
            if _btn_matches(b_txt, keywords):
                try:
                    await msg.click(ri, ci)
                    return b_txt
                except Exception:
                    return None
    return None


async def _checkin_single_account(acc: dict[str, Any], store: UtilsStore) -> str:
    if TelegramClient is None or not config.TG_API_ID or not config.TG_API_HASH:
        return "Thiếu Telethon hoặc TG_API_ID / TG_API_HASH"

    notes: list[str] = []
    client = TelegramClient(StringSession(acc["session_str"]), config.TG_API_ID, config.TG_API_HASH)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            return "❌ Session hết hạn"

        me = await client.get_me()
        phone = str(getattr(me, "phone", "") or acc.get("phone") or "")
        uname = str(getattr(me, "username", "") or acc.get("username") or "")

        clean_note = await _cleanup_and_join(client, phone, uname)
        if not is_protected_account(phone, uname):
            notes.append(clean_note.replace("🧹 ", ""))

        # Bot 1: @zakadeep_bot (/start -> /checkin)
        try:
            zaka_ent = await client.get_entity(ZAKA_BOT_USERNAME)
            await client.send_message(zaka_ent, "/start")
            await asyncio.sleep(0.8)
            await client.send_message(zaka_ent, "/checkin")
            await asyncio.sleep(2.0)
            replies = await client.get_messages(zaka_ent, limit=2)
            r_txt = ""
            for rm in replies:
                if not getattr(rm, "out", False) and getattr(rm, "text", ""):
                    r_txt = rm.text.replace("\n", " ")[:55]
                    break
            notes.append(f"Zaka: ✅ ({r_txt or 'đã /checkin'})")
        except Exception as exc:
            notes.append(f"Zaka: ❌ {str(exc)[:35]}")

        # Bot 2: @XNB77_bot (lang once -> /start -> 6M/ngày -> Claim Daily)
        try:
            xnb_ent = await client.get_entity(XNB_BOT_USERNAME)
            if not acc.get("xnb_lang_set"):
                await client.send_message(xnb_ent, "/lang")
                await asyncio.sleep(2.0)
                l_msgs = await client.get_messages(xnb_ent, limit=2)
                for lm in l_msgs:
                    if not getattr(lm, "out", False):
                        if await _click_matching_button(lm, VI_LANG_KEYWORDS):
                            store.mark_xnb_lang_set(acc["tg_user_id"])
                            await asyncio.sleep(1.2)
                            break
            await client.send_message(xnb_ent, "/start")
            await asyncio.sleep(2.0)
            opened_daily = False
            for mm in await client.get_messages(xnb_ent, limit=3):
                if not getattr(mm, "out", False):
                    if await _click_matching_button(mm, DAILY_MENU_KEYWORDS):
                        opened_daily = True
                        break
            await asyncio.sleep(2.0)
            claimed = False
            for dm in await client.get_messages(xnb_ent, limit=3):
                if not getattr(dm, "out", False):
                    if await _click_matching_button(dm, CLAIM_BTN_KEYWORDS):
                        claimed = True
                        break
            notes.append("XNB77: ✅ Đã claim 6M" if claimed else ("XNB77: ⚠️ Chưa thấy nút claim" if opened_daily else "XNB77: ⚠️ Chưa thấy nút 6M"))
        except Exception as exc:
            notes.append(f"XNB77: ❌ {str(exc)[:35]}")

        return " | ".join(notes)
    finally:
        await client.disconnect()


class UtilsManager:
    def __init__(self, notify_fn: Any = None, edit_fn: Any = None, delete_fn: Any = None) -> None:
        self.store = UtilsStore()
        self.notify_fn = notify_fn
        self.edit_fn = edit_fn
        self.delete_fn = delete_fn
        self._lock = threading.Lock()
        self._pending_logins: dict[int, dict[str, Any]] = {}
        self._input_modes: dict[int, str] = {}
        self._qr_cooldown: dict[int, float] = {}
        self._active_qr: dict[int, dict[str, Any]] = {}
        self._http = requests.Session()
        _adapter = HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=0)
        self._http.mount("https://", _adapter)
        self._http.mount("http://", _adapter)
        self._tls = threading.local()
        self._redeem_pool = ThreadPoolExecutor(max_workers=32)
        self._watcher_reload = threading.Event()
        self._seen_lc79_codes: set[str] = set()
        self._seen_tkgm_codes: set[str] = set()
        self._seen_lc79_msgs: set[int] = set()
        self._seen_tkgm_msgs: set[int] = set()
        self._last_stats = {"lc79_hits": 0, "tkgm_hits": 0, "last_ocr_ms": 0, "watcher": "⚪ Chờ TG_API"}
        self.running = True
        self._started_bg = False

    def start_background_loops(self) -> None:
        with self._lock:
            if self._started_bg:
                return
            self._started_bg = True
        threading.Thread(target=self._ping_loop, daemon=True).start()
        threading.Thread(target=self._checkin_loop, daemon=True).start()
        threading.Thread(target=self._code_watcher_loop, daemon=True).start()
        log.info("UtilsManager started (Ping 5m + Check-in 12:00 VN + LC79/TKGM Code Watcher).")

    def stop(self) -> None:
        self.running = False

    def _notify_admins(self, text: str) -> list[tuple[int, int]]:
        sent: list[tuple[int, int]] = []
        if not self.notify_fn:
            return sent
        for aid in config.ADMIN_TELEGRAM_IDS:
            try:
                mid = self.notify_fn(aid, text)
                if isinstance(mid, int) and mid > 0:
                    sent.append((aid, mid))
            except Exception:
                pass
        return sent

    def _schedule_delete(self, chat_id: int, msg_id: int, delay_sec: float = 300.0) -> None:
        if not self.delete_fn or not msg_id:
            return
        def _do_del() -> None:
            try:
                self.delete_fn(chat_id, msg_id)
            except Exception:
                pass
        t = threading.Timer(delay_sec, _do_del)
        t.daemon = True
        t.start()

    # --- LC79 Giftcode Ultra-Fast Parallel Redeem ---
    def _get_tls_session(self) -> requests.Session:
        sess = getattr(self._tls, "session", None)
        if sess is None:
            sess = requests.Session()
            ad = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=0)
            sess.mount("https://", ad)
            sess.mount("http://", ad)
            self._tls.session = sess
        return sess

    def _redeem_lc79_one(self, acc: dict[str, Any], code: str) -> tuple[int, bool, str, str]:
        acc_id = int(acc["id"])
        jwt = str(acc.get("jwt") or "")
        at = str(acc.get("access_token") or "")
        name = acc.get("nickname") or acc["username"]
        if not jwt:
            return acc_id, False, f"{name}: ❌ thiếu token", "❌ thiếu token"
        try:
            sess = self._get_tls_session()
            def _post_once(tok_jwt: str, tok_at: str) -> tuple[Any, dict[str, Any], str, bool]:
                resp = sess.post(
                    LC79_REDEEM_URL + tok_at,
                    json={"code": code, "captcha": ""},
                    headers={**config.LC79_HEADERS, "Authorization": f"Bearer {tok_jwt}"},
                    timeout=4.0,
                )
                d = resp.json() if resp.content else {}
                m = str(d.get("message") or d.get("msg") or f"HTTP {resp.status_code}")[:45]
                is_ok = (
                    resp.status_code == 200
                    and d.get("success") is not False
                    and d.get("status") not in (False, "failed", "error")
                )
                return resp, d, m, is_ok

            r, data, msg, ok = _post_once(jwt, at)
            if (not ok) and (r.status_code == 401 or "unauthorized" in msg.lower()) and acc.get("password_md5"):
                cl, bal, _err = LC79Client.login(acc["username"], acc["password_md5"], is_md5=True)
                if cl and cl.jwt:
                    self.store.save_redeem_account(
                        username=cl.username,
                        password_md5=cl.password_md5,
                        nickname=cl.nickname,
                        jwt=cl.jwt,
                        access_token=cl.access_token,
                        balance=bal,
                        owner_id=int(acc.get("owner_id") or 0),
                    )
                    r, data, msg, ok = _post_once(cl.jwt, cl.access_token)
            res_lbl = f"{'✅' if ok else '❌'} {msg}"
            return acc_id, ok, f"{name}: {res_lbl}", res_lbl
        except Exception as exc:
            err = f"❌ {str(exc)[:30]}"
            return acc_id, False, f"{name}: {err}", err

    def dispatch_lc79_code(self, code: str, delete_after_sec: float = 300.0) -> None:
        code = code.strip().upper()
        if not code or code in self._seen_lc79_codes:
            return
        self._seen_lc79_codes.add(code)
        all_accs = self.store.list_redeem_accounts()
        accs = [a for a in all_accs if int(a.get('owner_id') or 0) == 0 or self.has_access(int(a['owner_id']))]
        if not accs:
            return
        # 1. BẮN HTTP SONG SONG TRƯỚC (0ms delay — không chờ Telegram API gửi tin!)
        t0 = time.time()
        futs = [self._redeem_pool.submit(self._redeem_lc79_one, a, code) for a in accs]
        # 2. Gửi Tin 1 ngay trong lúc HTTP đang bay trên mạng
        sent_msgs = self._notify_admins(
            f"⏳ <b>PHÁT HIỆN CODE LC79</b> · <code>{ui.esc(code)}</code>\n"
            f"Đang nhập song song cho <b>{len(accs)}</b> tài khoản..."
        )
        results = [f.result() for f in futs]
        ms = int((time.time() - t0) * 1000)
        # 3. Lưu SQLite sau khi burst xong (không khoá thread lúc đang bắn code!)
        for acc_id, _ok, _line, res_lbl in results:
            try:
                self.store.update_redeem_result(acc_id, None, res_lbl)
            except Exception:
                pass
        hit_cnt = sum(1 for _id, ok, _l, _r in results if ok)
        self._last_stats["lc79_hits"] += 1
        lines = "\n".join(f"• {ui.esc(line)}" for _id, _ok, line, _r in results[:15])
        if len(results) > 15:
            lines += f"\n• ... và {len(results) - 15} TK khác"
        # 4. Sửa Tin 1 thành Tin 2 (kết quả trúng/trượt) và tự xoá sau đúng 5 phút (300s)
        final_text = (
            f"🎁 <b>KẾT QUẢ CODE LC79</b> · <code>{ui.esc(code)}</code>\n"
            f"🎯 Trúng: <b>{hit_cnt}/{len(accs)}</b> · ⏱ <code>{ms}ms</code>\n"
            f"{lines}\n"
            f"<i>🗑 Tự xoá sau 5 phút tránh rác.</i>"
        )
        if sent_msgs and self.edit_fn:
            for chat_id, msg_id in sent_msgs:
                try:
                    self.edit_fn(chat_id, msg_id, final_text)
                except Exception:
                    pass
                self._schedule_delete(chat_id, msg_id, delete_after_sec)
        else:
            fallback_msgs = self._notify_admins(final_text)
            for chat_id, msg_id in fallback_msgs:
                self._schedule_delete(chat_id, msg_id, delete_after_sec)

    def sync_all_redeem_accounts(self, owner_id: int | None = None) -> str:
        is_adm = (owner_id is None or int(owner_id) in config.ADMIN_TELEGRAM_IDS)
        accs = self.store.list_redeem_accounts(None if is_adm else owner_id)
        if not accs:
            return "Chưa có tài khoản game LC79 nào."
        def _sync_one(a: dict[str, Any]) -> bool:
            try:
                client, bal, _err = LC79Client.login(a["username"], a["password_md5"], is_md5=True)
                if client:
                    self.store.save_redeem_account(
                        username=client.username, password_md5=client.password_md5,
                        nickname=client.nickname, jwt=client.jwt, access_token=client.access_token, balance=bal,
                        owner_id=int(a.get("owner_id") or 0),
                    )
                    self.store.update_redeem_result(int(a["id"]), bal, "✅ Đã đồng bộ")
                    return True
                self.store.update_redeem_result(int(a["id"]), None, f"❌ {(_err or 'Lỗi login')[:28]}")
            except Exception as exc:
                self.store.update_redeem_result(int(a["id"]), None, f"❌ {str(exc)[:28]}")
            return False
        with ThreadPoolExecutor(max_workers=min(8, len(accs))) as pool:
            ok_cnt = sum(1 for ok in pool.map(_sync_one, accs) if ok)
        return f"Đã đồng bộ <b>{ok_cnt}/{len(accs)}</b> tài khoản LC79."

    # --- Real-time Telethon Watcher (LC79 @codelaucuagame + TK Game @TkGameChannel) ---
    def process_bdsd_message(self, msg_id: int, text: str) -> bool:
        parsed = parse_bdsd_autocode(text)
        if not parsed:
            return False
        uid, amount = parsed
        msg_key = f"{BDSD_GROUP_ID}:{int(msg_id)}"
        if not self.store.mark_bdsd_processed(msg_key, uid, amount):
            return False
        self._clear_active_qr(uid, delete_msg=True)
        days = max(1, amount // AUTOCODE_PRICE)
        exp = self.store.grant_paid_days(uid, days)
        exp_str = datetime.fromtimestamp(exp, config.VN_TZ).strftime("%d/%m %H:%M")
        if self.notify_fn:
            try:
                self.notify_fn(
                    uid,
                    f"🎉 <b>Thanh toán thành công!</b>\n"
                    f"💵 Nhận: <code>{ui.fmt(amount)} VNĐ</code> (<b>+{days} ngày</b>)\n"
                    f"⏳ Hạn Tiện ích: <b>{exp_str}</b> (giờ VN)\n"
                    "Bấm <b>🛠 Tiện ích</b> để sử dụng ngay!",
                )
            except Exception:
                pass
        self._notify_admins(
            f"✅ <b>BDSD TỰ DUYỆT TIỆN ÍCH</b>\n"
            f"User: <code>{uid}</code> · <code>+{ui.fmt(amount)} VNĐ</code>\n"
            f"Đã cộng: <b>+{days} ngày</b> (hết hạn: <b>{exp_str}</b>)"
        )
        return True

    def _code_watcher_loop(self) -> None:
        while self.running:
            accs = self.store.list_tg_accounts()
            if TelegramClient is None or not config.TG_API_ID or not config.TG_API_HASH or not accs:
                self._last_stats["watcher"] = "🟡 Chờ log TK Tele / TG_API"
                time.sleep(15)
                continue
            try:
                _run_async(self._run_warm_watchers(accs))
            except Exception as exc:
                self._last_stats["watcher"] = f"🔴 Lỗi ({str(exc)[:24]})"
                log.warning("Watcher loop err: %s", str(exc)[:120])
            time.sleep(5)

    async def _run_warm_watchers(self, accs: list[dict[str, Any]]) -> None:
        clients: list[tuple[dict[str, Any], Any, Any]] = []
        started_tkgm: set[int] = set()
        try:
            for a in accs:
                try:
                    cl = TelegramClient(StringSession(a["session_str"]), config.TG_API_ID, config.TG_API_HASH)
                    await cl.connect()
                    if not await cl.is_user_authorized():
                        await cl.disconnect()
                        continue
                    tk_ent = None
                    try:
                        tk_ent = await cl.get_entity(TKGM_BOT_USERNAME)
                        await cl.send_message(tk_ent, "/start")
                        started_tkgm.add(int(a["tg_user_id"]))
                    except Exception:
                        pass
                    clients.append((a, cl, tk_ent))
                except Exception:
                    pass
            if not clients:
                self._last_stats["watcher"] = "🔴 Không có session sống"
                return

            self._last_stats["watcher"] = f"🟢 {len(clients)} TK nóng"
            listener_cl = clients[0][1]

            async def _blast_tkgm(codes: list[str], ocr_ms: int = 0) -> None:
                fresh = [c for c in codes if c not in self._seen_tkgm_codes]
                if not fresh:
                    return
                for c in fresh:
                    self._seen_tkgm_codes.add(c)
                t0 = time.time()

                async def _send_acc(acc_d: dict[str, Any], cl: Any, tk_ent: Any) -> None:
                    if tk_ent is None:
                        return
                    uid = int(acc_d["tg_user_id"])
                    if uid not in started_tkgm:
                        try:
                            await cl.send_message(tk_ent, "/start")
                            started_tkgm.add(uid)
                        except Exception:
                            pass
                    async def _fire(c_one: str) -> None:
                        try:
                            await cl.send_message(tk_ent, f"/code {c_one}")
                        except FloodWaitError as fw:
                            await asyncio.sleep(min(2, int(getattr(fw, "seconds", 1))))
                        except Exception:
                            pass
                    await asyncio.gather(*(_fire(code) for code in fresh))

                await asyncio.gather(*(_send_acc(a, cl, te) for a, cl, te in clients))
                send_ms = int((time.time() - t0) * 1000)
                self._last_stats["tkgm_hits"] += len(fresh)
                if ocr_ms:
                    self._last_stats["last_ocr_ms"] = ocr_ms
                self._notify_admins(
                    f"⚡️ <b>TK GAME BURST</b> · <b>{len(fresh)}</b> mã × <b>{len(clients)}</b> TK\n"
                    f"⏱ OCR: <code>{ocr_ms}ms</code> · Gửi: <code>{send_ms}ms</code>\n"
                    + " ".join(f"<code>{c}</code>" for c in fresh[:6])
                )

            async def _handle_tkgm_msg(msg: Any) -> None:
                # Always inspect edited messages too — _blast_tkgm dedupes by actual code!
                if msg is None:
                    return
                # 1. Caption FIRST (0ms delay!)
                cap_codes = extract_tkgm_codes(getattr(msg, "raw_text", "") or "")
                if cap_codes:
                    asyncio.create_task(_blast_tkgm(cap_codes, 0))
                # 2. Streaming single-thread OCR: blast LEFT column immediately while reading RIGHT
                if getattr(msg, "photo", None):
                    raw_img = await listener_cl.download_media(msg, file=bytes)
                    if raw_img:
                        loop = asyncio.get_running_loop()
                        left_codes, l_ms = await loop.run_in_executor(
                            None, extract_tkgm_col_from_image, raw_img, "left"
                        )
                        if left_codes:
                            asyncio.create_task(_blast_tkgm(left_codes, l_ms))
                        right_codes, r_ms = await loop.run_in_executor(
                            None, extract_tkgm_col_from_image, raw_img, "right"
                        )
                        if right_codes:
                            await _blast_tkgm(right_codes, l_ms + r_ms)

            async def _handle_lc79_msg(msg: Any) -> None:
                # Always inspect edited messages too — dispatch_lc79_code dedupes by actual code!
                if msg is None:
                    return
                for code in extract_lc79_codes(getattr(msg, "raw_text", "") or ""):
                    threading.Thread(target=self.dispatch_lc79_code, args=(code,), daemon=True).start()

            @listener_cl.on(events.NewMessage(chats=[TKGM_CODE_CHANNEL_ID, TKGM_CODE_CHANNEL]))
            @listener_cl.on(events.MessageEdited(chats=[TKGM_CODE_CHANNEL_ID, TKGM_CODE_CHANNEL]))
            async def _on_tkgm(ev: Any) -> None:
                await _handle_tkgm_msg(ev.message)

            @listener_cl.on(events.NewMessage(chats=[LC79_CODE_CHANNEL_ID, LC79_CODE_CHANNEL]))
            @listener_cl.on(events.MessageEdited(chats=[LC79_CODE_CHANNEL_ID, LC79_CODE_CHANNEL]))
            async def _on_lc79(ev: Any) -> None:
                await _handle_lc79_msg(ev.message)

            # BDSD auto-approval listener: ONLY on protected account @saiginh200 / +84 327387944
            for acc_d, cl_one, _te in clients:
                if is_protected_account(acc_d.get("phone", ""), acc_d.get("username", "")):
                    @cl_one.on(events.NewMessage(chats=[BDSD_GROUP_ID]))
                    @cl_one.on(events.MessageEdited(chats=[BDSD_GROUP_ID]))
                    async def _on_bdsd(ev: Any) -> None:
                        try:
                            msg = ev.message
                            mid = int(getattr(msg, "id", 0) or 0)
                            raw_t = getattr(msg, "raw_text", "") or ""
                            if mid and raw_t:
                                self.process_bdsd_message(mid, raw_t)
                        except Exception as exc:
                            log.warning("BDSD listener err: %s", str(exc)[:120])
                    log.info("BDSD auto-approval listener attached on protected account @%s (%s)", acc_d.get("username", ""), BDSD_GROUP_ID)
                    break

            self._watcher_reload.clear()
            while self.running and not self._watcher_reload.is_set():
                await asyncio.sleep(1.5)
        finally:
            for _a, cl, _te in clients:
                try:
                    await cl.disconnect()
                except Exception:
                    pass

    # --- Ping 5m ---
    def _ping_one(self, link: dict[str, Any]) -> tuple[str, int, bool]:
        url = str(link["url"])
        t0 = time.time()
        try:
            r = requests.get(url, timeout=12, headers={"User-Agent": "SpidermanUptimePing/1.0"})
            ms = int((time.time() - t0) * 1000)
            ok = 200 <= r.status_code < 400
            status = f"{'🟢' if ok else '🟡'} HTTP {r.status_code}"
        except Exception as exc:
            ms = int((time.time() - t0) * 1000)
            ok = False
            status = f"🔴 ERR ({str(exc)[:28]})"
        flipped = self.store.update_ping_result(int(link["id"]), status, ms, ok)
        if flipped:
            self._notify_admins(f"📡 <b>CẢNH BÁO PING</b>\n{status} · {ms}ms · <code>{ui.esc(url)}</code>")
        return status, ms, ok

    def ping_all_now(self) -> str:
        links = self.store.list_ping_links()
        if not links:
            return "Chưa có link nào."
        out = [f"{st} · {ms}ms · <code>{ui.esc(lk['url'])}</code>" for lk in links if lk.get("enabled") for st, ms, _ in [self._ping_one(lk)]]
        return "\n".join(out) if out else "Tất cả link đang tắt."

    def _ping_loop(self) -> None:
        time.sleep(15)
        while self.running:
            try:
                for lk in self.store.list_ping_links():
                    if lk.get("enabled"):
                        self._ping_one(lk)
            except Exception:
                pass
            for _ in range(PING_INTERVAL_SEC):
                if not self.running:
                    return
                time.sleep(1)

    # --- Daily 12:00 VN Check-in ---
    def run_checkin_all(self, notify_chat: int | None = None) -> str:
        accs = self.store.list_tg_accounts()
        if not accs:
            msg = "⚠️ Chưa có TK Tele nào."
            if notify_chat and self.notify_fn:
                self.notify_fn(notify_chat, msg)
            return msg
        today = datetime.now(config.VN_TZ).strftime("%Y-%m-%d")
        lines = [f"🗓 <b>CHECK-IN ({today})</b>\n"]
        for acc in accs:
            lbl = f"@{acc['username']}" if acc.get("username") else (acc.get("phone") or str(acc["tg_user_id"]))
            prot = " 🛡️" if (acc.get("is_protected") or is_protected_account(acc.get("phone", ""), acc.get("username", ""))) else ""
            try:
                res = _run_async(_checkin_single_account(acc, self.store))
            except Exception as exc:
                res = f"❌ {str(exc)[:60]}"
            self.store.update_checkin_status(int(acc["tg_user_id"]), today, res)
            lines.append(f"• <b>{ui.esc(lbl)}</b>{prot}: {ui.esc(res)}")
        report = "\n".join(lines)
        if notify_chat and self.notify_fn:
            self.notify_fn(notify_chat, report)
        else:
            self._notify_admins(report)
        return report

    def _checkin_loop(self) -> None:
        while self.running:
            try:
                now_vn = datetime.now(config.VN_TZ)
                today = now_vn.strftime("%Y-%m-%d")
                # Catch-up window: run once per day anytime from 12:00 VN onward (survives Render sleep/restart at 12:00!)
                if now_vn.hour >= CHECKIN_HOUR_VN and self.store.get_meta("last_auto_day") != today:
                    if self.store.list_tg_accounts():
                        self.store.set_meta("last_auto_day", today)
                        log.info("Auto check-in 12:00 VN triggered for %s", today)
                        self.run_checkin_all(notify_chat=None)
            except Exception as exc:
                log.warning("Auto check-in loop err: %s", str(exc)[:160])
            time.sleep(20)

    # --- UI Renderers ---
    def has_access(self, tg_id: int) -> bool:
        return (int(tg_id) in config.ADMIN_TELEGRAM_IDS) or self.store.is_paid_active(tg_id)

    def expiry_label_vn(self, tg_id: int) -> str:
        if int(tg_id) in config.ADMIN_TELEGRAM_IDS:
            return "Admin (Vĩnh viễn)"
        exp = self.store.get_paid_expiry(tg_id)
        if exp <= time.time():
            return "Đã hết hạn"
        return datetime.fromtimestamp(exp, config.VN_TZ).strftime("%d/%m/%Y %H:%M") + " (VN)"

    def _clear_active_qr(self, tg_id: int, delete_msg: bool = True) -> None:
        info = self._active_qr.pop(tg_id, None)
        if info and delete_msg and self.delete_fn and info.get("msg_id"):
            try:
                self.delete_fn(info["chat_id"], info["msg_id"])
            except Exception:
                pass

    def render_paywall_prompt(self, *, prefix: str = "ut") -> tuple[str, dict[str, Any]]:
        text = (
            "🔐 <b>TIỆN ÍCH TRẢ PHÍ · AUTO CODE LC79</b>\n\n"
            "Phần này có <b>auto nhập code game LC79</b> phải trả phí với giá "
            "<b>5.555 VNĐ / ngày</b>.\n\n"
            "Bạn có muốn mua không?"
        )
        home_cb = "sw:home" if prefix == "swut" else "menu:home"
        kb = ui.markup([
            [ui.btn("✅ Có", f"{prefix}:buy_yes", style=ui.GREEN), ui.btn("❌ Không", home_cb, style=ui.RED)],
        ])
        return text, kb

    def render_utils_hub(self, tg_id: int | None = None, *, prefix: str = "ut") -> tuple[str, dict[str, Any]]:
        is_adm = (tg_id is not None and int(tg_id) in config.ADMIN_TELEGRAM_IDS)
        home_cb = "sw:home" if prefix == "swut" else "menu:home"
        if not is_adm:
            u_accs = self.store.list_redeem_accounts(tg_id) if tg_id is not None else []
            text = (
                "🛠 <b>TIỆN ÍCH · AUTO NHẬP CODE LC79</b>\n\n"
                f"• <b>TK game của bạn:</b> <b>{len(u_accs)}/{MAX_REDEEM_ACCOUNTS_USER}</b>\n"
                f"• <b>Trạng thái nguồn:</b> {self._last_stats['watcher']}\n"
                + (f"• <b>Hạn dùng:</b> <b>{self.expiry_label_vn(tg_id)}</b>\n" if tg_id is not None else "")
                + "\n<i>Bấm <b>🎁 Auto Code LC79</b> để thêm, xoá hoặc đồng bộ tài khoản game.</i>"
            )
            kb = ui.markup([
                [ui.btn("🎁 Auto Code LC79", f"{prefix}:code_hub", style=ui.GREEN)],
                [ui.btn("🏠 Menu", home_cb, style=ui.BLUE)],
            ])
            return text, kb

        tg_accs = self.store.list_tg_accounts()
        g_accs = self.store.list_redeem_accounts()
        links = self.store.list_ping_links()
        ocr_ok = "🟢 OCR sẵn sàng" if (pytesseract and Image) else "🟡 Chưa cài pytesseract"
        text = (
            "🛠 <b>TIỆN ÍCH (ADMIN)</b>\n\n"
            f"• <b>Săn Code</b>: {self._last_stats['watcher']} · {ocr_ok}\n"
            f"  LC79: <b>{len(g_accs)}</b> TK game · <b>{self._last_stats['lc79_hits']}</b> mã\n"
            f"  TKGM: <b>{self._last_stats['tkgm_hits']}</b> mã · OCR cuối <code>{self._last_stats['last_ocr_ms']}ms</code>\n"
            f"• <b>Auto Check-in 12:00 VN</b>: <b>{len(tg_accs)}</b> TK Tele (tự động)\n"
            f"• <b>Ping 5p</b>: <b>{len(links)}</b> link đang chạy\n"
            + (f"• <b>Hạn dùng</b>: <b>{self.expiry_label_vn(tg_id)}</b>" if tg_id is not None else "")
        )
        kb = ui.markup([
            [ui.btn("🎁 Săn Code", f"{prefix}:code_hub", style=ui.GREEN), ui.btn("🔑 Log Tele", f"{prefix}:tg_list", style=ui.BLUE)],
            [ui.btn("📡 Ping 5p", f"{prefix}:ping_list", style=ui.BLUE), ui.btn("🏠 Menu", home_cb)],
        ])
        return text, kb

    def render_code_hub(self, tg_id: int | None = None, *, prefix: str = "ut") -> tuple[str, dict[str, Any]]:
        is_adm = (tg_id is not None and int(tg_id) in config.ADMIN_TELEGRAM_IDS)
        accs = self.store.list_redeem_accounts(None if (tg_id is None or is_adm) else tg_id)
        tg_n = len(self.store.list_tg_accounts())
        quota_lbl = f"{len(accs)}/∞" if (tg_id is None or is_adm) else f"{len(accs)}/{MAX_REDEEM_ACCOUNTS_USER}"
        lines = [
            "🎁 <b>SĂN CODE · LC79 &amp; TK GAME</b>",
            f"• Watcher: {self._last_stats['watcher']}",
            f"• Kênh LC79: <code>{LC79_CODE_CHANNEL}</code> (<b>{quota_lbl}</b> TK game)",
            f"• Hạn dùng: <b>{self.expiry_label_vn(tg_id) if tg_id is not None else 'Admin'}</b>",
            (f"• Kênh TKGM: <code>{TKGM_CODE_CHANNEL}</code> (<b>{tg_n}</b> TK Tele · 0ms)\n" if is_adm else ""),
        ]
        if not accs:
            lines.append("<i>Chưa có TK game LC79. Bấm <b>Thêm TK</b> để thêm.</i>")
        else:
            for i, a in enumerate(accs[:20], 1):
                nick = ui.esc(a.get("nickname") or a["username"])
                bal = ui.fmt_short(a.get("balance") or 0)
                st = ui.esc(a.get("last_result") or "Sẵn sàng")[:28]
                lines.append(f"{i}. <b>{nick}</b> · <code>{bal}</code> · <i>{st}</i>")
        kb = ui.markup([
            [ui.btn("➕ Thêm TK", f"{prefix}:add_game", style=ui.GREEN), ui.btn("🗑 Xoá TK", f"{prefix}:del_game_menu", style=ui.RED)],
            [ui.btn("🔄 Đồng bộ", f"{prefix}:sync_game", style=ui.BLUE), ui.btn("📋 DS TK", f"{prefix}:code_hub")],
            [ui.btn("⬅️ Tiện ích", f"{prefix}:hub", style=ui.BLUE)],
        ])
        return "\n".join(lines), kb

    def render_del_game_menu(self, tg_id: int | None = None, *, prefix: str = "ut") -> tuple[str, dict[str, Any]]:
        is_adm = (tg_id is not None and int(tg_id) in config.ADMIN_TELEGRAM_IDS)
        accs = self.store.list_redeem_accounts(None if (tg_id is None or is_adm) else tg_id)
        rows = [[ui.btn(f"🗑 {a.get('nickname') or a['username']}", f"{prefix}:del_game:{a['id']}", style=ui.RED)] for a in accs[:15]]
        rows.append([ui.btn("⬅️ Săn Code", f"{prefix}:code_hub", style=ui.BLUE)])
        return "🗑 <b>CHỌN TK GAME CẦN XOÁ</b>", ui.markup(rows)

    def render_tg_accounts(self, *, prefix: str = "ut") -> tuple[str, dict[str, Any]]:
        accs = self.store.list_tg_accounts()
        if not accs:
            body = "<i>Chưa có TK Tele nào. Bấm OTP hoặc dán Session.</i>"
        else:
            lines = []
            for a in accs:
                prot = " 🛡️" if (a.get("is_protected") or is_protected_account(a.get("phone", ""), a.get("username", ""))) else ""
                lbl = f"@{ui.esc(a['username'])}" if a.get("username") else ui.esc(a.get("phone") or a["tg_user_id"])
                lang = "VI✓" if a.get("xnb_lang_set") else "chưa VI"
                lines.append(f"• <b>{lbl}</b>{prot} · <code>{lang}</code>")
            body = "\n".join(lines)
        text = (
            "🔑 <b>LOG TK TELE (DÙNG CHUNG)</b>\n"
            "<i>Giữ nguyên +84 327387944 / @saiginh200 · Auto join 4 kênh</i>\n\n"
            f"{body}"
        )
        rows = [[ui.btn("📲 OTP / SĐT", f"{prefix}:add_otp", style=ui.GREEN), ui.btn("📋 Session", f"{prefix}:add_sess", style=ui.BLUE)]]
        for a in accs[:10]:
            if not (a.get("is_protected") or is_protected_account(a.get("phone", ""), a.get("username", ""))):
                lbl = f"@{a['username']}" if a.get("username") else str(a["phone"] or a["tg_user_id"])
                rows.append([ui.btn(f"🗑 Gỡ {lbl}", f"{prefix}:del_tg:{a['tg_user_id']}", style=ui.RED)])
        rows.append([ui.btn("⬅️ Tiện ích", f"{prefix}:hub", style=ui.BLUE)])
        return text, ui.markup(rows)

    def render_ping_menu(self, *, prefix: str = "ut") -> tuple[str, dict[str, Any]]:
        links = self.store.list_ping_links()
        body = "<i>Chưa có link nào.</i>" if not links else "\n".join(
            f"🟢 <b>#{l['id']}</b> · <code>{ui.esc(l['url'])}</code> ({ui.esc(l.get('last_status') or '—')} {int(l.get('last_ms') or 0)}ms)"
            for l in links
        )
        rows = [[ui.btn("➕ Thêm link", f"{prefix}:add_ping", style=ui.GREEN)]]
        for l in links[:10]:
            rows.append([ui.btn(f"🗑 Xoá #{l['id']}", f"{prefix}:del_ping:{l['id']}", style=ui.RED)])
        rows.append([ui.btn("⬅️ Tiện ích", f"{prefix}:hub", style=ui.BLUE)])
        return f"📡 <b>PING 5 PHÚT (TỰ ĐỘNG)</b>\n\n{body}", ui.markup(rows)

    # --- Stateful input ---
    def has_pending_input(self, tg_id: int) -> bool:
        return tg_id in self._input_modes

    def clear_input(self, tg_id: int) -> None:
        self._input_modes.pop(tg_id, None)
        pend = self._pending_logins.pop(tg_id, None)
        if pend and pend.get("client"):
            try:
                _run_otp_async(pend["client"].disconnect(), timeout=10.0)
            except Exception:
                pass

    def handle_input(self, tg_id: int, text: str, send_fn: Any, delete_msg_fn: Any = None, msg_id: int | None = None, *, prefix: str = "ut") -> bool:
        mode = self._input_modes.get(tg_id)
        if not mode:
            return False
        raw = text.strip()

        if mode == "add_game":
            if msg_id and delete_msg_fn:
                delete_msg_fn(tg_id, msg_id)
            parts = raw.split(maxsplit=1)
            if len(parts) < 2:
                send_fn(tg_id, "⚠️ Nhập đúng: <code>taikhoan matkhau</code>")
                return True
            self._input_modes.pop(tg_id, None)
            client, bal, err = LC79Client.login(parts[0].strip(), parts[1].strip())
            if not client:
                send_fn(tg_id, f"❌ Đăng nhập LC79 lỗi: {ui.esc(err)}")
                return True
            if int(tg_id) not in config.ADMIN_TELEGRAM_IDS:
                cur_cnt = self.store.count_redeem_accounts(tg_id)
                existing = [a for a in self.store.list_redeem_accounts(tg_id) if a["username"] == client.username]
                if not existing and cur_cnt >= MAX_REDEEM_ACCOUNTS_USER:
                    send_fn(tg_id, f"⚠️ Mỗi tài khoản chỉ được thêm tối đa <b>{MAX_REDEEM_ACCOUNTS_USER} TK game LC79</b>.")
                    return True
            self.store.save_redeem_account(
                username=client.username, password_md5=client.password_md5,
                nickname=client.nickname, jwt=client.jwt, access_token=client.access_token, balance=bal,
                owner_id=tg_id,
            )
            t, kb = self.render_code_hub(tg_id, prefix=prefix)
            send_fn(tg_id, f"✅ Đã thêm <b>{ui.esc(client.nickname)}</b> ({ui.fmt(bal)}đ)\n\n" + t, kb)
            return True

        if mode == "add_ping":
            self._input_modes.pop(tg_id, None)
            if not re.match(r"^https?://", raw, re.I):
                send_fn(tg_id, "⚠️ Link phải bắt đầu bằng <code>https://</code> hoặc <code>http://</code>.")
                return True
            lid = self.store.add_ping_link(tg_id, raw)
            t, kb = self.render_ping_menu(prefix=prefix)
            send_fn(tg_id, f"✅ Đã thêm link <b>#{lid}</b>!\n\n" + t, kb)
            return True

        if mode == "add_sess":
            self._input_modes.pop(tg_id, None)
            if msg_id and delete_msg_fn:
                delete_msg_fn(tg_id, msg_id)
            if TelegramClient is None or not config.TG_API_ID or not config.TG_API_HASH:
                send_fn(tg_id, "⚠️ Thiếu <code>TG_API_ID</code> / <code>TG_API_HASH</code>.")
                return True
            try:
                async def _vs() -> tuple[dict[str, Any], str]:
                    cl = TelegramClient(StringSession(raw), config.TG_API_ID, config.TG_API_HASH)
                    await cl.connect()
                    try:
                        if not await cl.is_user_authorized():
                            raise ValueError("StringSession hết hạn.")
                        me = await cl.get_me()
                        ph, un = str(getattr(me, "phone", "") or ""), str(getattr(me, "username", "") or "")
                        dn = f"{getattr(me, 'first_name', '') or ''} {getattr(me, 'last_name', '') or ''}".strip()
                        note = await _cleanup_and_join(cl, ph, un)
                        return {"id": int(me.id), "phone": ph, "username": un, "name": dn}, note
                    finally:
                        await cl.disconnect()
                info, note = _run_async(_vs())
                self._watcher_reload.set(); self.store.save_tg_account(tg_user_id=info["id"], owner_id=tg_id, phone=info["phone"], username=info["username"], display_name=info["name"], session_str=raw)
                t, kb = self.render_tg_accounts(prefix=prefix)
                send_fn(tg_id, f"✅ Đã lưu <b>@{ui.esc(info['username'] or info['phone'])}</b>!\n<i>{ui.esc(note)}</i>\n\n" + t, kb)
            except Exception as exc:
                send_fn(tg_id, f"❌ Lỗi session: {ui.esc(str(exc)[:160])}")
            return True

        if mode == "otp_phone":
            if msg_id and delete_msg_fn:
                delete_msg_fn(tg_id, msg_id)
            if TelegramClient is None or not config.TG_API_ID or not config.TG_API_HASH:
                self._input_modes.pop(tg_id, None)
                send_fn(tg_id, "⚠️ Thiếu <code>TG_API_ID</code> / <code>TG_API_HASH</code>.")
                return True
            phone = raw.replace(" ", "")
            try:
                async def _sc() -> Any:
                    cl = TelegramClient(StringSession(), config.TG_API_ID, config.TG_API_HASH)
                    await cl.connect()
                    sent = await cl.send_code_request(phone)
                    return cl, sent.phone_code_hash
                cl, pch = _run_otp_async(_sc())
                self._pending_logins[tg_id] = {"client": cl, "phone": phone, "hash": pch}
                self._input_modes[tg_id] = "otp_code"
                send_fn(tg_id, "📩 Nhập mã OTP (VD: <code>12345</code>):")
            except Exception as exc:
                self._input_modes.pop(tg_id, None)
                send_fn(tg_id, f"❌ Lỗi gửi OTP: {ui.esc(str(exc)[:160])}")
            return True

        if mode in ("otp_code", "otp_2fa"):
            if msg_id and delete_msg_fn:
                delete_msg_fn(tg_id, msg_id)
            pend = self._pending_logins.get(tg_id)
            if not pend:
                self._input_modes.pop(tg_id, None)
                return True
            try:
                async def _si() -> tuple[str, dict[str, Any], str]:
                    cl = pend["client"]
                    if mode == "otp_code":
                        await cl.sign_in(phone=pend["phone"], code=raw.replace("-", "").replace(" ", ""), phone_code_hash=pend["hash"])
                    else:
                        await cl.sign_in(password=raw)
                    me = await cl.get_me()
                    ss = cl.session.save()
                    ph, un = str(getattr(me, "phone", "") or pend["phone"]), str(getattr(me, "username", "") or "")
                    dn = f"{getattr(me, 'first_name', '') or ''} {getattr(me, 'last_name', '') or ''}".strip()
                    note = await _cleanup_and_join(cl, ph, un)
                    await cl.disconnect()
                    return ss, {"id": int(me.id), "phone": ph, "username": un, "name": dn}, note
                ss, info, note = _run_otp_async(_si())
                self._pending_logins.pop(tg_id, None)
                self._input_modes.pop(tg_id, None)
                self._watcher_reload.set(); self.store.save_tg_account(tg_user_id=info["id"], owner_id=tg_id, phone=info["phone"], username=info["username"], display_name=info["name"], session_str=ss)
                t, kb = self.render_tg_accounts(prefix=prefix)
                send_fn(tg_id, f"✅ Đăng nhập thành công!\n<i>{ui.esc(note)}</i>\n\n" + t, kb)
            except SessionPasswordNeededError:
                self._input_modes[tg_id] = "otp_2fa"
                send_fn(tg_id, "🔐 Nhập mật khẩu 2FA:")
            except Exception as exc:
                self.clear_input(tg_id)
                send_fn(tg_id, f"❌ Lỗi đăng nhập: {ui.esc(str(exc)[:160])}")
            return True
        return False

    def handle_callback(self, act: str, tg_id: int, chat_id: int, edit_id: int | None, cb_id: str, tg_api: Any, *, prefix: str = "ut") -> None:
        if act.startswith("approve:"):
            if int(tg_id) not in config.ADMIN_TELEGRAM_IDS:
                tg_api.answer_callback(cb_id, "Chỉ Admin mới duyệt được!", show_alert=True)
                return
            try:
                target_id = int(act.split(":", 1)[1])
            except Exception:
                tg_api.answer_callback(cb_id, "ID không hợp lệ")
                return
            exp = self.store.grant_paid_days(target_id, 1)
            exp_str = datetime.fromtimestamp(exp, config.VN_TZ).strftime("%d/%m %H:%M")
            tg_api.answer_callback(cb_id, f"Đã kích hoạt +1 ngày cho {target_id}")
            tg_api.send_message(chat_id, f"✅ Đã duyệt <b>+1 ngày</b> Tiện ích cho <code>{target_id}</code> (hết hạn: <b>{exp_str}</b>).")
            if self.notify_fn:
                try:
                    self.notify_fn(target_id, f"🎉 <b>Đã kích hoạt Tiện ích!</b>\nHạn dùng đến: <b>{exp_str}</b> (giờ VN).\nBấm <b>🛠 Tiện ích</b> để sử dụng ngay!")
                except Exception:
                    pass
            return

        if act == "cancel_qr":
            self._clear_active_qr(tg_id, delete_msg=True)
            tg_api.answer_callback(cb_id, "Đã huỷ mã QR!")
            tg_api.send_message(chat_id, "❌ Đã huỷ giao dịch mua Tiện ích.", ui.markup([[ui.btn("🏠 Menu", "menu:home", style=ui.BLUE)]]))
            return

        if act == "check_tx":
            if self.has_access(tg_id):
                self._clear_active_qr(tg_id, delete_msg=True)
                tg_api.answer_callback(cb_id, "✅ Đã nhận thanh toán!", show_alert=True)
                t, kb = self.render_utils_hub(tg_id, prefix=prefix)
                tg_api.send_message(chat_id, t, kb)
                return
            info = self._active_qr.get(tg_id)
            if not info or time.time() > float(info.get("expires_at") or 0):
                self._clear_active_qr(tg_id, delete_msg=True)
                tg_api.answer_callback(cb_id, "⏰ Mã QR đã hết hạn 10 phút! Hãy tạo mã mới.", show_alert=True)
                return
            rem = max(0, int(float(info["expires_at"]) - time.time()))
            mm, ss = divmod(rem, 60)
            now_vn = datetime.now(config.VN_TZ).strftime("%H:%M:%S")
            tg_api.answer_callback(cb_id, f"⏳ Chưa thấy giao dịch ({now_vn}). Còn {mm}p{ss:02d}s.", show_alert=True)
            return

        if act == "buy_yes":
            now = time.time()
            last = self._qr_cooldown.get(tg_id, 0.0)
            wait = int(AUTOCODE_QR_COOLDOWN - (now - last))
            if wait > 0:
                tg_api.answer_callback(cb_id, f"Vui lòng chờ {wait}s trước khi tạo lại mã QR!", show_alert=True)
                return
            self._qr_cooldown[tg_id] = now
            memo = f"autocode{tg_id}"
            try:
                png = build_tpbank_qr_png(tg_id)
            except Exception as exc:
                log.warning("build_tpbank_qr_png err: %s", str(exc)[:120])
                png = b""
            exp_ts = now + AUTOCODE_QR_TTL
            exp_vn = datetime.fromtimestamp(exp_ts, config.VN_TZ).strftime("%H:%M %d/%m")
            cap = (
                "💳 <b>THANH TOÁN TIỆN ÍCH AUTO CODE LC79</b>\n\n"
                f"🏦 <b>Ngân hàng:</b> <code>{AUTOCODE_BANK_NAME}</code>\n"
                f"🔢 <b>STK:</b> <code>{AUTOCODE_STK}</code>\n"
                f"👤 <b>Chủ TK:</b> <b>{AUTOCODE_OWNER}</b>\n"
                "💵 <b>Số tiền:</b> <code>5.555 VNĐ</code> <i>(1 ngày)</i>\n"
                f"📝 <b>Nội dung:</b> <code>{memo}</code>\n"
                f"⏰ <b>Hạn mã QR:</b> <b>{exp_vn}</b> <i>(10 phút · giờ VN)</i>\n\n"
                "<i>Chuyển đúng nội dung hệ thống tự duyệt ngay.</i>"
            )
            kb = ui.markup([
                [ui.btn("🔍 Kiểm tra giao dịch", f"{prefix}:check_tx", style=ui.GREEN)],
                [ui.btn("❌ Huỷ", f"{prefix}:cancel_qr", style=ui.RED)],
            ])
            tg_api.answer_callback(cb_id, "Đã tạo mã QR TPBank (hạn 10 phút)!")
            sent_mid = None
            if png and hasattr(tg_api, "send_photo"):
                sent_mid = tg_api.send_photo(chat_id, png, cap, kb, filename=f"qr_{memo}.png")
            else:
                sent_mid = tg_api.send_message(chat_id, cap, kb)
            self._clear_active_qr(tg_id, delete_msg=True)
            self._active_qr[tg_id] = {"memo": memo, "amount": AUTOCODE_PRICE, "expires_at": exp_ts, "chat_id": chat_id, "msg_id": sent_mid}
            if sent_mid:
                self._schedule_delete(chat_id, sent_mid, AUTOCODE_QR_TTL)
            for aid in config.ADMIN_TELEGRAM_IDS:
                try:
                    tg_api.send_message(
                        aid,
                        f"💰 <b>YÊU CẦU MUA TIỆN ÍCH</b>\nUser: <code>{tg_id}</code>\nNội dung: <code>{memo}</code>\nSố tiền: <b>5.555 VNĐ / ngày</b>",
                        ui.markup([[ui.btn("✅ Duyệt +1 ngày", f"{prefix}:approve:{tg_id}", style=ui.GREEN)]]),
                    )
                except Exception:
                    pass
            return

        if not self.has_access(tg_id):
            tg_api.answer_callback(cb_id)
            t, kb = self.render_paywall_prompt(prefix=prefix)
            if edit_id:
                tg_api.edit_message(chat_id, edit_id, t, kb)
            else:
                tg_api.send_message(chat_id, t, kb)
            return

        _admin_only = act in ("tg_list", "add_otp", "add_sess", "ping_list", "add_ping", "ping_now", "run_ci") or act.startswith(("del_tg:", "del_ping:", "tog_ping:"))
        if _admin_only and int(tg_id) not in config.ADMIN_TELEGRAM_IDS:
            tg_api.answer_callback(cb_id, "Chỉ Admin mới cấu hình nguồn Tele & Ping!", show_alert=True)
            return

        if act == "hub":
            self.clear_input(tg_id)
            tg_api.answer_callback(cb_id)
            t, kb = self.render_utils_hub(tg_id, prefix=prefix)
        elif act == "code_hub":
            self.clear_input(tg_id)
            tg_api.answer_callback(cb_id)
            t, kb = self.render_code_hub(tg_id, prefix=prefix)
        elif act == "add_game":
            if int(tg_id) not in config.ADMIN_TELEGRAM_IDS and self.store.count_redeem_accounts(tg_id) >= MAX_REDEEM_ACCOUNTS_USER:
                tg_api.answer_callback(cb_id, f"Tối đa {MAX_REDEEM_ACCOUNTS_USER} TK game LC79!", show_alert=True)
                return
            self._input_modes[tg_id] = "add_game"
            tg_api.answer_callback(cb_id)
            tg_api.send_message(chat_id, "➕ <b>THÊM TK GAME LC79</b>\nNhập: <code>taikhoan matkhau</code>", ui.markup([[ui.btn("✖ Hủy", f"{prefix}:code_hub", style=ui.RED)]]))
            return
        elif act == "del_game_menu":
            tg_api.answer_callback(cb_id)
            t, kb = self.render_del_game_menu(tg_id, prefix=prefix)
        elif act.startswith("del_game:"):
            self.store.delete_redeem_account(int(act.split(":", 1)[1]))
            tg_api.answer_callback(cb_id, "Đã xoá TK game")
            t, kb = self.render_code_hub(tg_id, prefix=prefix)
        elif act == "sync_game":
            tg_api.answer_callback(cb_id, "Đang đồng bộ...")
            res = self.sync_all_redeem_accounts(owner_id=tg_id)
            t, kb = self.render_code_hub(tg_id, prefix=prefix)
            t = f"✅ {res}\n\n" + t
        elif act == "tg_list":
            self.clear_input(tg_id)
            tg_api.answer_callback(cb_id)
            t, kb = self.render_tg_accounts(prefix=prefix)
        elif act == "add_otp":
            self._input_modes[tg_id] = "otp_phone"
            tg_api.answer_callback(cb_id)
            tg_api.send_message(chat_id, "📲 Nhập SĐT (VD: <code>+84987654321</code>):", ui.markup([[ui.btn("✖ Hủy", f"{prefix}:tg_list", style=ui.RED)]]))
            return
        elif act == "add_sess":
            self._input_modes[tg_id] = "add_sess"
            tg_api.answer_callback(cb_id)
            tg_api.send_message(chat_id, "📋 Dán <b>StringSession</b> Telethon:", ui.markup([[ui.btn("✖ Hủy", f"{prefix}:tg_list", style=ui.RED)]]))
            return
        elif act.startswith("del_tg:"):
            ok = self._watcher_reload.set(); self.store.delete_tg_account(int(act.split(":", 1)[1]))
            tg_api.answer_callback(cb_id, "Đã gỡ TK" if ok else "TK bảo vệ, không thể gỡ!", show_alert=not ok)
            t, kb = self.render_tg_accounts(prefix=prefix)
        elif act == "run_ci":
            tg_api.answer_callback(cb_id, "Đang chạy check-in...")
            threading.Thread(target=self.run_checkin_all, kwargs={"notify_chat": chat_id}, daemon=True).start()
            return
        elif act == "ping_list":
            self.clear_input(tg_id)
            tg_api.answer_callback(cb_id)
            t, kb = self.render_ping_menu(prefix=prefix)
        elif act == "add_ping":
            self._input_modes[tg_id] = "add_ping"
            tg_api.answer_callback(cb_id)
            tg_api.send_message(chat_id, "➕ Nhập URL (VD: <code>https://your-bot.onrender.com</code>):", ui.markup([[ui.btn("✖ Hủy", f"{prefix}:ping_list", style=ui.RED)]]))
            return
        elif act == "ping_now":
            tg_api.answer_callback(cb_id, "Đang ping...")
            tg_api.send_message(chat_id, f"⚡ <b>PING NGAY</b>\n\n{self.ping_all_now()}")
            return
        elif act.startswith("tog_ping:"):
            self.store.toggle_ping_link(int(act.split(":", 1)[1]))
            tg_api.answer_callback(cb_id, "Đã đổi trạng thái")
            t, kb = self.render_ping_menu(prefix=prefix)
        elif act.startswith("del_ping:"):
            self.store.delete_ping_link(int(act.split(":", 1)[1]))
            tg_api.answer_callback(cb_id, "Đã xoá")
            t, kb = self.render_ping_menu(prefix=prefix)
        else:
            tg_api.answer_callback(cb_id)
            t, kb = self.render_utils_hub(tg_id, prefix=prefix)

        if edit_id:
            tg_api.edit_message(chat_id, edit_id, t, kb)
        else:
            tg_api.send_message(chat_id, t, kb)
