import asyncio
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

from bot.auth import get_user_id, get_user_role, require_role
from bot.chat import reply
from db.finance_settings import (
    add_book,
    add_category,
    delete_book,
    delete_category,
    ensure_default_settings,
    get_settings,
    LOCKED_EXPENSE_CATEGORY,
    rename_book,
    rename_category,
    set_ask_book,
    set_default_book,
)
from db.transactions import (
    delete_transaction,
    summarize_transactions,
    update_transaction,
)

from tools.email_finance import continue_action, format_final, format_progress, scan_email_finance
from tools.finance import commit_pending, format_tx, take_pending

log = logging.getLogger(__name__)
_WIB = ZoneInfo("Asia/Jakarta")
_PENDING_TTL = 30 * 60

_LIMITS_TEXT = (
    "ℹ️ Batasan Fitur Keuangan\n"
    "1. Bukan software akuntansi/POS: hanya catat arus kas & rekap per kategori, bukan stok barang atau faktur pajak.\n"
    "2. Kategori & buku kas terkunci: transaksi wajib masuk ke daftar aktif agar rekap konsisten.\n"
    "3. Foto struk & voice note bisa meleset: cek balasan bot, lalu koreksi jika ada salah baca.\n"
    "4. Baca email otomatis butuh /login Google & /jadwal aktif.\n"
    "5. Menu /keuangan memakai 0 token AI; chat, foto struk, & baca email memakai kuota harian."
)


def _rp(amount: int) -> str:
    return f"Rp{amount:,}".replace(",", ".")


def _label(key: str) -> str:
    return key.replace("_", " ").title()


def _chunk_buttons(buttons: list[InlineKeyboardButton], size: int = 2) -> list[list[InlineKeyboardButton]]:
    return [buttons[i:i + size] for i in range(0, len(buttons), size)]


def onboarding_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚡ Pakai Pengaturan Standar", callback_data="fin:onboard_default")],
        [InlineKeyboardButton("🛠 Atur Buku & Kategori", callback_data="fin:onboard_custom")],
    ])


def _panel_text(settings: dict) -> str:
    default_book = settings["default_book"]
    books = ", ".join(
        f"{_label(b)} (utama)" if b == default_book else _label(b)
        for b in settings["books"]
    )
    inc = ", ".join(_label(c) for c in settings["categories"].get("income", []))
    exp = ", ".join(_label(c) for c in settings["categories"].get("expense", []))
    lines = [
        "⚙️ Pengaturan Keuangan",
        f"• Buku Kas: {books}",
        f"• Pemasukan: {inc}",
        f"• Pengeluaran: {exp}",
    ]
    if len(settings["books"]) > 1:
        ask = "ON" if settings.get("ask_book_on_ambiguous") else "OFF"
        lines.append(f"• Tanya Buku Saat Ambigu: {ask}")
    lines.append("\nPilih yang ingin diubah, atau selesai:")
    return "\n".join(lines)


def _panel_keyboard(settings: dict) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("➕ Tambah Buku", callback_data="fin:add_book"),
            InlineKeyboardButton("➕ Tambah Kategori", callback_data="fin:add_cat"),
        ],
        [
            InlineKeyboardButton("🗑 Hapus / Rename", callback_data="fin:manage"),
            InlineKeyboardButton("✅ Selesai & Mulai Catat", callback_data="fin:done"),
        ],
    ]
    if len(settings["books"]) > 1:
        ask = settings.get("ask_book_on_ambiguous", False)
        rows.insert(1, [
            InlineKeyboardButton(
                f"🔔 Tanya Buku: {'ON' if ask else 'OFF'}",
                callback_data=f"fin:ask_book:{0 if ask else 1}",
            )
        ])
    return InlineKeyboardMarkup(rows)


def _summary_text(user_id: str, period: str = "month") -> str:
    settings = ensure_default_settings(user_id)
    now = datetime.now(_WIB)
    if period == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        title = f"Hari Ini ({now:%d/%m/%Y})"
    else:
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        title = f"Bulan Ini ({now:%m/%Y})"

    lines = [f"📊 Rekap Keuangan — {title}"]
    for book in settings["books"]:
        s = summarize_transactions(user_id, book=book, start=start, end=end)
        lines += [
            f"\n📒 {_label(book)}",
            f"• Pemasukan: {_rp(s['total_income'])}",
            f"• Pengeluaran: {_rp(s['total_expense'])}",
            f"• Saldo: {_rp(s['balance'])}",
        ]
        exp_cats = s["by_category"].get("expense", {})
        if exp_cats:
            top = ", ".join(f"{_label(k)} {_rp(v)}" for k, v in list(exp_cats.items())[:3])
            lines.append(f"• Pengeluaran terbesar: {top}")
    return "\n".join(lines)

def _dashboard_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Hari Ini", callback_data="fin:sum:today"),
            InlineKeyboardButton("📅 Bulan Ini", callback_data="fin:sum:month"),
        ],
        [
            InlineKeyboardButton("⚙️ Pengaturan Buku & Kategori", callback_data="fin:panel"),
            InlineKeyboardButton("ℹ️ Batasan Fitur", callback_data="fin:limits"),
        ],
    ])


async def _run_pending_tx(message, context: ContextTypes.DEFAULT_TYPE, user_id: str, tg_user_id: int, chat_id: int):
    entry = context.user_data.pop("fin_pending_text", None)
    if not entry or time.time() - entry[1] > _PENDING_TTL:
        return
    pending = entry[0]
    from agent import run_agent

    role = get_user_role(tg_user_id)
    text_reply, pending_actions = await run_agent(user_id, pending, role=role, chat_id=chat_id)
    await reply(message, text_reply or "Transaksi diproses.")
    for item in pending_actions:
        buttons = item.get("buttons") or []
        if buttons:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in buttons]])
            await reply(message, item["label"], reply_markup=kb)


@require_role("admin", "user")
async def keuangan_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = get_user_id(update)
    settings = get_settings(user_id)
    if settings is None:
        await reply(
            update.message,
            "Kamu belum mengatur buku kas & kategori keuangan. Mau pakai pengaturan standar (1 buku Pribadi + kategori umum) atau atur dulu?",
            reply_markup=onboarding_keyboard(),
        )
        return
    await reply(update.message, _summary_text(user_id, "month"), reply_markup=_dashboard_keyboard())


@require_role("admin", "user")
async def on_finance_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = get_user_id(update)
    data = query.data

    if data == "fin:onboard_default":
        settings = ensure_default_settings(user_id)
        context.user_data.pop("fin_step", None)
        await query.edit_message_text(
            f"✅ Pengaturan standar aktif! Buku utama: {_label(settings['default_book'])}.\n"
            "Ketik /keuangan kapan saja untuk lihat rekap atau ubah pengaturan."
        )
        await _run_pending_tx(query.message, context, user_id, update.effective_user.id, query.message.chat.id)
        return

    if data == "fin:onboard_custom":
        settings = ensure_default_settings(user_id)
        context.user_data.pop("fin_step", None)
        await query.edit_message_text(_panel_text(settings), reply_markup=_panel_keyboard(settings))
        return

    if data == "fin:panel":
        context.user_data.pop("fin_step", None)
        settings = ensure_default_settings(user_id)
        await query.edit_message_text(_panel_text(settings), reply_markup=_panel_keyboard(settings))
        return

    if data == "fin:cancel_step":
        context.user_data.pop("fin_step", None)
        settings = ensure_default_settings(user_id)
        await query.edit_message_text(_panel_text(settings), reply_markup=_panel_keyboard(settings))
        return

    if data == "fin:done":
        context.user_data.pop("fin_step", None)
        settings = ensure_default_settings(user_id)
        await query.edit_message_text(
            f"✅ Pengaturan keuangan disimpan!\n"
            f"Buku utama: {_label(settings['default_book'])}\n\n"
            "Sekarang kamu bisa langsung catat lewat chat, foto struk, atau voice note (misal: beli kopi 25rb). "
            "Ketik /keuangan kapan saja untuk ubah pengaturan atau lihat rekap."
        )
        await _run_pending_tx(query.message, context, user_id, update.effective_user.id, query.message.chat.id)
        return

    if data.startswith("fin:sum:"):
        period = data.split(":", 2)[2]
        await query.edit_message_text(_summary_text(user_id, period), reply_markup=_dashboard_keyboard())
        return

    if data == "fin:limits":
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kembali", callback_data="fin:sum:month")]])
        await query.edit_message_text(_LIMITS_TEXT, reply_markup=kb)
        return

    if data.startswith("fin:ask_book:"):
        enabled = data.split(":", 2)[2] == "1"
        set_ask_book(user_id, enabled)
        settings = ensure_default_settings(user_id)
        await query.edit_message_text(_panel_text(settings), reply_markup=_panel_keyboard(settings))
        return

    if data == "fin:add_book":
        context.user_data["fin_step"] = "add_book"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Batal", callback_data="fin:cancel_step")]])
        await query.edit_message_text(
            "Ketik nama buku kas baru (contoh: kasir, toko). Bisa lebih dari satu dipisah koma:",
            reply_markup=kb,
        )
        return

    if data.startswith("fin:set_default:"):
        book = data.split(":", 2)[2]
        set_default_book(user_id, book)
        settings = ensure_default_settings(user_id)
        await query.edit_message_text(_panel_text(settings), reply_markup=_panel_keyboard(settings))
        return

    if data == "fin:add_cat":
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("💰 Pemasukan", callback_data="fin:add_cat_type:income"),
                InlineKeyboardButton("💸 Pengeluaran", callback_data="fin:add_cat_type:expense"),
            ],
            [InlineKeyboardButton("⬅️ Kembali", callback_data="fin:panel")],
        ])
        await query.edit_message_text("Tambah kategori untuk jenis transaksi apa?", reply_markup=kb)
        return

    if data.startswith("fin:add_cat_type:"):
        tx_type = data.split(":", 2)[2]
        context.user_data["fin_step"] = f"add_cat:{tx_type}"
        label = "Pemasukan" if tx_type == "income" else "Pengeluaran"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Batal", callback_data="fin:cancel_step")]])
        await query.edit_message_text(
            f"Ketik nama kategori {label} baru (contoh: cicilan atau cicilan, sedekah):",
            reply_markup=kb,
        )
        return

    if data == "fin:manage":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📒 Buku Kas", callback_data="fin:list:book")],
            [
                InlineKeyboardButton("💰 Kategori Pemasukan", callback_data="fin:list:cat:income"),
                InlineKeyboardButton("💸 Kategori Pengeluaran", callback_data="fin:list:cat:expense"),
            ],
            [InlineKeyboardButton("⬅️ Kembali", callback_data="fin:panel")],
        ])
        await query.edit_message_text("Pilih yang mau diubah nama atau dihapus:", reply_markup=kb)
        return

    if data == "fin:list:book":
        settings = ensure_default_settings(user_id)
        btns = [
            InlineKeyboardButton(
                f"⭐ {_label(b)}" if b == settings["default_book"] else _label(b),
                callback_data=f"fin:item:book:{b}",
            )
            for b in settings["books"]
        ]
        rows = _chunk_buttons(btns) + [[InlineKeyboardButton("⬅️ Kembali", callback_data="fin:manage")]]
        await query.edit_message_text("Pilih buku kas yang mau diatur:", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("fin:list:cat:"):
        tx_type = data.split(":", 3)[3]
        settings = ensure_default_settings(user_id)
        cats = [
            c for c in settings["categories"].get(tx_type, [])
            if not (tx_type == "expense" and c == LOCKED_EXPENSE_CATEGORY)
        ]
        if not cats:
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kembali", callback_data="fin:manage")]])
            await query.edit_message_text("Tidak ada kategori yang bisa diubah/dihapus.", reply_markup=kb)
            return
        btns = [InlineKeyboardButton(_label(c), callback_data=f"fin:item:cat:{tx_type}:{c}") for c in cats]
        rows = _chunk_buttons(btns) + [[InlineKeyboardButton("⬅️ Kembali", callback_data="fin:manage")]]
        await query.edit_message_text("Pilih kategori yang mau diatur:", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("fin:item:book:"):
        book = data.split(":", 3)[3]
        settings = ensure_default_settings(user_id)
        rows = [
            [
                InlineKeyboardButton("✏️ Ganti Nama", callback_data=f"fin:rename:book:{book}"),
                InlineKeyboardButton("🗑 Hapus", callback_data=f"fin:del:book:{book}"),
            ],
        ]
        if book != settings["default_book"]:
            rows.append([InlineKeyboardButton("⭐ Jadikan Utama", callback_data=f"fin:set_default:{book}")])
        rows.append([InlineKeyboardButton("⬅️ Kembali", callback_data="fin:list:book")])
        await query.edit_message_text(f"Buku Kas: {_label(book)}", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("fin:item:cat:"):
        _, _, _, tx_type, cat = data.split(":", 4)
        rows = [
            [
                InlineKeyboardButton("✏️ Ganti Nama", callback_data=f"fin:rename:cat:{tx_type}:{cat}"),
                InlineKeyboardButton("🗑 Hapus", callback_data=f"fin:del:cat:{tx_type}:{cat}"),
            ],
            [InlineKeyboardButton("⬅️ Kembali", callback_data=f"fin:list:cat:{tx_type}")],
        ]
        await query.edit_message_text(f"Kategori: {_label(cat)}", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("fin:rename:book:"):
        old_name = data.split(":", 3)[3]
        context.user_data["fin_step"] = f"rename_book:{old_name}"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Batal", callback_data="fin:cancel_step")]])
        await query.edit_message_text(f"Ketik nama baru untuk buku {_label(old_name)}:", reply_markup=kb)
        return

    if data.startswith("fin:rename:cat:"):
        _, _, _, tx_type, old_name = data.split(":", 4)
        context.user_data["fin_step"] = f"rename_cat:{tx_type}:{old_name}"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Batal", callback_data="fin:cancel_step")]])
        await query.edit_message_text(f"Ketik nama baru untuk kategori {_label(old_name)}:", reply_markup=kb)
        return

    if data.startswith("fin:del:book:"):
        book = data.split(":", 3)[3]
        res = delete_book(user_id, book, mode="check")
        if res.get("ok"):
            settings = ensure_default_settings(user_id)
            await query.edit_message_text(_panel_text(settings), reply_markup=_panel_keyboard(settings))
            return
        if res.get("needs_confirm"):
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("↪️ Pindah ke Buku Lain & Hapus", callback_data=f"fin:del_move:book:{book}")],
                [InlineKeyboardButton("🗑 Hapus Buku + Transaksinya", callback_data=f"fin:del_purge:book:{book}")],
                [InlineKeyboardButton("⬅️ Batal", callback_data="fin:list:book")],
            ])
            await query.edit_message_text(
                f"⚠️ Buku {_label(book)} berisi {res['count']} transaksi. Pilih tindakan:",
                reply_markup=kb,
            )
            return
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kembali", callback_data="fin:list:book")]])
        await query.edit_message_text(res.get("error", "Gagal menghapus buku."), reply_markup=kb)
        return

    if data.startswith("fin:del:cat:"):
        _, _, _, tx_type, cat = data.split(":", 4)
        res = delete_category(user_id, tx_type, cat, mode="check")
        if res.get("ok"):
            settings = ensure_default_settings(user_id)
            await query.edit_message_text(_panel_text(settings), reply_markup=_panel_keyboard(settings))
            return
        if res.get("needs_confirm"):
            target_label = "Lainnya" if tx_type == "expense" else "kategori lain"
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton(f"✅ Pindahkan ke {target_label} & Hapus", callback_data=f"fin:del_move:cat:{tx_type}:{cat}")],
                [InlineKeyboardButton("⬅️ Batal", callback_data=f"fin:list:cat:{tx_type}")],
            ])
            await query.edit_message_text(
                f"⚠️ Kategori {_label(cat)} dipakai di {res['count']} transaksi. Pindahkan lalu hapus?",
                reply_markup=kb,
            )
            return
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kembali", callback_data=f"fin:list:cat:{tx_type}")]])
        await query.edit_message_text(res.get("error", "Gagal menghapus kategori."), reply_markup=kb)
        return

    if data.startswith("fin:del_move:book:"):
        book = data.split(":", 3)[3]
        settings = ensure_default_settings(user_id)
        targets = [b for b in settings["books"] if b != book]
        rows = _chunk_buttons([InlineKeyboardButton(_label(b), callback_data=f"fin:del_to:book:{book}:{b}") for b in targets])
        rows.append([InlineKeyboardButton("⬅️ Batal", callback_data="fin:list:book")])
        await query.edit_message_text(f"Pindahkan transaksi buku {_label(book)} ke buku mana?", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("fin:del_to:book:"):
        _, _, _, book, target = data.split(":", 4)
        res = delete_book(user_id, book, mode="move", target_book=target)
        settings = ensure_default_settings(user_id)
        prefix = "" if res.get("ok") else f"⚠️ {res.get('error', 'Gagal menghapus buku.')}\n\n"
        await query.edit_message_text(prefix + _panel_text(settings), reply_markup=_panel_keyboard(settings))
        return

    if data.startswith("fin:del_purge:book:"):
        book = data.split(":", 3)[3]
        delete_book(user_id, book, mode="purge")
        settings = ensure_default_settings(user_id)
        await query.edit_message_text(_panel_text(settings), reply_markup=_panel_keyboard(settings))
        return

    if data.startswith("fin:del_move:cat:"):
        _, _, _, tx_type, cat = data.split(":", 4)
        if tx_type == "expense":
            res = delete_category(user_id, tx_type, cat, mode="move", target_category=LOCKED_EXPENSE_CATEGORY)
            settings = ensure_default_settings(user_id)
            prefix = "" if res.get("ok") else f"⚠️ {res.get('error', 'Gagal menghapus kategori.')}\n\n"
            await query.edit_message_text(prefix + _panel_text(settings), reply_markup=_panel_keyboard(settings))
            return
        settings = ensure_default_settings(user_id)
        targets = [c for c in settings["categories"].get(tx_type, []) if c != cat]
        rows = _chunk_buttons([InlineKeyboardButton(_label(c), callback_data=f"fin:del_to:cat:{tx_type[0]}:{cat}:{c}") for c in targets])
        rows.append([InlineKeyboardButton("⬅️ Batal", callback_data=f"fin:list:cat:{tx_type}")])
        await query.edit_message_text(f"Pindahkan transaksi {_label(cat)} ke kategori mana?", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith("fin:del_to:cat:"):
        _, _, _, t, cat, target = data.split(":", 5)
        tx_type = "income" if t == "i" else "expense"
        res = delete_category(user_id, tx_type, cat, mode="move", target_category=target)
        settings = ensure_default_settings(user_id)
        prefix = "" if res.get("ok") else f"⚠️ {res.get('error', 'Gagal menghapus kategori.')}\n\n"
        await query.edit_message_text(prefix + _panel_text(settings), reply_markup=_panel_keyboard(settings))
        return

    if data.startswith(("fin:mk:", "fin:fb:", "fin:rn:")):
        _, kind, token = data.split(":", 2)
        payload = take_pending(token, user_id)
        if payload is None:
            await query.edit_message_text("Konfirmasi sudah kedaluwarsa. Kirim ulang perintahmu.")
            return
        res = commit_pending(user_id, payload, create=(kind != "fb"))
        if not res.get("ok"):
            await query.edit_message_text(f"⚠️ {res.get('error', 'Gagal.')}")
        elif payload["kind"] == "rename":
            await query.edit_message_text(f"✅ Nama diubah jadi {_label(res['name'])}.")
        else:
            lines = [format_tx(t) for t in res["inserted"]]
            if res["skipped"]:
                lines.append(f"({len(res['skipped'])} transaksi dilewati karena sudah tercatat)")
            await query.edit_message_text("\n".join(lines) or "Tidak ada transaksi baru.")
        return

    if data.startswith("fin:no:"):
        take_pending(data.split(":", 2)[2], user_id)
        await query.edit_message_text("Dibatalkan.")
        return

    if data.startswith("fin:tx_move:"):
        _, _, tx_id, book = data.split(":", 3)
        try:
            ok = update_transaction(tx_id, user_id, book=book)
        except ValueError:
            ok = False
        note = f"↪️ Dipindahkan ke buku {_label(book)}." if ok else "Gagal: transaksi tidak ditemukan."
        await query.edit_message_text(f"{query.message.text}\n\n{note}")
        return

    if data.startswith("fin:tx_del:"):
        tx_id = data.split(":", 2)[2]
        ok = delete_transaction(tx_id, user_id)
        note = "🗑 Transaksi dibatalkan & dihapus." if ok else "Gagal: transaksi tidak ditemukan."
        await query.edit_message_text(f"{query.message.text}\n\n{note}")


async def handle_finance_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Tangani input teks saat user berada di step pengaturan /keuangan."""
    step = context.user_data.get("fin_step")
    if not step or update.message is None or update.effective_user is None:
        return False

    raw = (update.message.text or "").strip()
    if not raw:
        await reply(update.message, "Ketik teks yang valid, atau tekan Batal.")
        return True

    user_id = get_user_id(update)
    context.user_data.pop("fin_step", None)

    if step == "add_book":
        added = []
        errors = []
        for part in raw.split(","):
            ok, res = add_book(user_id, part)
            (added if ok else errors).append(res)
        if not added:
            await reply(update.message, f"Gagal menambah buku: {'; '.join(errors)}")
            return True
        last = added[-1]
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"⭐ Jadikan \"{_label(last)}\" Utama", callback_data=f"fin:set_default:{last}"),
                InlineKeyboardButton("Tetap Default", callback_data="fin:panel"),
            ],
            [InlineKeyboardButton("✅ Selesai", callback_data="fin:done")],
        ])
        msg = f"✅ Buku ditambahkan: {', '.join(_label(b) for b in added)}."
        if errors:
            msg += f"\n({'; '.join(errors)})"
        await reply(update.message, msg, reply_markup=kb)
        return True

    if step.startswith("add_cat:"):
        tx_type = step.split(":", 1)[1]
        added = []
        errors = []
        for part in raw.split(","):
            ok, res = add_category(user_id, tx_type, part)  # type: ignore[arg-type]
            (added if ok else errors).append(res)
        settings = ensure_default_settings(user_id)
        prefix = f"✅ Kategori ditambahkan: {', '.join(_label(c) for c in added)}.\n\n" if added else f"⚠️ {'; '.join(errors)}\n\n"
        await reply(update.message, prefix + _panel_text(settings), reply_markup=_panel_keyboard(settings))
        return True

    if step.startswith("rename_book:"):
        old_name = step.split(":", 1)[1]
        ok, res = rename_book(user_id, old_name, raw)
        settings = ensure_default_settings(user_id)
        prefix = f"✅ Buku {_label(old_name)} diubah jadi {_label(res)}.\n\n" if ok else f"⚠️ {res}\n\n"
        await reply(update.message, prefix + _panel_text(settings), reply_markup=_panel_keyboard(settings))
        return True

    if step.startswith("rename_cat:"):
        _, tx_type, old_name = step.split(":", 2)
        ok, res = rename_category(user_id, tx_type, old_name, raw)  # type: ignore[arg-type]
        settings = ensure_default_settings(user_id)
        prefix = f"✅ Kategori {_label(old_name)} diubah jadi {_label(res)}.\n\n" if ok else f"⚠️ {res}\n\n"
        await reply(update.message, prefix + _panel_text(settings), reply_markup=_panel_keyboard(settings))
        return True

    return False


@require_role("admin", "user")
async def on_email_scan_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """efin:one:<token> = 1 putaran lagi (maks 100 email); efin:all:<token> = ulang otomatis sampai selesai. 0 token AI untuk alur tombol."""
    query = update.callback_query
    await query.answer()
    _, mode, token = query.data.split(":", 2)
    user_id = get_user_id(update)
    params = take_pending(token, user_id)
    if not params or params.get("kind") != "email_scan":
        await query.edit_message_text("Tombol sudah kedaluwarsa. Minta bot pindai email lagi.")
        return
    await query.edit_message_reply_markup(reply_markup=None)

    role = get_user_role(update.effective_user.id)
    message = query.message
    n = params.get("round", 1)
    while True:
        n += 1
        try:
            res = await asyncio.to_thread(
                scan_email_finance, user_id, role,
                params["start_dt"], params["end_dt"], params["query"], params["max_emails"],
            )
        except Exception as e:
            log.exception("scan email finance gagal")
            await reply(message, f"Pemindaian berhenti di putaran {n} ({type(e).__name__}: {e}). Tombol lanjut bisa dipakai lagi lewat chat 'pindai email keuangan'.")
            return

        remaining = res["remaining_emails"]
        if remaining <= 0:
            await reply(message, format_final(res, n))
            return
        if res["processed_now"] == 0 or res["quota_stopped"]:
            why = "kuota token harian habis" if res["quota_stopped"] else "sisa email tidak bisa diproses"
            await reply(message, f"{format_progress(res, n)}\n⚠️ Berhenti: {why}.")
            return

        params = {**params, "round": n}
        if mode == "one":
            act = continue_action(user_id, params, remaining, format_progress(res, n))
            kb = InlineKeyboardMarkup([[InlineKeyboardButton(t, callback_data=d) for t, d in act["buttons"]]])
            await reply(message, f"{act['reply']}\n\n{act['label']}", reply_markup=kb)
            return
        await reply(message, format_progress(res, n))

def register(app: Application) -> None:
    app.add_handler(CommandHandler("keuangan", keuangan_cmd))
    app.add_handler(CallbackQueryHandler(on_finance_button, pattern=r"^fin:"))
    app.add_handler(CallbackQueryHandler(on_email_scan_button, pattern=r"^efin:"))
