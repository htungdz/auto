from __future__ import annotations

import os
from datetime import timedelta, timezone

VN_TZ = timezone(timedelta(hours=7))

BOT_TOKEN = (os.environ.get("TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
SUNWIN_BOT_TOKEN = (os.environ.get("SW_TOKEN") or os.environ.get("SUNWIN_BOT_TOKEN", "")).strip()
SUNWIN_BOT_USERNAME = os.environ.get("SUNWIN_BOT_USERNAME", "").strip().lstrip("@")
LC79_BOT_USERNAME = os.environ.get("LC79_BOT_USERNAME", "").strip().lstrip("@")
TG_API_ID = int((os.environ.get("API_ID") or os.environ.get("TG_API_ID", "0")).strip() or "0")
TG_API_HASH = (os.environ.get("API_HASH") or os.environ.get("TG_API_HASH", "")).strip()
ALLOWED_IDS_RAW = os.environ.get("ALLOWED_TELEGRAM_IDS", "").strip()
ALLOWED_TELEGRAM_IDS: set[int] = {
    int(x.strip()) for x in ALLOWED_IDS_RAW.split(",") if x.strip().lstrip("-").isdigit()
}
POLL_TIMEOUT = max(10, min(int(os.environ.get("TG_POLL_TIMEOUT", "30")), 50))

VIP_IDS_RAW = os.environ.get("VIP_TELEGRAM_IDS", "").strip()
VIP_TELEGRAM_IDS: set[int] = {
    int(x.strip()) for x in VIP_IDS_RAW.split(",") if x.strip().lstrip("-").isdigit()
}
ADMIN_IDS_RAW = (os.environ.get("ADMIN") or os.environ.get("ADMIN_TELEGRAM_IDS", "")).strip()
ADMIN_TELEGRAM_IDS: set[int] = {
    int(x.strip()) for x in ADMIN_IDS_RAW.split(",") if x.strip().lstrip("-").isdigit()
}
GIF_COOLDOWN_ROUNDS = max(1, int(os.environ.get("GIF_COOLDOWN_ROUNDS", "3")))
WELCOME_REPEAT_INTERVAL = max(60, int(os.environ.get("WELCOME_REPEAT_INTERVAL", "18000")))

DATA_DIR = os.environ.get("LC79_DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
DB_PATH = os.environ.get("LC79_DB_PATH", os.path.join(DATA_DIR, "lc79_bot.sqlite3"))
CREDENTIAL_KEY = os.environ.get("LC79_CREDENTIAL_KEY", "").strip()

LC79_ORIGIN = os.environ.get("LC79_ORIGIN", "https://play.lc79.bet")
LC79_LOGIN_URL = "https://apifo88daigia.tele68.com/api"
LC79_WLB = "https://wlb.tele68.com"
LC79_GAMEAPI = "https://gameapi.tele68.com"
LC79_WSSLOT = "https://wsslot.tele68.com"
LC79_WCL = "https://wcl.tele68.com"

LC79_HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.7.8 Mobile/15E148 Safari/604.1"
    ),
    "Origin": LC79_ORIGIN,
    "Referer": LC79_ORIGIN + "/",
}

ACCOUNT_URL = LC79_WLB + "/v1/minigame/user/detail-info"
PROFILE_BALANCE_URL = LC79_GAMEAPI + "/v1/profile/balance"
JACKPOT_REST_URL = LC79_GAMEAPI + "/v1/top-jack-pot/data-update"
CHANGE_PASSWORD_URL = LC79_WLB + "/v1/minigame/user/change-password"
SECURITY_INFO_URL = LC79_WLB + "/v1/minigame/user/security-info"

CASH_IN_BANK_URL = LC79_GAMEAPI + "/v1/payment-app/cash-in/bank"
CASH_OUT_BANK_URL = LC79_GAMEAPI + "/v1/payment-app/cash-out/bank"
WALLET_USED_URL = LC79_GAMEAPI + "/v1/payment-app/wallet-used"
OTP_CASH_OUT_URL = LC79_GAMEAPI + "/v1/payment-app/otp-cash-out"
LIST_BANK_CASHOUT_URL = LC79_WLB + "/v1/lobby/payment-info/list-bank/cashout"
PAYMENT_CONFIG_URL = LC79_WLB + "/v1/lobby/payment-info/configuration"
XOCDIA_BET_HISTORY_URL = LC79_WCL + "/v1/chanlefull/bet"

MIN_DEPOSIT_BANK = 10_000
MAX_DEPOSIT_BANK = 300_000_000
MIN_WITHDRAW_BANK = 200_000
MAX_WITHDRAW_BANK = 101_000_000

TABLES = {
    "md5": {
        "key": "txmd5",
        "kind": "tx",
        "label": "TÀI XỈU MD5",
        "short": "MD5",
        "icon": "🔐",
        "duration_ms": 50000,
        "has_md5": True,
        "history": os.environ.get("LC79_MD5_HISTORY_API_URL", "https://wtxmd52.tele68.com/v1/txmd5/sessions"),
        "fallback": os.environ.get(
            "LC79_MD5_HISTORY_API_FALLBACK",
            "https://living-telecommunications-start-consoles.trycloudflare.com/api/txmd5",
        ),
        "ws_url": os.environ.get("LC79_MD5_WS_URL", "wss://wtxmd52.tele68.com"),
        "ws_path": os.environ.get("LC79_MD5_WS_PATH", "txmd5/"),
        "namespace": os.environ.get("LC79_MD5_WS_NAMESPACE", "/txmd5"),
        "origin": os.environ.get("LC79_MD5_WS_ORIGIN", "https://lc79b.bet"),
    },
    "tx": {
        "key": "tx",
        "kind": "tx",
        "label": "TÀI XỈU THƯỜNG",
        "short": "TX",
        "icon": "🎲",
        "duration_ms": 70000,
        "has_md5": False,
        "history": os.environ.get("LC79_TX_HISTORY_API_URL", "https://wtx.tele68.com/v1/tx/sessions"),
        "fallback": os.environ.get("LC79_TX_HISTORY_API_FALLBACK", ""),
        "ws_url": os.environ.get("LC79_TX_WS_URL", "wss://wtx.tele68.com"),
        "ws_path": os.environ.get("LC79_TX_WS_PATH", "tx/"),
        "namespace": os.environ.get("LC79_TX_WS_NAMESPACE", "/tx"),
        "origin": os.environ.get("LC79_TX_WS_ORIGIN", "https://lc79c.vin"),
    },
    "xd": {
        "key": "chanlefull",
        "kind": "xd",
        "label": "XÓC ĐĨA",
        "short": "XĐ",
        "icon": "🎪",
        "duration_ms": 40000,
        "has_md5": False,
        "history": "",
        "fallback": "",
        "ws_url": os.environ.get("LC79_XD_WS_URL", "wss://wcl.tele68.com"),
        "ws_path": os.environ.get("LC79_XD_WS_PATH", "chanlefull/"),
        "namespace": os.environ.get("LC79_XD_WS_NAMESPACE", "/chanlefull"),
        "origin": os.environ.get("LC79_XD_WS_ORIGIN", LC79_ORIGIN),
    },
}

DEFAULT_TABLE = "md5"
MAX_HISTORY = max(120, min(int(os.environ.get("LC79_MAX_HISTORY", "2000")), 15000))
SYNC_INTERVAL = max(6, int(os.environ.get("LC79_SYNC_INTERVAL", "12")))
BALANCE_SYNC_INTERVAL = max(3, int(os.environ.get("LC79_BALANCE_SYNC_INTERVAL", "4")))

WIN_NET_RATE = 0.98
LOSE_RATE = 1.0

TAI, XIU = "TAI", "XIU"

XD_CHAN = "chan"
XD_LE = "le"
XD_TWO_TRANG = "two_trang"
XD_TWO_DO = "two_do"
XD_THREE_TRANG = "three_trang"
XD_THREE_DO = "three_do"
XD_FOUR_TRANG = "four_trang"
XD_FOUR_DO = "four_do"

XD_BET_TYPES = (
    XD_CHAN, XD_LE,
    XD_TWO_TRANG, XD_TWO_DO,
    XD_THREE_TRANG, XD_THREE_DO,
    XD_FOUR_TRANG, XD_FOUR_DO,
)

XD_LABELS = {
    XD_CHAN: "CHẴN",
    XD_LE: "LẺ",
    XD_TWO_TRANG: "2 Trắng",
    XD_TWO_DO: "2 Đỏ",
    XD_THREE_TRANG: "3T 1Đ",
    XD_THREE_DO: "3Đ 1T",
    XD_FOUR_TRANG: "Tứ Trắng",
    XD_FOUR_DO: "Tứ Đỏ",
}

DEFAULT_BASE_BET = 1000

PLAY_MODES = {
    "ai": {
        "label": "🤖 Thông minh theo cầu AI (khuyên dùng)",
        "short": "AI",
        "desc": "Tự tính toán và đi vốn thông minh theo cầu AI & số dư",
    },
    "flat": {
        "label": "⚖️ Cược đều theo mức đã cài",
        "short": "Cược đều",
        "desc": "Cược đúng mức vốn gốc đã cài mỗi phiên, dễ kiểm soát",
    },
}
DEFAULT_PLAY_MODE = "ai"


def normalize_play_mode(raw: str | None) -> str:
    val = str(raw or "").strip().lower()
    if val in PLAY_MODES:
        return val
    if val in ("antoan", "canbang", "dalembert", "anti_mg", "martingale"):
        return "ai"
    if val in ("turbo", "maohiem"):
        return "flat"
    return DEFAULT_PLAY_MODE


DEPOSIT_PRESETS = [50_000, 100_000, 200_000, 500_000, 1_000_000, 2_000_000]
WITHDRAW_PRESETS = [200_000, 500_000, 1_000_000, 2_000_000, 5_000_000, 10_000_000]
BET_PRESETS = [1_000, 5_000, 10_000, 20_000, 50_000, 100_000, 500_000]

CARD_EDIT_MIN_INTERVAL = 1.2
QR_CACHE_MIN_REMAINING = 45

AI_API_BASE = os.environ.get("AI_API_BASE", "https://api.xpiki.com/v1").strip()
AI_API_KEY = (os.environ.get("AI_KEY") or os.environ.get("AI_API_KEY", "")).strip()
AI_MODEL = (os.environ.get("AI_MODEL") or "claude-sonnet-4-6").strip()
AI_MODELS = (os.environ.get("AI_MODELS") or "claude-sonnet-4-6,claude-haiku-4-5,claude-opus-4-6").strip()
AI_ADVISOR_TIMEOUT = max(2.0, min(float(os.environ.get("AI_ADVISOR_TIMEOUT", "4.0")), 12.0))
