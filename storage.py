from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any

from cryptography.fernet import Fernet

import config


class Storage:
    def __init__(self, db_path: str | None = None, credential_key: str | None = None):
        self.db_path = db_path or config.DB_PATH
        self._key_override = (credential_key if credential_key is not None else config.CREDENTIAL_KEY).strip()
        self._lock = threading.RLock()
        self._cipher: Fernet | None = None
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        tg_id INTEGER PRIMARY KEY,
                        username TEXT NOT NULL DEFAULT '',
                        nickname TEXT NOT NULL DEFAULT '',
                        password_enc TEXT NOT NULL DEFAULT '',
                        access_token TEXT NOT NULL DEFAULT '',
                        jwt TEXT NOT NULL DEFAULT '',
                        last_balance INTEGER NOT NULL DEFAULT 0,
                        initial_balance INTEGER NOT NULL DEFAULT 0,
                        updated_at REAL NOT NULL DEFAULT 0
                    );

                    CREATE TABLE IF NOT EXISTS table_settings (
                        tg_id INTEGER NOT NULL,
                        table_key TEXT NOT NULL,
                        base_bet INTEGER NOT NULL DEFAULT 5000,
                        play_mode TEXT NOT NULL DEFAULT 'ai',
                        ai_min_bet INTEGER NOT NULL DEFAULT 0,
                        ai_max_bet INTEGER NOT NULL DEFAULT 0,
                        lot_enabled INTEGER NOT NULL DEFAULT 1,
                        lot_quad_enabled INTEGER NOT NULL DEFAULT 1,
                        lot_ratio INTEGER NOT NULL DEFAULT 20,
                        stop_loss INTEGER NOT NULL DEFAULT 0,
                        stop_win INTEGER NOT NULL DEFAULT 0,
                        daily_limit INTEGER NOT NULL DEFAULT 0,
                        auto_withdraw INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (tg_id, table_key)
                    );

                    CREATE TABLE IF NOT EXISTS bet_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        tg_id INTEGER NOT NULL,
                        table_key TEXT NOT NULL,
                        sid TEXT NOT NULL,
                        pred TEXT,
                        result TEXT,
                        dice TEXT NOT NULL DEFAULT '',
                        total INTEGER,
                        pred_ok INTEGER,
                        placed INTEGER NOT NULL DEFAULT 0,
                        bet_amount INTEGER NOT NULL DEFAULT 0,
                        delta INTEGER,
                        md5_before TEXT NOT NULL DEFAULT '',
                        md5_raw TEXT NOT NULL DEFAULT '',
                        md5_after TEXT NOT NULL DEFAULT '',
                        md5_match INTEGER,
                        confidence REAL NOT NULL DEFAULT 0,
                        reason TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL,
                        UNIQUE (tg_id, table_key, sid)
                    );
                    CREATE INDEX IF NOT EXISTS idx_bet_history_user ON bet_history(tg_id, table_key, created_at DESC);
                    CREATE TABLE IF NOT EXISTS welcome_state (
                        tg_id INTEGER PRIMARY KEY,
                        last_sent_at REAL NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS feedbacks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        tg_id INTEGER NOT NULL,
                        tg_username TEXT NOT NULL DEFAULT '',
                        tg_name TEXT NOT NULL DEFAULT '',
                        photos_json TEXT NOT NULL DEFAULT '[]',
                        message TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL
                    );
                    """
                )
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(table_settings)").fetchall()}
                migrations = [
                    ("play_mode", "TEXT NOT NULL DEFAULT 'ai'"),
                    ("ai_min_bet", "INTEGER NOT NULL DEFAULT 0"),
                    ("ai_max_bet", "INTEGER NOT NULL DEFAULT 0"),
                    ("lot_enabled", "INTEGER NOT NULL DEFAULT 1"),
                    ("lot_quad_enabled", "INTEGER NOT NULL DEFAULT 1"),
                    ("lot_ratio", "INTEGER NOT NULL DEFAULT 20"),
                    ("auto_withdraw", "INTEGER NOT NULL DEFAULT 0"),
                ]
                for col, ddl in migrations:
                    if col not in cols:
                        conn.execute(f"ALTER TABLE table_settings ADD COLUMN {col} {ddl}")
                conn.commit()
            finally:
                conn.close()

    def _get_cipher(self) -> Fernet:
        if self._cipher is not None:
            return self._cipher
        with self._lock:
            if self._cipher is not None:
                return self._cipher
            if self._key_override:
                key = self._key_override.encode("ascii")
            else:
                key_path = self.db_path + ".key"
                if os.path.exists(key_path):
                    with open(key_path, "rb") as fh:
                        key = fh.read().strip()
                else:
                    key = Fernet.generate_key()
                    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(key)
            self._cipher = Fernet(key)
            return self._cipher

    def encrypt_secret(self, plain: str) -> str:
        if not plain:
            return ""
        return self._get_cipher().encrypt(plain.encode("utf-8")).decode("ascii")

    def decrypt_secret(self, token: str) -> str:
        if not token:
            return ""
        try:
            return self._get_cipher().decrypt(token.encode("ascii")).decode("utf-8")
        except Exception:
            return ""

    def save_user_auth(
        self,
        tg_id: int,
        *,
        username: str,
        nickname: str,
        access_token: str,
        jwt: str,
        balance: int = 0,
        password_md5: str | None = None,
        reset_baseline: bool = False,
    ) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT password_enc, initial_balance FROM users WHERE tg_id=?", (tg_id,)
                ).fetchone()
                pw_enc = (
                    self.encrypt_secret(password_md5)
                    if password_md5
                    else (existing["password_enc"] if existing else "")
                )
                init_bal = (
                    int(balance)
                    if reset_baseline or not existing
                    else int(existing["initial_balance"] or balance)
                )
                conn.execute(
                    """
                    INSERT INTO users (tg_id, username, nickname, password_enc, access_token, jwt,
                                       last_balance, initial_balance, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(tg_id) DO UPDATE SET
                        username=excluded.username,
                        nickname=excluded.nickname,
                        password_enc=excluded.password_enc,
                        access_token=excluded.access_token,
                        jwt=excluded.jwt,
                        last_balance=excluded.last_balance,
                        initial_balance=excluded.initial_balance,
                        updated_at=excluded.updated_at
                    """,
                    (tg_id, username, nickname, pw_enc, access_token, jwt, int(balance), init_bal, now),
                )
                conn.commit()
            finally:
                conn.close()

    def update_user_password(self, tg_id: int, new_password_md5: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE users SET password_enc=?, updated_at=? WHERE tg_id=?",
                    (self.encrypt_secret(new_password_md5), time.time(), tg_id),
                )
                conn.commit()
            finally:
                conn.close()

    def load_user(self, tg_id: int) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,)).fetchone()
                if not row:
                    return None
                data = dict(row)
                data["password_md5"] = self.decrypt_secret(data.get("password_enc") or "")
                return data
            finally:
                conn.close()

    def update_balance(self, tg_id: int, balance: int, reset_baseline: bool = False) -> None:
        with self._lock:
            conn = self._connect()
            try:
                if reset_baseline:
                    conn.execute(
                        "UPDATE users SET last_balance=?, initial_balance=?, updated_at=? WHERE tg_id=?",
                        (int(balance), int(balance), time.time(), tg_id),
                    )
                else:
                    conn.execute(
                        "UPDATE users SET last_balance=?, updated_at=? WHERE tg_id=?",
                        (int(balance), time.time(), tg_id),
                    )
                conn.commit()
            finally:
                conn.close()

    def clear_user_auth(self, tg_id: int) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM users WHERE tg_id=?", (tg_id,))
                conn.commit()
            finally:
                conn.close()

    def reset_user_all(self, tg_id: int) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM bet_history WHERE tg_id=?", (tg_id,))
                conn.execute("DELETE FROM table_settings WHERE tg_id=?", (tg_id,))
                conn.execute("DELETE FROM users WHERE tg_id=?", (tg_id,))
                conn.commit()
            finally:
                conn.close()

    def save_table_settings(self, tg_id: int, table_key: str, st: dict[str, Any]) -> None:
        play_mode = config.normalize_play_mode(st.get("play_mode"))
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO table_settings (
                        tg_id, table_key, base_bet, play_mode,
                        ai_min_bet, ai_max_bet, lot_enabled, lot_quad_enabled, lot_ratio,
                        stop_loss, stop_win, daily_limit, auto_withdraw
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(tg_id, table_key) DO UPDATE SET
                        base_bet=excluded.base_bet,
                        play_mode=excluded.play_mode,
                        ai_min_bet=excluded.ai_min_bet,
                        ai_max_bet=excluded.ai_max_bet,
                        lot_enabled=excluded.lot_enabled,
                        lot_quad_enabled=excluded.lot_quad_enabled,
                        lot_ratio=excluded.lot_ratio,
                        stop_loss=excluded.stop_loss,
                        stop_win=excluded.stop_win,
                        daily_limit=excluded.daily_limit,
                        auto_withdraw=excluded.auto_withdraw
                    """,
                    (
                        tg_id,
                        table_key,
                        int(st.get("base_bet") or 5000),
                        play_mode,
                        max(0, int(st.get("ai_min_bet") or 0)),
                        max(0, int(st.get("ai_max_bet") or 0)),
                        1,
                        1,
                        max(5, min(50, int(st.get("lot_ratio") or 20))),
                        int(st.get("stop_loss") or 0),
                        int(st.get("stop_win") or 0),
                        int(st.get("daily_limit") or 0),
                        1 if st.get("auto_withdraw", False) else 0,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def load_table_settings(self, tg_id: int, table_key: str) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM table_settings WHERE tg_id=? AND table_key=?",
                    (tg_id, table_key),
                ).fetchone()
                if not row:
                    return {}
                d = dict(row)
                d["play_mode"] = config.normalize_play_mode(d.get("play_mode") or d.get("mode"))
                d["lot_enabled"] = True
                d["lot_quad_enabled"] = True
                d["lot_ratio"] = max(5, min(50, int(d.get("lot_ratio") or 20)))
                d["auto_withdraw"] = bool(d.get("auto_withdraw", 0))
                return d
            finally:
                conn.close()

    def save_bet_record(self, tg_id: int, table_key: str, rec: dict[str, Any]) -> None:
        dice_val = rec.get("dice") or []
        dice_str = json.dumps(dice_val) if isinstance(dice_val, (list, tuple)) else str(dice_val)
        pred_ok = None if rec.get("pred_ok") is None else (1 if rec["pred_ok"] else 0)
        md5_match = None if rec.get("md5_match") is None else (1 if rec["md5_match"] else 0)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO bet_history (
                        tg_id, table_key, sid, pred, result, dice, total, pred_ok,
                        placed, bet_amount, delta,
                        md5_before, md5_raw, md5_after, md5_match,
                        confidence, reason, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(tg_id, table_key, sid) DO UPDATE SET
                        pred=excluded.pred,
                        result=excluded.result,
                        dice=excluded.dice,
                        total=excluded.total,
                        pred_ok=excluded.pred_ok,
                        placed=excluded.placed,
                        bet_amount=excluded.bet_amount,
                        delta=excluded.delta,
                        md5_before=excluded.md5_before,
                        md5_raw=excluded.md5_raw,
                        md5_after=excluded.md5_after,
                        md5_match=excluded.md5_match,
                        confidence=excluded.confidence,
                        reason=excluded.reason
                    """,
                    (
                        tg_id,
                        table_key,
                        str(rec.get("sid") or "?"),
                        rec.get("pred"),
                        rec.get("res"),
                        dice_str,
                        rec.get("total"),
                        pred_ok,
                        1 if rec.get("placed") else 0,
                        int(rec.get("bet") or 0),
                        rec.get("delta"),
                        str(rec.get("md5_before") or ""),
                        str(rec.get("md5_raw") or ""),
                        str(rec.get("md5_after") or ""),
                        md5_match,
                        float(rec.get("confidence") or 0.0),
                        str(rec.get("reason") or "")[:160],
                        float(rec.get("ts") or time.time()),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_recent_bets(self, tg_id: int, table_key: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        with self._lock:
            conn = self._connect()
            try:
                if table_key:
                    rows = conn.execute(
                        "SELECT * FROM bet_history WHERE tg_id=? AND table_key=? ORDER BY created_at DESC LIMIT ?",
                        (tg_id, table_key, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM bet_history WHERE tg_id=? ORDER BY created_at DESC LIMIT ?",
                        (tg_id, limit),
                    ).fetchall()
                out = []
                for row in rows:
                    d = dict(row)
                    try:
                        d["dice"] = json.loads(d["dice"]) if d.get("dice") else []
                    except Exception:
                        d["dice"] = []
                    d["pred_ok"] = None if d["pred_ok"] is None else bool(d["pred_ok"])
                    d["md5_match"] = None if d["md5_match"] is None else bool(d["md5_match"])
                    d["placed"] = bool(d["placed"])
                    out.append(d)
                return out
            finally:
                conn.close()

    def get_bet_stats(self, tg_id: int, table_key: str | None = None) -> dict[str, int]:
        with self._lock:
            conn = self._connect()
            try:
                if table_key:
                    row = conn.execute(
                        """
                        SELECT
                            COUNT(*) AS total_seen,
                            SUM(CASE WHEN placed = 1 THEN 1 ELSE 0 END) AS placed_total,
                            SUM(CASE WHEN placed = 1 AND pred_ok = 1 THEN 1 ELSE 0 END) AS wins,
                            SUM(CASE WHEN placed = 1 AND pred_ok = 0 THEN 1 ELSE 0 END) AS losses,
                            SUM(CASE WHEN placed = 1 THEN bet_amount ELSE 0 END) AS total_bet,
                            SUM(CASE WHEN placed = 1 THEN COALESCE(delta, 0) ELSE 0 END) AS net_pnl,
                            SUM(CASE WHEN md5_match = 0 THEN 1 ELSE 0 END) AS md5_mismatch
                        FROM bet_history
                        WHERE tg_id=? AND table_key=?
                        """,
                        (tg_id, table_key),
                    ).fetchone()
                else:
                    row = conn.execute(
                        """
                        SELECT
                            COUNT(*) AS total_seen,
                            SUM(CASE WHEN placed = 1 THEN 1 ELSE 0 END) AS placed_total,
                            SUM(CASE WHEN placed = 1 AND pred_ok = 1 THEN 1 ELSE 0 END) AS wins,
                            SUM(CASE WHEN placed = 1 AND pred_ok = 0 THEN 1 ELSE 0 END) AS losses,
                            SUM(CASE WHEN placed = 1 THEN bet_amount ELSE 0 END) AS total_bet,
                            SUM(CASE WHEN placed = 1 THEN COALESCE(delta, 0) ELSE 0 END) AS net_pnl,
                            SUM(CASE WHEN md5_match = 0 THEN 1 ELSE 0 END) AS md5_mismatch
                        FROM bet_history
                        WHERE tg_id=?
                        """,
                        (tg_id,),
                    ).fetchone()
                return {
                    "total_seen": int(row["total_seen"] or 0),
                    "placed_total": int(row["placed_total"] or 0),
                    "wins": int(row["wins"] or 0),
                    "losses": int(row["losses"] or 0),
                    "total_bet": int(row["total_bet"] or 0),
                    "net_pnl": int(row["net_pnl"] or 0),
                    "md5_mismatch": int(row["md5_mismatch"] or 0),
                }
            finally:
                conn.close()

    def get_md5_audit_stats(self, tg_id: int) -> dict[str, int]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS total,
                        SUM(CASE WHEN md5_match = 1 THEN 1 ELSE 0 END) AS matched,
                        SUM(CASE WHEN md5_match = 0 THEN 1 ELSE 0 END) AS mismatched
                    FROM bet_history
                    WHERE tg_id=? AND md5_before != '' AND md5_raw != ''
                    """,
                    (tg_id,),
                ).fetchone()
                return {
                    "total": int(row["total"] or 0),
                    "matched": int(row["matched"] or 0),
                    "mismatched": int(row["mismatched"] or 0),
                }
            finally:
                conn.close()

    def get_welcome_last_sent(self, tg_id: int) -> float:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT last_sent_at FROM welcome_state WHERE tg_id=?", (int(tg_id),)).fetchone()
                return float(row["last_sent_at"]) if row else 0.0
            finally:
                conn.close()

    def set_welcome_last_sent(self, tg_id: int, ts: float) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO welcome_state (tg_id, last_sent_at) VALUES (?, ?) "
                    "ON CONFLICT(tg_id) DO UPDATE SET last_sent_at=excluded.last_sent_at",
                    (int(tg_id), float(ts)),
                )
                conn.commit()
            finally:
                conn.close()

    def list_welcome_users(self) -> list[tuple[int, float]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT tg_id, last_sent_at FROM welcome_state").fetchall()
                return [(int(r["tg_id"]), float(r["last_sent_at"])) for r in rows]
            finally:
                conn.close()

    def touch_user(self, tg_id: int) -> None:
        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO welcome_state (tg_id, last_sent_at) VALUES (?, ?) "
                    "ON CONFLICT(tg_id) DO UPDATE SET last_sent_at=excluded.last_sent_at",
                    (int(tg_id), now),
                )
                conn.commit()
            finally:
                conn.close()

    def list_all_user_ids(self) -> list[int]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT tg_id FROM users UNION SELECT tg_id FROM welcome_state"
                ).fetchall()
                return [int(r["tg_id"]) for r in rows if int(r["tg_id"])]
            finally:
                conn.close()

    def add_feedback(
        self,
        tg_id: int,
        tg_username: str,
        tg_name: str,
        photo_ids: list[str],
        message: str,
    ) -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "INSERT INTO feedbacks (tg_id, tg_username, tg_name, photos_json, message, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        int(tg_id),
                        str(tg_username or ""),
                        str(tg_name or ""),
                        json.dumps(list(photo_ids)),
                        str(message or ""),
                        time.time(),
                    ),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()
