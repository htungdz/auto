from __future__ import annotations

import html
import time
from datetime import datetime
from typing import Any

import config
from engine import resolve_ai_bounds, signal_strength

BLUE = "primary"
GREEN = "success"
RED = "danger"

DICE_ICONS = {1: "1️⃣", 2: "2️⃣", 3: "3️⃣", 4: "4️⃣", 5: "5️⃣", 6: "6️⃣"}


def esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""))


def fmt(n: Any) -> str:
    try:
        return f"{int(round(float(n))):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "0"


def fmt_short(n: Any) -> str:
    try:
        v = float(n)
    except (TypeError, ValueError):
        return "0"
    if abs(v) >= 1_000_000_000:
        return f"{v / 1_000_000_000:.2f}B"
    if abs(v) >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if abs(v) >= 1_000:
        return f"{v / 1_000:.0f}K"
    return fmt(v)


def signed(n: Any) -> str:
    if n is None:
        return "—"
    v = int(round(float(n)))
    if v > 0:
        return f"+{fmt(v)}đ"
    if v < 0:
        return f"-{fmt(-v)}đ"
    return "0đ"


def side_badge(side: str | None) -> str:
    if side == config.TAI:
        return "🔴 <b>TÀI</b>"
    if side == config.XIU:
        return "🔵 <b>XỈU</b>"
    if side == config.XD_CHAN:
        return "🟢 <b>CHẴN</b>"
    if side == config.XD_LE:
        return "🟠 <b>LẺ</b>"
    return "⚪ <b>—</b>"


def dice_row(dice: list[Any] | None, is_xd: bool = False) -> str:
    if not dice:
        return "—"
    if is_xd:
        return " ".join("🔴" if str(d).lower() == "do" else "⚪" for d in dice[:4])
    if len(dice) != 3:
        return "—"
    icons = " ".join(DICE_ICONS.get(int(d), str(d)) for d in dice)
    return f"{icons} ({'-'.join(str(int(d)) for d in dice)})"


def road_strip(road: list[str], count: int = 10, is_xd: bool = False) -> str:
    if not road:
        return "<i>Đang nạp...</i>"
    if is_xd:
        return "".join("🟢" if x == config.XD_CHAN else "🟠" for x in road[-count:])
    return "".join("🔴" if x == config.TAI else "🔵" for x in road[-count:])


def legs_summary(legs: list[dict[str, Any]] | None) -> str:
    if not legs:
        return ""
    parts = []
    for leg in legs:
        if leg.get("role") == "main":
            continue
        lbl = config.XD_LABELS.get(str(leg.get("type")), str(leg.get("type")))
        parts.append(f"{lbl} {fmt_short(leg.get('amount', 0))}")
    return " • ".join(parts)


def ts_vn(epoch: float | None = None) -> str:
    dt = datetime.fromtimestamp(epoch if epoch is not None else time.time(), tz=config.VN_TZ)
    return dt.strftime("%H:%M:%S")


def btn(
    text: str,
    callback_data: str | None = None,
    *,
    style: str | None = None,
    copy_text: str | None = None,
    url: str | None = None,
) -> dict[str, Any]:
    b: dict[str, Any] = {"text": str(text)}
    if style in (BLUE, GREEN, RED):
        b["style"] = style
    if copy_text is not None:
        b["copy_text"] = {"text": str(copy_text)[:256]}
    elif url:
        b["url"] = str(url)
    elif callback_data is not None:
        if len(callback_data.encode("utf-8")) > 64:
            raise ValueError(f"callback_data vượt 64 bytes: {callback_data}")
        b["callback_data"] = callback_data
    return b


def markup(rows: list[list[dict[str, Any]]]) -> dict[str, Any]:
    return {"inline_keyboard": [r for r in rows if r]}


def strip_button_styles(reply_markup: dict[str, Any] | None) -> dict[str, Any] | None:
    if not reply_markup or "inline_keyboard" not in reply_markup:
        return reply_markup
    clean_rows = []
    for row in reply_markup["inline_keyboard"]:
        new_row = [{k: v for k, v in b.items() if k not in ("style", "icon_custom_emoji_id")} for b in row]
        clean_rows.append(new_row)
    return {"inline_keyboard": clean_rows}


def _tg_profile_block(tg_info: dict[str, Any] | None) -> str:
    if not tg_info:
        return ""
    name = esc(tg_info.get("name") or "bạn")
    tid = esc(tg_info.get("id") or "—")
    uname_raw = str(tg_info.get("username") or "").strip().lstrip("@")
    uname = f"@{esc(uname_raw)}" if uname_raw else "<i>Chưa đặt</i>"
    vip_badge = " · 👑 <b>ADMIN</b>" if tg_info.get("is_admin") else " · 🆓 <b>FREE</b>"
    return (
        f"👤 <b>Xin chào, {name}!</b>{vip_badge}\n"
        f"🆔 <i>ID</i> · <code>{tid}</code>\n"
        f"🔒 <i>Nick</i> · {uname}\n"
    )


def render_welcome_logged_out(tg_info: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    prof = _tg_profile_block(tg_info)
    prof_section = f"{prof}\n" if prof else ""
    text = (
        "⭐️ <b>SPIDERMAN AUTO CƯỢC LC79</b>\n"
        "⚡️ <i>UY TÍN - NHANH GỌN - KIẾM LÃI</i>\n\n"
        f"{prof_section}"
        "<blockquote>"
        "Hỗ trợ full 3 bàn <b>TX MD5</b>, <b>TX Thường</b>, <b>Xóc Đĩa</b>. "
        "Đăng nhập xong bật bàn là tự đi lệnh, nạp QR và rút bank trực tiếp."
        "</blockquote>\n"
        "<i>Thông tin của bạn luôn được giữ riêng tư · Hỗ trợ:</i> <b>@saiginh200</b>"
    )
    rows = [
        [btn("🔐 ĐĂNG NHẬP", "auth:login", style=BLUE), btn("📖 HDSD", "menu:help", style=GREEN)],
        [btn("🔮 Xổ số", "xs:mb", style=BLUE), btn("🛠 Tiện ích", "ut:hub", style=GREEN)],
        [btn("⭐ Feedback", "fb:start", style=BLUE)],
    ]
    if config.SUNWIN_BOT_USERNAME:
        rows.append([btn("🌞 spiderman auto cược SunWin", url=f"https://t.me/{config.SUNWIN_BOT_USERNAME}", style=BLUE)])
    kb = markup(rows)
    return text, kb


def render_home(user_ctx: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    nick = esc(user_ctx.get("nickname") or user_ctx.get("username") or "—")
    bal = fmt(user_ctx.get("balance") or 0)
    profit = int(user_ctx.get("session_profit") or 0)

    t_md5 = user_ctx["tables"]["md5"]
    t_tx = user_ctx["tables"]["tx"]
    t_xd = user_ctx["tables"]["xd"]
    active_lbl = []
    if t_tx["auto"]:
        active_lbl.append("TX")
    if t_md5["auto"]:
        active_lbl.append("MD5")
    if t_xd["auto"]:
        active_lbl.append("Xóc Đĩa")
    active_any = bool(active_lbl)
    if not active_any:
        auto_txt = "⚪ Đang tắt"
    elif len(active_lbl) == 1:
        auto_txt = f"🟢 Đang bật bàn {active_lbl[0]}"
    elif len(active_lbl) == 2:
        auto_txt = f"🟢 Đang bật 2 bàn ({', '.join(active_lbl)})"
    else:
        auto_txt = f"🟢 Đang bật cả 3 bàn ({', '.join(active_lbl)})"

    ref_st = t_tx if t_tx["auto"] else (t_md5 if t_md5["auto"] else (t_xd if t_xd["auto"] else t_tx))
    pm_norm = config.normalize_play_mode(ref_st.get("play_mode"))
    pm_lbl = config.PLAY_MODES[pm_norm]["label"]
    base_bet = int(ref_st.get("base_bet") or config.DEFAULT_BASE_BET)
    tp_val = int(ref_st.get("stop_win") or 0)
    sl_val = int(ref_st.get("stop_loss") or 0)
    tp_txt = f"<code>{fmt(tp_val)} VNĐ</code>" if tp_val > 0 else "<i>Chưa đặt</i>"
    sl_txt = f"<code>{fmt(sl_val)} VNĐ</code>" if sl_val > 0 else "<i>Chưa đặt</i>"
    pnl_sign = "+" if profit > 0 else ""
    pnl_txt = f"{pnl_sign}{fmt(profit)} VNĐ"

    bet_line = (
        f"<b>{fmt(base_bet)} VNĐ</b> <i>(AI tự điều vốn)</i>"
        if pm_norm == "ai"
        else f"<b>{fmt(base_bet)} VNĐ</b>"
    )
    role_tag = " · 👑 <b>ADMIN</b>" if user_ctx.get("is_admin") else ""

    text = (
        f"✅ <b>SPIDERMAN AUTO CƯỢC LC79</b>{role_tag}\n\n"
        f"👤 <b>{nick}</b>\n"
        f"🎯 <b>Trạng thái auto cược:</b> {auto_txt}\n"
        f"🤖 <b>Chế độ cược:</b> {pm_lbl}\n"
        f"💵 <b>Mức cược gốc:</b> {bet_line}\n"
        f"💰 <b>Số dư LC79:</b> <code>{bal} VNĐ</code>\n"
        f"📈 <b>Lãi/lỗ ước tính:</b> <code>{pnl_txt}</code>\n"
        f"🏆 <b>Mục tiêu chốt lãi:</b> {tp_txt}\n"
        f"🛡 <b>Giới hạn dừng lỗ:</b> {sl_txt}\n\n"
        "<i>Gõ nhanh: <code>t 1k md5</code> · <code>x 5k tx</code> · <code>c 2k xd</code> · <code>tx on/off</code> · <code>stop</code></i>"
    )

    kb = markup([
        [
            btn(("🟢 " if t_tx["auto"] else "⚪ ") + "TX", "auto:toggle:tx", style=GREEN if t_tx["auto"] else None),
            btn(("🟢 " if t_md5["auto"] else "⚪ ") + "MD5", "auto:toggle:md5", style=GREEN if t_md5["auto"] else None),
        ],
        [
            btn(("🟢 " if t_xd["auto"] else "⚪ ") + "Xóc Đĩa", "auto:toggle:xd", style=GREEN if t_xd["auto"] else None),
        ],
        [
            btn("⏹ DỪNG HẾT", "auto:stop:all", style=RED) if active_any else btn("▶️ BẬT HẾT", "auto:start:all", style=GREEN),
            btn("⚙️ CÀI ĐẶT", "cfg:menu:tx", style=BLUE),
        ],
        [
            btn("💳 NẠP TIỀN", "wallet:deposit", style=GREEN),
            btn("💸 RÚT TIỀN", "wallet:withdraw", style=RED),
        ],
        [
            btn("📊 THỐNG KÊ", "stats:view:all", style=BLUE),
            btn("🚪 THOÁT", "auth:logout_confirm", style=RED),
        ],
        [btn("🛠 Tiện ích", "ut:hub", style=GREEN), btn("⭐ Feedback", "fb:start", style=BLUE)],
        [btn("🌞 spiderman auto cược SunWin", url=f"https://t.me/{config.SUNWIN_BOT_USERNAME}", style=BLUE)]
        if config.SUNWIN_BOT_USERNAME else [],
        [btn("👑 BẢNG ADMIN", "admin:panel", style=BLUE)]
        if user_ctx.get("is_admin") else [],
    ])
    return text, kb

def render_live_card(
    table_key: str,
    st: dict[str, Any],
    card: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    cfg = config.TABLES[table_key]
    is_xd = cfg["kind"] == "xd"
    tbl_icon = "🎪" if is_xd else "🎲"
    tbl_tag = "#XD" if is_xd else ("#MD5" if cfg.get("has_md5") else "#TX")
    sid = str(card.get("sid") or st.get("session_id") or "?").strip()
    sid_tag = f"#p{esc(sid)}" if sid.replace("-", "").isalnum() else f"#{esc(sid)}"

    phase = str(card.get("phase") or "BETTING").upper()
    pred = card.get("pred")
    p_side = float(card.get("p_side") or 0.5)
    bet_amt = int(card.get("bet") or 0)
    placed = bool(card.get("placed"))
    tick = card.get("tick")
    md5_before = str(card.get("md5_before") or "")
    md5_raw = str(card.get("md5_raw") or "")
    md5_match = card.get("md5_match")
    status_note = str(card.get("status_note") or "")
    lot_txt = legs_summary(card.get("legs")) if is_xd else ""
    pm_now = config.normalize_play_mode(st.get("play_mode"))
    m_short = config.PLAY_MODES[pm_now]["short"]
    road = road_strip(st["engine"].road(), 10, is_xd=is_xd)
    bal = fmt(st.get("balance") or 0)
    pnl = signed((st.get("balance") or 0) - (st.get("initial_balance") or st.get("balance") or 0))
    wl = f"{st['total_win']}W-{st['total_lose']}L"
    sig_lbl, sig_bar = signal_strength(p_side)

    header = f"{tbl_icon} <b>{cfg['label']}</b>  ·  {tbl_tag} {sid_tag}"

    if phase == "SETTLED":
        actual = card.get("actual")
        total_pt = card.get("total")
        pred_ok = card.get("pred_ok")
        delta = card.get("delta")
        raw_dice = card.get("dice") or []

        if placed and pred_ok is True:
            head_status = f"✅ <b>HÚP {signed(delta)}</b>"
            quote = "<blockquote>✨ Đọc cầu chuẩn nét — chốt lời gọn gàng!</blockquote>"
        elif placed and pred_ok is False:
            head_status = f"❌ <b>GÃY {signed(delta)}</b>"
            quote = "<blockquote>🛡 Lệch một nhịp — giữ kỷ luật, bám phiên tiếp!</blockquote>"
        elif pred_ok is True:
            head_status = "✅ <b>DỰ ĐOÁN ĐÚNG</b>"
            quote = "<blockquote>👀 Bắt nhịp quá chuẩn ở phiên xem cầu!</blockquote>"
        elif pred_ok is False:
            head_status = "❌ <b>DỰ ĐOÁN SAI</b>"
            quote = "<blockquote>👀 Nhịp này hơi lệch — theo dõi tiếp phiên sau.</blockquote>"
        else:
            head_status = "⚪ <b>KẾT THÚC PHIÊN</b>"
            quote = "<blockquote>ℹ️ Phiên đã khép lại, sẵn sàng sang phiên mới.</blockquote>"

        verdict_icon = "✅ ĐÚNG" if pred_ok is True else ("❌ SAI" if pred_ok is False else "⚪ —")

        lines = [header, head_status, quote]
        if is_xd:
            reds = sum(1 for d in raw_dice[:4] if str(d).lower() in ("do", "red", "1", "r"))
            whites = max(0, min(4, len(raw_dice[:4])) - reds) if raw_dice else 0
            xd_desc = f"{reds} ĐỎ {whites} TRẮNG" if raw_dice else "—"
            lines.append(f"<b>Kết quả:</b> {dice_row(raw_dice, is_xd=True)}  <i>({xd_desc})</i>")
            lines.append(f"<b>Chẵn / Lẻ:</b> <i>Đoán</i> {side_badge(pred)} · <i>Ra</i> {side_badge(actual)} → <b>{verdict_icon}</b>")

            legs_list = card.get("legs") or []
            lot_legs = [lg for lg in legs_list if lg.get("role") != "main"]
            if lot_legs:
                lines.append("<b>Lót kèm:</b>")
                for lg in lot_legs:
                    lt = str(lg.get("type") or "").upper()
                    la = int(lg.get("amount") or 0)
                    lbl, hit = lt, False
                    if ("3" in lt and ("DO" in lt or "RED" in lt or "THREE_RED" in lt)) or lt == "ODD_THREE_RED":
                        lbl, hit = "Lót 3 Đỏ", (reds == 3)
                    elif ("3" in lt and ("TRANG" in lt or "WHITE" in lt or "THREE_WHITE" in lt)) or lt == "ODD_THREE_WHITE":
                        lbl, hit = "Lót 3 Trắng", (reds == 1)
                    elif "4" in lt and ("DO" in lt or "RED" in lt or "FOUR_RED" in lt):
                        lbl, hit = "Lót Tứ Đỏ", (reds == 4)
                    elif "4" in lt and ("TRANG" in lt or "WHITE" in lt or "FOUR_WHITE" in lt):
                        lbl, hit = "Lót Tứ Trắng", (reds == 0)
                    l_icon = "✅ TRÚNG" if hit else "❌ TRƯỢT"
                    lines.append(f"  └ <i>{lbl}</i> (<code>{fmt(la)}đ</code>) → <b>{l_icon}</b>")
            elif lot_txt:
                lines.append(f"<b>Lót kèm:</b> <i>{esc(lot_txt)}</i>")
        else:
            if len(raw_dice) == 3:
                d_icons = " ".join(DICE_ICONS.get(int(d), str(d)) for d in raw_dice)
                d_sum = " + ".join(str(int(d)) for d in raw_dice)
                pt_val = total_pt or sum(int(d) for d in raw_dice)
                dice_line = f"{d_icons}  <i>({d_sum} = <b>{pt_val} điểm</b>)</i>"
            else:
                dice_line = dice_row(raw_dice, is_xd=False)
            lines.append(f"<b>Xúc xắc:</b> {dice_line}")
            lines.append(f"<b>Kết quả:</b> {side_badge(actual)}  ·  <i>Đoán:</i> {side_badge(pred)} → <b>{verdict_icon}</b>")

        if placed and bet_amt:
            lines.append(f"<b>Tiền vào:</b> <code>{fmt(bet_amt)} VNĐ</code>  ·  <b>Lãi/Lỗ:</b> <code>{signed(delta)}</code>")
        if cfg["has_md5"] and md5_raw:
            if md5_match is False:
                lines.append("<i>MD5:</i> ⚠️ <b>Lệch so với trước phiên</b>")
            elif md5_match is True:
                lines.append(f"<i>MD5:</i> <code>{esc(md5_before[:12])}…</code> · ✅ <i>Khớp</i>")
            else:
                lines.append(f"<i>MD5:</i> <code>{esc(md5_before[:12])}…</code>")

    elif phase in ("REFUNDING", "SHOW_RESULT"):
        lines = [
            header,
            "⏳ <b>Đang mở bát...</b>",
            "<blockquote>✨ Chờ chút nhé — kết quả sẽ hiện ngay sau vài giây.</blockquote>",
            f"<b>Cửa dự đoán:</b> {side_badge(pred)}",
        ]
        if placed and bet_amt:
            lines.append(f"<b>Tiền đã vào:</b> <code>{fmt(bet_amt)} VNĐ</code>")
        if lot_txt:
            lines.append(f"<b>Lót kèm:</b> <i>{esc(lot_txt)}</i>")
        if cfg["has_md5"] and md5_before:
            lines.append(f"<i>MD5:</i> <code>{esc(md5_before[:14])}…</code>")

    else:
        bet_rem = card.get("bet_remaining")
        if bet_rem is not None and not is_xd:
            t_txt = f"<code>cược còn {bet_rem}s</code>"
        elif tick is not None:
            t_txt = f"<code>{tick}s</code>"
        else:
            t_txt = "<i>LIVE</i>"
        if placed:
            tag = "🟢 <b>ĐÃ VÀO LỆNH</b>"
            quote = "<blockquote>🎯 Lệnh đã khớp — ngồi yên chờ mở bát!</blockquote>"
        elif st["auto"] and st.get("low_bal_locked"):
            tag = "🟡 <b>CHỈ DỰ ĐOÁN</b>"
            quote = "<blockquote>⚠️ Số dư không đủ — tạm không vào tiền, vẫn bám cầu.</blockquote>"
        elif st["auto"]:
            tag = "🔵 <b>ĐANG AUTO</b>"
            quote = "<blockquote>🎯 Tín hiệu đã lên — giữ đều tay theo kế hoạch.</blockquote>"
        else:
            tag = "⚪ <b>XEM CẦU</b>"
            quote = "<blockquote>👀 Phiên tham khảo — theo dõi nhịp cầu trước khi vào.</blockquote>"

        lines = [
            header,
            f"{tag} · ⏱ {t_txt} · <b>{p_side:.0%}</b> <i>{sig_lbl}</i> <code>{sig_bar}</code>",
            quote,
            f"<b>Cửa dự đoán:</b> {side_badge(pred)}",
        ]
        if bet_amt:
            lines.append(f"<b>Tiền dự kiến:</b> <code>{fmt(bet_amt)} VNĐ</code>")
        if lot_txt:
            lines.append(f"<b>Lót kèm:</b> <i>{esc(lot_txt)}</i>")
        bridge_lbl = esc(card.get("bridge") or getattr(st["engine"], "last_info", {}).get("bridge") or "")
        if bridge_lbl and bridge_lbl != "khởi tạo":
            lines.append(f"<b>Cầu AI:</b> <i>{bridge_lbl}</i>")
        if status_note:
            lines.append(f"<i>{status_note}</i>")
        if cfg["has_md5"] and md5_before:
            lines.append(f"<i>MD5:</i> <code>{esc(md5_before[:14])}…</code>")

    jp_val = int(card.get("jackpot") or st.get("jackpot") or 0)
    if table_key == "tx" and jp_val > 0:
        lines.append(f"🏺 <b>Hũ TxMini:</b> <code>{fmt(jp_val)} VNĐ</code>")
    lines.append(f"\n📊 <i>Cầu gần đây:</i> {road}")
    lines.append(f"💰 <b>Số dư:</b> <code>{bal} VNĐ</code> · <i>{pnl} · {wl} · {m_short}</i>")

    return "\n".join(lines), None

def render_deposit_menu(balance: int) -> tuple[str, dict[str, Any]]:
    text = (
        "◈ <b>NẠP TIỀN QR</b>\n\n"
                f"💰 Số dư hiện tại: <b><code>{fmt(balance)}đ</code></b>\n"
        "<i>Chọn mệnh giá (tối thiểu 10.000đ)</i>"
    )
    kb = markup([
        [
            btn("50.000đ", "dep:amt:50000", style=GREEN),
            btn("100.000đ", "dep:amt:100000", style=GREEN),
            btn("200.000đ", "dep:amt:200000", style=GREEN),
        ],
        [
            btn("500.000đ", "dep:amt:500000", style=BLUE),
            btn("1.000.000đ", "dep:amt:1000000", style=BLUE),
            btn("2.000.000đ", "dep:amt:2000000", style=BLUE),
        ],
        [
            btn("✏️ Nhập số khác", "dep:custom", style=BLUE),
            btn("🏠 Menu", "menu:home", style=RED),
        ],
    ])
    return text, kb


def render_deposit_qr_caption(deposit: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    amount = int(deposit.get("amount") or 0)
    bank = str(deposit.get("bank") or "NGÂN HÀNG").upper()
    acc_name = str(deposit.get("account_name") or "—")
    acc_num = str(deposit.get("account_number") or "").strip()
    is_masked = (not acc_num) or set(acc_num) == {"*"}
    memo = str(deposit.get("message") or "").strip()
    pay_url = str(deposit.get("url") or "").strip()
    exp_ts = float(deposit.get("created_at") or time.time()) + int(deposit.get("expired") or 300)
    exp_str = datetime.fromtimestamp(exp_ts, tz=config.VN_TZ).strftime("%H:%M:%S")

    lines = [
        f"<b>💳 NẠP <code>{fmt(amount)}đ</code> • {esc(bank)}</b>",
        f"👤 <b>{esc(acc_name)}</b>",
    ]
    if not is_masked:
        lines.append(f"🔢 STK: <code>{esc(acc_num)}</code>")
    lines.append(f"📝 ND CK: <code>{esc(memo or '—')}</code> <i>(bắt buộc đúng)</i>")
    lines.append(f"⏳ Hết hạn: <code>{exp_str}</code> (VN)")

    rows: list[list[dict[str, Any]]] = []
    copy_row = []
    if not is_masked:
        copy_row.append(btn("📋 Copy STK", copy_text=acc_num, style=BLUE))
    if memo:
        copy_row.append(btn("📋 Copy ND", copy_text=memo, style=GREEN))
    if copy_row:
        rows.append(copy_row)
    rows.append([btn(f"📋 Copy tiền ({fmt(amount)})", copy_text=str(amount), style=BLUE)])
    if pay_url.startswith("https://"):
        rows.append([btn("🌐 Mở cổng TT", url=pay_url, style=GREEN)])
    rows.append([
        btn("💰 Check số dư", "wallet:balance", style=GREEN),
        btn("🏠 Menu", "menu:home", style=RED),
    ])
    return "\n".join(lines), markup(rows)


def render_withdraw_menu(
    balance: int,
    banks: list[dict[str, Any]],
    cfg_w: dict[str, Any],
    history: list[dict[str, Any]],
) -> tuple[str, dict[str, Any]]:
    minimum = int(cfg_w.get("minimum") or config.MIN_WITHDRAW_BANK)
    maximum = int(cfg_w.get("maximum") or config.MAX_WITHDRAW_BANK)
    lines = [
        "<b>💸 RÚT TIỀN NGÂN HÀNG</b>",
        f"💰 <b>Số dư:</b> <b><code>{fmt(balance)}đ</code></b>",
    ]
    if banks:
        b0 = banks[0]
        tail = b0["accountNumber"][-4:]
        lines.append(
            f"🏦 <b>{esc(b0['bankCode'])}</b> • <code>****{esc(tail)}</code> • <b>{esc(b0['accountName'])}</b>"
        )
    else:
        lines.append("⚠️ Chưa tìm thấy ví ngân hàng trong <code>wallet-used</code>.")
    lines.append(f"ℹ️ Hạn mức: <code>{fmt(minimum)}đ</code> – <code>{fmt(maximum)}đ</code> <i>(rút số lẻ OK)</i>")

    if history:
        lines.append("")
        for r in history[:3]:
            st_icon = "🟢" if "thành" in r["status"].lower() or "success" in r["status"].lower() else "🟡"
            lines.append(f"{st_icon} <code>{fmt(r['amount'])}đ</code> • {esc(r['status'])}")

    rows: list[list[dict[str, Any]]] = []
    if banks:
        rows.append([
            btn("200K", "wd:amt:200000", style=BLUE),
            btn("500K", "wd:amt:500000", style=BLUE),
            btn("1M", "wd:amt:1000000", style=BLUE),
        ])
        rows.append([btn("✏️ Nhập số tiền (cả số lẻ)", "wd:custom", style=RED)])
    rows.append([
        btn("🔄 Tải lại", "wallet:withdraw", style=BLUE),
        btn("🏠 Menu", "menu:home", style=RED),
    ])
    return "\n".join(lines), markup(rows)


def render_settings(table_key: str, st: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if table_key not in ("md5", "tx", "xd"):
        table_key = "tx"
    tcfg = config.TABLES[table_key]
    pm = config.normalize_play_mode(st.get("play_mode"))
    pm_info = config.PLAY_MODES[pm]
    base_bet = int(st.get("base_bet") or config.DEFAULT_BASE_BET)

    lines = [
        f"◈ <b>CÀI ĐẶT</b> · <b>{tcfg['label']}</b>\n",
        f"• <b>Chế độ:</b> <b>{pm_info['label']}</b>",
    ]
    if pm == "ai":
        lines.append(f"• <i>AI tự tính và đi vốn thông minh theo cầu (gốc tham chiếu <code>{fmt(base_bet)} VNĐ</code>).</i>")
    else:
        lines.append(f"• <b>Mức cược gốc (đánh đều):</b> <code>{fmt(base_bet)} VNĐ</code>")
    if tcfg["kind"] == "xd":
        lines.append("• <i>Lót 3T/3Đ &amp; Lót Tứ mặc định luôn bật.</i>")
    sl_txt = f"<code>{fmt(st['stop_loss'])} VNĐ</code>" if st["stop_loss"] else "<i>Tắt</i>"
    tp_txt = f"<code>{fmt(st['stop_win'])} VNĐ</code>" if st["stop_win"] else "<i>Tắt</i>"
    lines.append(f"• <b>Dừng lỗ:</b> {sl_txt}")
    lines.append(f"• <b>Chốt lãi:</b> {tp_txt}")
    aw_on = bool(st.get("auto_withdraw", False)) and int(st.get("stop_win") or 0) >= 200_000
    aw_note = "BẬT (rút hết khi chốt lãi)" if aw_on else ("TẮT" if int(st.get("stop_win") or 0) >= 200_000 else "Khóa (cần Chốt lãi ≥ 200k + bank)")
    lines.append(f"• <b>Tự rút khi chốt lãi:</b> <b>{aw_note}</b>")

    rows: list[list[dict[str, Any]]] = [
        [
            btn("🎲 TX", "cfg:menu:tx", style=BLUE if table_key == "tx" else None),
            btn("🔐 MD5", "cfg:menu:md5", style=BLUE if table_key == "md5" else None),
        ],
        [
            btn("🎪 Xóc Đĩa", "cfg:menu:xd", style=BLUE if table_key == "xd" else None),
        ],
        [
            btn("🤖 Thông minh theo cầu AI (khuyên dùng)", f"cfg:pm:{table_key}:ai", style=GREEN if pm == "ai" else None),
        ],
        [
            btn("⚖️ Cược đều theo mức đã cài", f"cfg:pm:{table_key}:flat", style=BLUE if pm == "flat" else None),
        ],
        [
            btn(f"💵 Mức cược gốc: {fmt(base_bet)} VNĐ", f"cfg:betmenu:{table_key}", style=BLUE),
        ],
        [
            btn("🛑 Dừng lỗ / Chốt lãi", f"cfg:risk:{table_key}", style=RED),
        ],
        [
            btn("💸 Tự rút khi chốt lãi: BẬT" if aw_on else "💸 Tự rút khi chốt lãi: TẮT",
                f"cfg:autowd:{table_key}", style=GREEN if aw_on else None),
        ],
        [
            btn("🔑 Đổi MK", "auth:chpass", style=BLUE),
            btn("📖 HDSD", "menu:help", style=BLUE),
        ],
        [
            btn("⏹ TẮT AUTO BÀN" if st.get("auto") else "▶️ BẬT AUTO BÀN", f"auto:toggle:{table_key}", style=RED if st.get("auto") else GREEN),
            btn("🏠 MENU", "menu:home", style=BLUE),
        ],
    ]
    return "\n".join(lines), markup(rows)

def render_bet_presets(table_key: str, current_bet: int) -> tuple[str, dict[str, Any]]:
    text = (
        f"<b>💵 CHỌN CƯỢC GỐC • {config.TABLES[table_key]['short']}</b>\n"
        f"Hiện tại: <b><code>{fmt(current_bet)}đ</code></b>"
    )
    kb = markup([
        [
            btn("1K", f"cfg:setbet:{table_key}:1000", style=GREEN),
            btn("5K", f"cfg:setbet:{table_key}:5000", style=GREEN),
            btn("10K", f"cfg:setbet:{table_key}:10000", style=GREEN),
        ],
        [
            btn("20K", f"cfg:setbet:{table_key}:20000", style=BLUE),
            btn("50K", f"cfg:setbet:{table_key}:50000", style=BLUE),
            btn("100K", f"cfg:setbet:{table_key}:100000", style=BLUE),
        ],
        [
            btn("500K", f"cfg:setbet:{table_key}:500000", style=RED),
            btn("✏️ Nhập số khác", f"cfg:custombet:{table_key}", style=BLUE),
        ],
        [btn("🔙 Quay lại", f"cfg:menu:{table_key}", style=RED)],
    ])
    return text, kb


def render_stats(
    stats: dict[str, int],
    recent_bets: list[dict[str, Any]],
    scope: str = "all",
) -> tuple[str, dict[str, Any]]:
    scope_lbl = "TẤT CẢ BÀN" if scope == "all" else config.TABLES[scope]["label"]
    placed = int(stats.get("placed_total") or 0)
    wins = int(stats.get("wins") or 0)
    losses = int(stats.get("losses") or 0)
    wr = (wins * 100.0 / (wins + losses)) if (wins + losses) > 0 else 0.0
    total_bet = int(stats.get("total_bet") or 0)
    net_pnl = int(stats.get("net_pnl") or 0)
    md5_bad = int(stats.get("md5_mismatch") or 0)

    lines = [
        f"◈ <b>THỐNG KÊ</b>  ·  <b>{scope_lbl}</b>\n",
        f"• <b>Tổng phiên đã cược:</b> <b>{placed}</b>",
        f"• <b>Thắng / Thua:</b> ✅ <b>{wins}W</b>  /  ❌ <b>{losses}L</b>  (<code>{wr:.1f}%</code>)",
        f"• <b>Tổng tiền cược:</b> <code>{fmt(total_bet)}đ</code>",
        f"• <b>Lãi / Lỗ ròng:</b> <b>{signed(net_pnl)}</b>",
    ]
    if scope in ("all", "md5") and md5_bad > 0:
        lines.append(f"• <b>Cảnh báo lệch MD5:</b> 🟡 <b>{md5_bad} phiên</b>")

    placed_rows = [b for b in recent_bets if b.get("placed")][:8]
    lines.append("")
    lines.append("<b>Phiên gần nhất đã đặt:</b>")
    if not placed_rows:
        lines.append("<i>Chưa có dữ liệu phiên cược nào.</i>")
    else:
        for b in placed_rows:
            tk = b.get("table_key") or "?"
            t_short = config.TABLES.get(tk, {}).get("short", str(tk).upper())
            sid = esc(b.get("sid") or "?")
            ok = b.get("pred_ok")
            icon = "✅" if ok is True else ("❌" if ok is False else "⚪")
            d_txt = signed(b.get("delta")) if b.get("delta") is not None else "—"
            warn = " 🟡" if b.get("md5_match") is False else ""
            lines.append(f"{icon} <b>{t_short}</b> <code>#{sid}</code> • {fmt_short(b.get('bet_amount') or 0)} • {d_txt}{warn}")

    kb = markup([
        [
            btn("Tất cả", "stats:view:all", style=GREEN if scope == "all" else None),
            btn("MD5", "stats:view:md5", style=BLUE if scope == "md5" else None),
            btn("TX", "stats:view:tx", style=BLUE if scope == "tx" else None),
            btn("XĐ", "stats:view:xd", style=BLUE if scope == "xd" else None),
        ],
        [
            btn("🔄 Làm mới", f"stats:view:{scope}", style=GREEN),
            btn("🏠 Menu", "menu:home", style=RED),
        ],
    ])
    return "\n".join(lines), kb


def render_help() -> tuple[str, dict[str, Any]]:
    text = (
        "<b>📖 HDSD & LỆNH</b>\n\n"
        "• <code>/start</code> — Mở menu\n"
        "• <code>/login</code> — Đăng nhập LC79\n"
        "• <code>/md5</code> • <code>/tx</code> • <code>/xd</code> — Vào bàn\n"
        "• <code>/nap</code> • <code>/rut</code> — Nạp QR / Rút tiền (rút lẻ được)\n"
        "• <code>/stats</code> — Thống kê thắng/thua\n"
        "• <code>/stop</code> — Dừng Auto (thêm <code>md5/tx/xd</code> để dừng 1 bàn)\n\n"
        "<b>Lưu ý nhanh:</b>\n"
        "• Vào <b>Cài đặt</b> chọn mode <i>Thông minh theo cầu AI / Cược đều theo mức đã cài</i> và cài <b>Dừng lỗ / Chốt lãi</b> (vd: <code>200k 500k</code>).\n"
        "• Đặt TP ≥ <b>200.000 VNĐ</b> và đã có bank liên kết thì bật được <b>Auto Rút TP</b>.\n• <b>🛠 Tiện ích:</b> có tính năng <b>auto nhập code game LC79</b>, phí chỉ <b>5.555 VNĐ/ngày</b> — ai mua bấm thẳng vào mục <b>Tiện ích</b>.\n\n"
        "<blockquote>Cam kết không thu thập hay chia sẻ thông tin tài khoản, mật khẩu, số dư hay token cho bất kỳ ai.</blockquote>\n"
        "Admin: <b>@saiginh200</b>"
    )
    kb = markup([[btn("🏠 Menu", "menu:home", style=GREEN)]])
    return text, kb


def render_admin_panel(stats: dict[str, Any], *, is_sunwin: bool = False) -> tuple[str, dict[str, Any]]:
    up = int(stats.get("uptime_sec") or 0)
    h, rem = divmod(up, 3600)
    m, s = divmod(rem, 60)
    uptime_str = f"{h}h {m}m {s}s" if h else f"{m}m {s}s"

    lc = stats.get("lc79") or {}
    sw = stats.get("sunwin") or {}
    sw_status = "🟢 Online" if sw.get("enabled") else "⚪ Tắt"
    total_w = int(lc.get("wins") or 0) + int(sw.get("wins") or 0)
    total_l = int(lc.get("losses") or 0) + int(sw.get("losses") or 0)
    tot_rounds = total_w + total_l
    tot_wr_val = (total_w / tot_rounds) if tot_rounds else 0.0
    tot_wr = f"{(tot_wr_val * 100):.1f}%" if tot_rounds else "—"
    filled = int(round(tot_wr_val * 5)) if tot_rounds else 0
    wr_bar = ("▰" * filled) + ("▱" * (5 - filled))

    lc_rounds = int(lc.get("wins") or 0) + int(lc.get("losses") or 0)
    lc_wr = f"{(int(lc.get('wins') or 0) / lc_rounds * 100):.1f}%" if lc_rounds else "—"
    sw_rounds = int(sw.get("wins") or 0) + int(sw.get("losses") or 0)
    sw_wr = f"{(int(sw.get('wins') or 0) / sw_rounds * 100):.1f}%" if sw_rounds else "—"

    lc_name = f"@{esc(lc['username'])}" if lc.get("username") else "<i>chưa rõ</i>"
    sw_name = f"@{esc(sw['username'])}" if sw.get("username") else "<i>chưa rõ</i>"

    text = (
        "👑 <b>BẢNG ĐIỀU KHIỂN ADMIN</b>\n"
        f"⏱ Uptime: <code>{uptime_str}</code>  ·  🆓 <i>Mở FREE toàn bộ</i>\n\n"
        "<b>⭐️ SPIDERMAN AUTO CƯỢC LC79</b> (🟢 Online)\n"
        f"• Bot: {lc_name}\n"
        f"• User: <b>{int(lc.get('known_users') or 0)}</b> tổng  |  <b>{int(lc.get('logged_in') or 0)}</b> đã login  |  <b>{int(lc.get('auto_active') or 0)}</b> đang auto\n"
        f"• W/L: <b>{int(lc.get('wins') or 0)}W-{int(lc.get('losses') or 0)}L</b> ({lc_wr})  |  PnL: <b>{signed(lc.get('pnl') or 0)}</b>\n"
        f"• Tổng số dư: <code>{fmt(lc.get('balance') or 0)}đ</code>\n\n"
        f"<b>🌞 SPIDERMAN AUTO CƯỢC SUNWIN</b> ({sw_status})\n"
        f"• Bot: {sw_name}\n"
        f"• User: <b>{int(sw.get('known_users') or 0)}</b> tổng  |  <b>{int(sw.get('logged_in') or 0)}</b> đã login  |  <b>{int(sw.get('auto_active') or 0)}</b> đang auto\n"
        f"• WS: <b>{int(sw.get('ws_connected') or 0)}</b> nối  |  W/L: <b>{int(sw.get('wins') or 0)}W-{int(sw.get('losses') or 0)}L</b> ({sw_wr})\n"
        f"• PnL: <b>{signed(sw.get('pnl') or 0)}</b>  |  Số dư: <code>{fmt(sw.get('balance') or 0)}đ</code>\n\n"
        f"📊 <b>TỔNG HỆ THỐNG</b>  <code>{wr_bar}</code>\n• <b>{total_w}W-{total_l}L</b> ({tot_wr})  ·  PnL: <b>{signed(int(lc.get('pnl') or 0) + int(sw.get('pnl') or 0))}</b>  ·  Số dư: <code>{fmt(int(lc.get('balance') or 0) + int(sw.get('balance') or 0))}đ</code>"
    )
    prefix = "sw:admin" if is_sunwin else "admin"
    home_cb = "sw:home" if is_sunwin else "menu:home"
    kb = markup([
        [
            btn("🔄 Làm mới", f"{prefix}:panel", style=BLUE),
            btn("👥 DS User", f"{prefix}:users", style=GREEN),
        ],
        [
            btn("📥 Xuất DS User", f"{prefix}:export", style=BLUE),
            btn("⏹ Dừng Auto tất cả", f"{prefix}:stop_all", style=RED),
        ],
        [btn("📢 Thông báo tất cả User", f"{prefix}:broadcast", style=GREEN)] if not is_sunwin else [],
        [
            btn("📤 Sao lưu", f"{prefix}:backup", style=BLUE),
            btn("📥 Khôi phục", f"{prefix}:restore", style=GREEN),
        ] if not is_sunwin else [],
        [btn("🌐 Sao chép Web", f"{prefix}:webclone", style=BLUE)] if not is_sunwin else [],
        [
            btn("🏠 Về Menu", home_cb),
        ],
    ])
    return text, kb


def render_admin_users(rows: list[dict[str, Any]], *, is_sunwin: bool = False) -> tuple[str, dict[str, Any]]:
    if not rows:
        body = "<i>Chưa có người dùng nào đang hoạt động.</i>"
    else:
        lines = []
        for r in rows[:25]:
            tag = "🟢" if r.get("auto") else ("🟡" if r.get("logged_in") else "⚪")
            bot_lbl = r.get("bot", "LC79")
            uname = f"@{esc(r['tg_username'])}" if r.get("tg_username") else esc(r.get("tg_name") or "User")
            wl = f"{int(r.get('wins') or 0)}W-{int(r.get('losses') or 0)}L"
            bal = fmt_short(r.get("balance") or 0)
            lines.append(f"{tag} <b>[{bot_lbl}]</b> {uname} (<code>{r['tg_id']}</code>) · {bal} · {wl} · {signed(r.get('pnl') or 0)}")
        body = "\n".join(lines)
        if len(rows) > 25:
            body += f"\n<i>...và {len(rows) - 25} phiên khác</i>"
    text = f"👥 <b>DANH SÁCH USER HOẠT ĐỘNG</b>\n\n{body}"
    prefix = "sw:admin" if is_sunwin else "admin"
    kb = markup([
        [btn("🔄 Làm mới", f"{prefix}:users", style=BLUE), btn("⬅️ Bảng Admin", f"{prefix}:panel", style=GREEN)],
    ])
    return text, kb
