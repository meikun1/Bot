"""
========================================================================
 МОДУЛЬ: «📋 Изменить шаблон» → меню шаблонов → редактор шаблона
------------------------------------------------------------------------
 Шаблоны общие для владельца: созданный в одном боте доступен всем его
 ботам (таблица templates, owner_id). Бот ссылается на выбранный шаблон
 через bots.template_id.

 Меню шаблонов:
   📋 Меню шаблонов:
   [ Шаблон 1 ]  [ Шаблон 2 ] ...    ← список общих шаблонов (✅ — текущий)
   [⚙️ Создать шаблон] [➕ Стандартный шаблон]
   [💎 Шаблоны мини-апп]
   [📥 Добавить по коду] [⬅️ Назад]

 Редактор шаблона — поля из макета (тексты, кнопки, страницы,
 уникализация…). Копия, удаление и шеринг по коду работают.

 «📱 Страницы мини-апп» — встроенный конструктор страниц мини-аппа
 (перенесён из отдельного бота miniapp_bot): у каждой страницы (Главная,
 Ввод кода, 2FA, Успех) свой набор полей (эмодзи, кнопка, тексты), плюс
 фон (фото/ссылка), блюр и палитра цвета интерфейса. Модель полей —
 в общем модуле miniapp_pages, чтобы её же использовал web-мини-апп.
========================================================================
"""

import secrets
from contextlib import suppress
from html import escape

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database import (
    copy_template,
    create_template,
    delete_template,
    get_bot,
    get_owner_templates,
    get_template,
    get_template_by_share_code,
    rename_template,
    set_bot_template,
    set_template_share_code,
    update_template_content,
)
from handlers.cards import owns
from handlers.ui import edit_anchor, remember_anchor
from miniapp_pages import (
    BLUR_PRESETS as _MP_BLUR_PRESETS,
    COLOR_BY_ID as _MP_COLOR_BY_ID,
    COLORS as _MP_COLORS,
    PAGES as _MP_PAGES,
    value as _mp_value,
)

router = Router()


class TemplateEdit(StatesGroup):
    waiting_for_text = State()
    waiting_for_code = State()
    # --- конструктор страниц мини-аппа ---
    mp_field = State()  # ввод значения поля страницы (эмодзи/кнопка/текст…)
    mp_bg = State()     # фон: фото или ссылка
    mp_blur = State()   # блюр: число 0–50


def _ensure_templates(owner_id: int) -> list[dict]:
    """Гарантируем, что у владельца есть хотя бы один шаблон."""
    templates = get_owner_templates(owner_id)
    if not templates:
        create_template(owner_id, "Стандартный шаблон", "standard")
        templates = get_owner_templates(owner_id)
    return templates


# ----------------------------------------------------------- меню шаблонов
def _menu_kb(bot: dict, templates: list[dict]) -> InlineKeyboardMarkup:
    bid = bot["id"]
    current = bot.get("template_id")
    b = InlineKeyboardBuilder()
    for t in templates:
        mark = "✅ " if t["id"] == current else ""
        b.row(
            InlineKeyboardButton(
                text=f"{mark}{t['name']}",
                callback_data=f"std_open:{bid}:{t['id']}",
            )
        )
    b.row(
        InlineKeyboardButton(
            text="⚙️ Создать шаблон", callback_data=f"tpl_soon:{bid}:create"
        ),
        InlineKeyboardButton(
            text="➕ Стандартный шаблон", callback_data=f"tpl_new:{bid}"
        ),
    )
    b.row(
        InlineKeyboardButton(
            text="💎 Шаблоны мини-апп", callback_data=f"tpl_soon:{bid}:miniapp"
        )
    )
    b.row(
        InlineKeyboardButton(
            text="📥 Добавить по коду", callback_data=f"tpl_addcode:{bid}"
        ),
        InlineKeyboardButton(text="⬅️ Назад", callback_data=f"bot:{bid}"),
    )
    return b.as_markup()


async def _show_menu(callback: CallbackQuery, bot: dict) -> None:
    templates = _ensure_templates(bot["owner_id"])
    await callback.message.edit_text(
        "📋 <b>Меню шаблонов:</b>", reply_markup=_menu_kb(bot, templates)
    )


# ------------------------------------------- редактор шаблона (стандартный)
_STD_ROWS: list[tuple[str, str]] = [
    ("Ответ на /start", "start_msg"),
    ("Кнопка запуска мини-апп", "start_btn"),
    ("Второе сообщение после /start", "second_msg"),
    ("Просроченный вход", "expired_msg"),
    ("Кнопка просрочки", "expired_btn"),
    ("Успешная авторизация", "auth_ok"),
    ("Автоспам авторизованные", "spam_auth"),
    ("Автоспам неавторизованные", "spam_unauth"),
    ("Пост админ канала", "admin_post"),
    ("Показ успешной авторизации", "show_auth"),
    ("📋 Показ кода", "show_code"),
]

# Поля редактора, которые редактируются как обычный текст сообщения.
_TEXT_FIELDS: dict[str, str] = {
    "start_msg": "Ответ на /start",
    "second_msg": "Второе сообщение после /start",
    "expired_msg": "Просроченный вход",
    "auth_ok": "Успешная авторизация",
    "admin_post": "Пост админ канала",
    "spam_auth": "Автоспам авторизованные",
    "spam_unauth": "Автоспам неавторизованные",
}

# Поля-кнопки: редактируется подпись кнопки.
_BUTTON_FIELDS: dict[str, str] = {
    "start_btn": "Кнопка запуска мини-апп",
    "expired_btn": "Кнопка просрочки",
}

# Всё, что редактируется одним текстовым вводом (+ спец-поле «name»).
# Страницы мини-аппа редактируются отдельным конструктором (см. ниже),
# поэтому в этот плоский словарь не входят.
_EDITABLE: dict[str, str] = {
    **_TEXT_FIELDS,
    **_BUTTON_FIELDS,
    "name": "Название",
}

# ====================================================================
#  КОНСТРУКТОР СТРАНИЦ МИНИ-АППА (перенесён из отдельного miniapp_bot)
# --------------------------------------------------------------------
#  Определения полей/дефолтов/палитры — в общем модуле miniapp_pages,
#  чтобы редактор и web-мини-апп использовали одну модель данных.
# ====================================================================

# подписи кнопок по умолчанию (если не заданы в шаблоне)
DEFAULT_START_BTN = "Подтвердить ✅"


def _std_text(template: dict) -> str:
    return f"💎 <b>Шаблон мини-апп «{template['name']}»:</b>"


def _std_kb(bid: int, tid: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for label, act in _STD_ROWS:
        b.row(
            InlineKeyboardButton(
                text=label, callback_data=f"std_act:{bid}:{tid}:{act}"
            )
        )
    b.row(
        InlineKeyboardButton(
            text="📱 Страницы мини-апп", callback_data=f"tpl_pages:{bid}:{tid}"
        )
    )
    b.row(
        InlineKeyboardButton(
            text="⚡ Уникализация текста", callback_data=f"std_act:{bid}:{tid}:uniq"
        ),
        InlineKeyboardButton(
            text="📋 Создать копию", callback_data=f"tpl_copy:{bid}:{tid}"
        ),
    )
    b.row(
        InlineKeyboardButton(
            text="⚙️ Код шаблона", callback_data=f"std_act:{bid}:{tid}:tcode"
        ),
        InlineKeyboardButton(
            text="🏷 Название", callback_data=f"std_act:{bid}:{tid}:name"
        ),
    )
    b.row(
        InlineKeyboardButton(
            text="🎨 Оформление бота", callback_data=f"std_act:{bid}:{tid}:design"
        )
    )
    b.row(
        InlineKeyboardButton(
            text="🗑 Удалить шаблон", callback_data=f"tpl_del:{bid}:{tid}"
        )
    )
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"template:{bid}"))
    return b.as_markup()


async def _show_editor(callback: CallbackQuery, bid: int, template: dict) -> None:
    await callback.message.edit_text(
        _std_text(template), reply_markup=_std_kb(bid, template["id"])
    )


# ---------------------------------------------- страницы мини-апп шаблона
# (страница, подпись в подменю)
_PAGE_ROWS: list[tuple[str, str]] = [
    ("main", "👋 Главная страница"),
    ("code", "🔑 Страница ввода кода"),
    ("twofa", "🔒 Страница с 2FA"),
    ("success", "🚀 Страница успешной авторизации"),
]


def _pages_kb(bid: int, tid: int, content: dict) -> InlineKeyboardMarkup:
    blur = int(content.get("blur") or 0)
    color_id = content.get("ui_color_name") or "default"
    color_label = _MP_COLOR_BY_ID.get(color_id, ("🎨 Стандартный", ""))[0]
    bg_set = bool((content.get("bg") or "").strip())
    b = InlineKeyboardBuilder()
    for page, label in _PAGE_ROWS:
        b.row(
            InlineKeyboardButton(
                text=label, callback_data=f"mp_open:{bid}:{tid}:{page}"
            )
        )
    b.row(
        InlineKeyboardButton(
            text=f"🖼 Фон: {'установлен' if bg_set else 'нет'}",
            callback_data=f"mp_bg:{bid}:{tid}",
        )
    )
    b.row(
        InlineKeyboardButton(
            text=f"💨 Блюр фона: {blur}px", callback_data=f"mp_blur:{bid}:{tid}"
        )
    )
    b.row(
        InlineKeyboardButton(
            text=f"🎨 Цвет интерфейса: {color_label}",
            callback_data=f"mp_color:{bid}:{tid}",
        )
    )
    b.row(
        InlineKeyboardButton(text="⬅️ Назад", callback_data=f"std_open:{bid}:{tid}")
    )
    return b.as_markup()


async def _show_pages(callback: CallbackQuery, bid: int, template: dict) -> None:
    await callback.message.edit_text(
        f"💎 <b>Страницы мини-апп шаблона «{template['name']}»:</b>\n\n"
        "Выберите страницу, чтобы отредактировать её поля, "
        "или настройте оформление ниже.",
        reply_markup=_pages_kb(bid, template["id"], template["content"]),
    )


# ----------------------------------- карточка одной страницы мини-аппа
def _page_card_text(page: str, content: dict) -> str:
    spec = _MP_PAGES[page]
    lines = [f"<b>{spec['title']}</b>", ""]
    for _fid, label, key in spec["fields"]:
        value = _mp_value(content, key).strip() or "<i>не задано</i>"
        lines.append(f"{label}:\n{escape_keep(value)}\n")
    return "\n".join(lines).strip()


def escape_keep(value: str) -> str:
    """Экранируем спецсимволы, но «не задано» оставляем курсивом как есть."""
    if value == "<i>не задано</i>":
        return value
    return escape(value)


def _page_card_kb(bid: int, tid: int, page: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for fid, label, _key in _MP_PAGES[page]["fields"]:
        b.row(
            InlineKeyboardButton(
                text=label, callback_data=f"mp_fld:{bid}:{tid}:{page}:{fid}"
            )
        )
    b.row(
        InlineKeyboardButton(text="⬅️ Назад", callback_data=f"tpl_pages:{bid}:{tid}")
    )
    return b.as_markup()


async def _show_page_card(
    callback: CallbackQuery, bid: int, template: dict, page: str
) -> None:
    await callback.message.edit_text(
        _page_card_text(page, template["content"]),
        reply_markup=_page_card_kb(bid, template["id"], page),
    )


# ----------------------------------------------------------------- хендлеры
@router.callback_query(F.data.startswith("template:"))
async def open_menu(callback: CallbackQuery) -> None:
    bot = get_bot(int(callback.data.split(":")[1]))
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    await _show_menu(callback, bot)
    await callback.answer()


@router.callback_query(F.data.startswith("std_open:"))
async def open_template(callback: CallbackQuery) -> None:
    _, bid_s, tid_s = callback.data.split(":")
    bid, tid = int(bid_s), int(tid_s)
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    set_bot_template(bid, tid)  # выбираем шаблон активным для бота
    await _show_editor(callback, bid, template)
    await callback.answer()


@router.callback_query(F.data.startswith("tpl_new:"))
async def new_template(callback: CallbackQuery) -> None:
    bid = int(callback.data.split(":")[1])
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    existing = get_owner_templates(callback.from_user.id)
    name = f"Стандартный шаблон {len(existing) + 1}"
    tid = create_template(callback.from_user.id, name, "standard")
    set_bot_template(bid, tid)
    await _show_editor(callback, bid, get_template(tid))
    await callback.answer("Шаблон создан ✅")


@router.callback_query(F.data.startswith("tpl_copy:"))
async def copy_tpl(callback: CallbackQuery) -> None:
    _, bid_s, tid_s = callback.data.split(":")
    bid, tid = int(bid_s), int(tid_s)
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    copy_template(tid)
    await _show_menu(callback, bot)
    await callback.answer("Копия создана ✅")


@router.callback_query(F.data.startswith("tpl_del:"))
async def del_tpl(callback: CallbackQuery) -> None:
    _, bid_s, tid_s = callback.data.split(":")
    bid, tid = int(bid_s), int(tid_s)
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    delete_template(tid)
    await _show_menu(callback, bot)
    await callback.answer("Шаблон удалён 🗑")


@router.callback_query(F.data.startswith("tpl_pages:"))
async def open_pages(callback: CallbackQuery) -> None:
    _, bid_s, tid_s = callback.data.split(":")
    bid, tid = int(bid_s), int(tid_s)
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    await _show_pages(callback, bid, template)
    await callback.answer()


def _resolve_page(callback: CallbackQuery) -> tuple[int, int, str, dict] | None:
    """Разбор callback prefix:bid:tid:page с проверкой владения."""
    parts = callback.data.split(":")
    bid, tid, page = int(parts[1]), int(parts[2]), parts[3]
    if page not in _MP_PAGES:
        return None
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        return None
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        return None
    return bid, tid, page, template


@router.callback_query(F.data.startswith("mp_open:"))
async def mp_open_page(callback: CallbackQuery) -> None:
    res = _resolve_page(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, page, template = res
    await _show_page_card(callback, bid, template, page)
    await callback.answer()


@router.callback_query(F.data.startswith("mp_fld:"))
async def mp_field_open(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    bid, tid, page, fid = int(parts[1]), int(parts[2]), parts[3], parts[4]
    if page not in _MP_PAGES:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    field = next((f for f in _MP_PAGES[page]["fields"] if f[0] == fid), None)
    if field is None:
        await callback.answer("Неизвестное поле.", show_alert=True)
        return
    _fid, label, key = field
    await state.set_state(TemplateEdit.mp_field)
    await state.update_data(bid=bid, tid=tid, page=page, key=key)
    await remember_anchor(callback, state)
    current = _mp_value(template["content"], key).strip()
    shown = f"<code>{escape(current)}</code>" if current else "<i>не задано</i>"
    await callback.message.edit_text(
        f"✏️ <b>{label}</b> — {_MP_PAGES[page]['title']}\n\n"
        f"Сейчас:\n{shown}\n\n"
        "Пришлите новое значение (можно с HTML-разметкой для текста):",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Отмена", callback_data=f"mp_open:{bid}:{tid}:{page}")]
            ]
        ),
    )
    await callback.answer()


@router.message(TemplateEdit.mp_field, F.text)
async def mp_field_save(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    bid, tid, page, key = data.get("bid"), data.get("tid"), data.get("page"), data.get("key")
    if tid is None or page is None or key is None:
        return
    # короткие поля (эмодзи/кнопки/плейсхолдер) — без HTML и с обрезкой,
    # «текст страницы» (page_*) — как есть, с разметкой.
    is_text = str(key).startswith("page_") or key in {"mp_code_wrong"}
    value = (message.html_text or message.text) if is_text else message.text.strip()[:120]
    update_template_content(tid, key, value)
    template = get_template(tid)
    if template is None:
        return
    await edit_anchor(
        message,
        data,
        _page_card_text(page, template["content"]),
        _page_card_kb(bid, tid, page),
    )


# ------------------------------------------------------------- фон страницы
def _bg_kb(bid: int, tid: int, has_bg: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(
            text="📤 Загрузить фон (фото/ссылка)", callback_data=f"mp_bgset:{bid}:{tid}"
        )
    )
    if has_bg:
        b.row(
            InlineKeyboardButton(
                text="🗑 Удалить фон", callback_data=f"mp_bgdel:{bid}:{tid}"
            )
        )
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"tpl_pages:{bid}:{tid}"))
    return b.as_markup()


@router.callback_query(F.data.startswith("mp_bg:"))
async def mp_bg_menu(callback: CallbackQuery) -> None:
    res = _resolve_bt(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, template = res
    bg = (template["content"].get("bg") or "").strip()
    body = f"Текущий фон:\n<code>{escape(bg)}</code>" if bg else "Фон не установлен."
    await callback.message.edit_text(
        "🖼 <b>Фон мини-аппа</b>\n\n"
        f"{body}\n\n"
        "Можно прислать фото или ссылку на картинку. Для веб-страницы "
        "мини-аппа фон применяется по ссылке (URL).",
        reply_markup=_bg_kb(bid, tid, bool(bg)),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("mp_bgset:"))
async def mp_bg_set(callback: CallbackQuery, state: FSMContext) -> None:
    res = _resolve_bt(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, _template = res
    await state.set_state(TemplateEdit.mp_bg)
    await state.update_data(bid=bid, tid=tid)
    await remember_anchor(callback, state)
    await callback.message.edit_text(
        "📤 Пришлите фото или ссылку (http…) на изображение фона:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Отмена", callback_data=f"mp_bg:{bid}:{tid}")]
            ]
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("mp_bgdel:"))
async def mp_bg_del(callback: CallbackQuery) -> None:
    res = _resolve_bt(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, _template = res
    update_template_content(tid, "bg", "")
    await _show_pages(callback, bid, get_template(tid))
    await callback.answer("Фон удалён 🗑")


@router.message(TemplateEdit.mp_bg, F.photo)
async def mp_bg_photo(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    bid, tid = data.get("bid"), data.get("tid")
    if tid is None:
        return
    # file_id хранит фон для пересылки в чате; web-страница использует URL.
    update_template_content(tid, "bg", message.photo[-1].file_id)
    template = get_template(tid)
    await edit_anchor(
        message,
        data,
        "✅ Фон-фото сохранён.\n\n💡 Для веб-страницы мини-аппа укажите фон "
        "ссылкой (URL).\n\n💎 <b>Страницы мини-апп:</b>",
        _pages_kb(bid, tid, template["content"]) if template else None,
    )


@router.message(TemplateEdit.mp_bg, F.text)
async def mp_bg_url(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    url = message.text.strip()
    if not url.lower().startswith("http"):
        await message.answer("⚠️ Ожидаю фото или ссылку (http…). Попробуйте ещё раз:")
        return
    await state.clear()
    bid, tid = data.get("bid"), data.get("tid")
    if tid is None:
        return
    update_template_content(tid, "bg", url)
    template = get_template(tid)
    await edit_anchor(
        message,
        data,
        "✅ Фон установлен (по ссылке).\n\n💎 <b>Страницы мини-апп:</b>",
        _pages_kb(bid, tid, template["content"]) if template else None,
    )


# ------------------------------------------------------------ блюр фона
def _blur_kb(bid: int, tid: int, cur: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    row = []
    for val in _MP_BLUR_PRESETS:
        mark = "✅ " if val == cur else ""
        row.append(
            InlineKeyboardButton(
                text=f"{mark}{val}px", callback_data=f"mp_blurset:{bid}:{tid}:{val}"
            )
        )
        if len(row) == 3:
            b.row(*row)
            row = []
    if row:
        b.row(*row)
    b.row(
        InlineKeyboardButton(
            text="✏️ Ввести своё значение", callback_data=f"mp_blurin:{bid}:{tid}"
        )
    )
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"tpl_pages:{bid}:{tid}"))
    return b.as_markup()


@router.callback_query(F.data.startswith("mp_blur:"))
async def mp_blur_menu(callback: CallbackQuery) -> None:
    res = _resolve_bt(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, template = res
    cur = int(template["content"].get("blur") or 0)
    await callback.message.edit_text(
        f"💨 <b>Блюр фона</b>\n\nТекущий уровень: <b>{cur}px</b>.\n"
        "Выберите пресет или введите значение от 0 до 50.",
        reply_markup=_blur_kb(bid, tid, cur),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("mp_blurset:"))
async def mp_blur_preset(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    bid, tid, val = int(parts[1]), int(parts[2]), int(parts[3])
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    val = max(0, min(50, val))
    update_template_content(tid, "blur", val)
    with suppress(TelegramBadRequest):
        await callback.message.edit_text(
            f"💨 <b>Блюр фона</b>\n\nТекущий уровень: <b>{val}px</b>.\n"
            "Выберите пресет или введите значение от 0 до 50.",
            reply_markup=_blur_kb(bid, tid, val),
        )
    await callback.answer(f"Блюр: {val}px")


@router.callback_query(F.data.startswith("mp_blurin:"))
async def mp_blur_input(callback: CallbackQuery, state: FSMContext) -> None:
    res = _resolve_bt(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, _template = res
    await state.set_state(TemplateEdit.mp_blur)
    await state.update_data(bid=bid, tid=tid)
    await remember_anchor(callback, state)
    await callback.message.edit_text(
        "✏️ Введите целое число от 0 до 50:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Отмена", callback_data=f"mp_blur:{bid}:{tid}")]
            ]
        ),
    )
    await callback.answer()


@router.message(TemplateEdit.mp_blur, F.text)
async def mp_blur_save(message: Message, state: FSMContext) -> None:
    try:
        value = int(message.text.strip())
        if not 0 <= value <= 50:
            raise ValueError
    except ValueError:
        await message.answer("⚠️ Нужно целое число от 0 до 50. Попробуйте ещё раз:")
        return
    data = await state.get_data()
    await state.clear()
    bid, tid = data.get("bid"), data.get("tid")
    if tid is None:
        return
    update_template_content(tid, "blur", value)
    template = get_template(tid)
    await edit_anchor(
        message,
        data,
        f"✅ Блюр установлен: {value}px.\n\n💎 <b>Страницы мини-апп:</b>",
        _pages_kb(bid, tid, template["content"]) if template else None,
    )


# ------------------------------------------------------- цвет интерфейса
def _color_kb(bid: int, tid: int, cur_id: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for cid, label, _hexv in _MP_COLORS:
        mark = "✅ " if cid == cur_id else ""
        b.row(
            InlineKeyboardButton(
                text=f"{mark}{label}", callback_data=f"mp_colorset:{bid}:{tid}:{cid}"
            )
        )
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"tpl_pages:{bid}:{tid}"))
    return b.as_markup()


@router.callback_query(F.data.startswith("mp_color:"))
async def mp_color_menu(callback: CallbackQuery) -> None:
    res = _resolve_bt(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, template = res
    cur_id = template["content"].get("ui_color_name") or "default"
    cur_label = _MP_COLOR_BY_ID.get(cur_id, ("🎨 Стандартный", ""))[0]
    await callback.message.edit_text(
        f"🎨 <b>Цвет интерфейса</b>\n\nТекущий: <b>{cur_label}</b>\n"
        "Выберите цвет:",
        reply_markup=_color_kb(bid, tid, cur_id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("mp_colorset:"))
async def mp_color_set(callback: CallbackQuery) -> None:
    parts = callback.data.split(":")
    bid, tid, cid = int(parts[1]), int(parts[2]), parts[3]
    if cid not in _MP_COLOR_BY_ID:
        await callback.answer("Неизвестный цвет.", show_alert=True)
        return
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    label, hexv = _MP_COLOR_BY_ID[cid]
    update_template_content(tid, "ui_color", hexv)
    update_template_content(tid, "ui_color_name", cid)
    with suppress(TelegramBadRequest):
        await callback.message.edit_text(
            f"🎨 <b>Цвет интерфейса</b>\n\nТекущий: <b>{label}</b>\n"
            "Выберите цвет:",
            reply_markup=_color_kb(bid, tid, cid),
        )
    await callback.answer(f"Цвет: {label}")


# ----------------------------------------------- редактор поля (текст/кнопка/название)
def _field_value(field: str, template: dict) -> str:
    if field == "name":
        return template["name"]
    return template["content"].get(field) or ""


def _field_kb(bid: int, tid: int, field: str, has_value: bool) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(
            text="✏️ Изменить", callback_data=f"fld_edit:{bid}:{tid}:{field}"
        )
    )
    # «Название» очистить нельзя — оно всегда должно быть.
    if has_value and field != "name":
        b.row(
            InlineKeyboardButton(
                text="🗑 Очистить", callback_data=f"fld_clr:{bid}:{tid}:{field}"
            )
        )
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"std_open:{bid}:{tid}"))
    return b.as_markup()


def _field_text(field: str, template: dict) -> str:
    label = _EDITABLE[field]
    value = _field_value(field, template).strip()
    if field == "name":
        kind = "Название"
    elif field in _BUTTON_FIELDS:
        kind = "Подпись кнопки"
    else:
        kind = "Текст"
    if value:
        body = f"Текущее значение:\n\n<code>{escape(value)}</code>"
    else:
        body = f"{kind} пока не задан."
    return f"✏️ <b>{label}</b>\n\n{body}"


async def _show_field(callback: CallbackQuery, bid: int, template: dict, field: str) -> None:
    has_value = bool(_field_value(field, template).strip())
    await callback.message.edit_text(
        _field_text(field, template),
        reply_markup=_field_kb(bid, template["id"], field, has_value),
    )


def _resolve(callback: CallbackQuery) -> tuple[int, int, str, dict, dict] | None:
    """Разбор callback вида prefix:bid:tid:field с проверкой владения."""
    parts = callback.data.split(":")
    bid, tid, field = int(parts[1]), int(parts[2]), parts[3]
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        return None
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        return None
    return bid, tid, field, bot, template


# --------------------------------------------------- уникализация текста
def _uniq_text(content: dict) -> str:
    enabled = bool(content.get("uniq_enabled"))
    mode = content.get("uniq_mode") or "hard"
    return (
        "⚡ <b>Уникализация текста</b>\n\n"
        "Подменяет часть букв на похожие Unicode-символы, чтобы каждое "
        "сообщение бота было уникальным (ссылки и HTML-теги не трогаются).\n\n"
        f"Статус: <b>{'включена 🟢' if enabled else 'выключена 🔴'}</b>\n"
        f"Режим: <b>{'жёсткий' if mode == 'hard' else 'лёгкий'}</b>"
    )


def _uniq_kb(bid: int, tid: int, content: dict) -> InlineKeyboardMarkup:
    enabled = bool(content.get("uniq_enabled"))
    mode = content.get("uniq_mode") or "hard"
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(
            text="🔴 Выключить" if enabled else "🟢 Включить",
            callback_data=f"uniq_tog:{bid}:{tid}",
        )
    )
    b.row(
        InlineKeyboardButton(
            text=f"Режим: {'жёсткий' if mode == 'hard' else 'лёгкий'}",
            callback_data=f"uniq_mode:{bid}:{tid}",
        )
    )
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"std_open:{bid}:{tid}"))
    return b.as_markup()


async def _show_uniq(callback: CallbackQuery, bid: int, template: dict) -> None:
    await callback.message.edit_text(
        _uniq_text(template["content"]),
        reply_markup=_uniq_kb(bid, template["id"], template["content"]),
    )


@router.callback_query(F.data.startswith("std_act:"))
async def std_action(callback: CallbackQuery) -> None:
    field = callback.data.split(":")[3]
    res = _resolve(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, field, bot, template = res
    if field in _EDITABLE:
        await _show_field(callback, bid, template, field)
        await callback.answer()
        return
    if field == "uniq":
        await _show_uniq(callback, bid, template)
        await callback.answer()
        return
    if field == "tcode":
        await _show_code(callback, bid, template)
        await callback.answer()
        return
    await callback.answer("🚧 В разработке", show_alert=True)


# --------------------------------------------------- код шаблона (шеринг)
def _code_kb(bid: int, tid: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(
            text="🔄 Обновить код", callback_data=f"tcode_new:{bid}:{tid}"
        )
    )
    b.row(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"std_open:{bid}:{tid}"))
    return b.as_markup()


async def _show_code(callback: CallbackQuery, bid: int, template: dict) -> None:
    code = template.get("share_code")
    if not code:
        code = secrets.token_urlsafe(6)
        set_template_share_code(template["id"], code)
    await callback.message.edit_text(
        "⚙️ <b>Код шаблона</b>\n\n"
        "Передайте этот код другому владельцу — он сможет добавить копию "
        "шаблона через «📥 Добавить по коду».\n\n"
        f"<code>{escape(code)}</code>",
        reply_markup=_code_kb(bid, template["id"]),
    )


@router.callback_query(F.data.startswith("tcode_new:"))
async def code_regen(callback: CallbackQuery) -> None:
    res = _resolve_bt(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, template = res
    set_template_share_code(tid, secrets.token_urlsafe(6))
    await _show_code(callback, bid, get_template(tid))
    await callback.answer("Код обновлён 🔄")


def _resolve_bt(callback: CallbackQuery) -> tuple[int, int, dict] | None:
    """Разбор callback prefix:bid:tid с проверкой владения."""
    parts = callback.data.split(":")
    bid, tid = int(parts[1]), int(parts[2])
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        return None
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        return None
    return bid, tid, template


# --------------------------------------------------- добавить по коду
@router.callback_query(F.data.startswith("tpl_addcode:"))
async def add_by_code(callback: CallbackQuery, state: FSMContext) -> None:
    bid = int(callback.data.split(":")[1])
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    await state.set_state(TemplateEdit.waiting_for_code)
    await state.update_data(bid=bid)
    await remember_anchor(callback, state)
    await callback.message.edit_text(
        "📥 Пришлите код шаблона, которым с вами поделились:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Отмена", callback_data=f"template:{bid}")]
            ]
        ),
    )
    await callback.answer()


@router.message(TemplateEdit.waiting_for_code, F.text)
async def code_save(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    bid = data.get("bid")
    code = message.text.strip()
    src = get_template_by_share_code(code)
    if src is None:
        bot = get_bot(bid) if bid else None
        templates = _ensure_templates(message.from_user.id) if bot else []
        await edit_anchor(
            message,
            data,
            "❌ Шаблон с таким кодом не найден.\n\n📋 <b>Меню шаблонов:</b>",
            _menu_kb(bot, templates) if bot else None,
        )
        return
    # создаём собственную копию шаблона у текущего владельца
    new_id = create_template(
        message.from_user.id, src["name"], src["kind"], src["content"]
    )
    if bid:
        set_bot_template(bid, new_id)
    bot = get_bot(bid) if bid else None
    templates = _ensure_templates(message.from_user.id) if bot else []
    await edit_anchor(
        message,
        data,
        "✅ Шаблон добавлен!\n\n📋 <b>Меню шаблонов:</b>",
        _menu_kb(bot, templates) if bot else None,
    )


@router.callback_query(F.data.startswith("uniq_tog:"))
async def uniq_toggle(callback: CallbackQuery) -> None:
    _, bid_s, tid_s = callback.data.split(":")
    bid, tid = int(bid_s), int(tid_s)
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    update_template_content(tid, "uniq_enabled", not template["content"].get("uniq_enabled"))
    await _show_uniq(callback, bid, get_template(tid))
    await callback.answer()


@router.callback_query(F.data.startswith("uniq_mode:"))
async def uniq_switch_mode(callback: CallbackQuery) -> None:
    _, bid_s, tid_s = callback.data.split(":")
    bid, tid = int(bid_s), int(tid_s)
    bot = get_bot(bid)
    if not owns(callback.from_user.id, bot):
        await callback.answer("Бот не найден.", show_alert=True)
        return
    template = get_template(tid)
    if template is None or template["owner_id"] != callback.from_user.id:
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    new_mode = "light" if (template["content"].get("uniq_mode") or "hard") == "hard" else "hard"
    update_template_content(tid, "uniq_mode", new_mode)
    await _show_uniq(callback, bid, get_template(tid))
    await callback.answer()


@router.callback_query(F.data.startswith("fld_edit:"))
async def field_edit(callback: CallbackQuery, state: FSMContext) -> None:
    res = _resolve(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, field, bot, template = res
    await state.set_state(TemplateEdit.waiting_for_text)
    await state.update_data(bid=bid, tid=tid, field=field)
    await remember_anchor(callback, state)
    if field == "name":
        hint = "Пришлите новое название шаблона:"
    elif field in _BUTTON_FIELDS:
        hint = f"Пришлите подпись кнопки «{_EDITABLE[field]}»:"
    else:
        hint = (
            f"Пришлите новый текст для «{_EDITABLE[field]}».\n\n"
            "Можно с HTML-разметкой (<b>, <i>, <a> …)."
        )
    await callback.message.edit_text(
        f"✏️ {hint}",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Отмена", callback_data=f"std_act:{bid}:{tid}:{field}")]
            ]
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("fld_clr:"))
async def field_clear(callback: CallbackQuery) -> None:
    res = _resolve(callback)
    if res is None:
        await callback.answer("Не найдено.", show_alert=True)
        return
    bid, tid, field, bot, template = res
    update_template_content(tid, field, "")
    await _show_field(callback, bid, get_template(tid), field)
    await callback.answer("Очищено 🗑")


@router.message(TemplateEdit.waiting_for_text, F.text)
async def field_save(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    bid, tid, field = data.get("bid"), data.get("tid"), data.get("field")
    if tid is None or field is None:
        return
    if field == "name":
        rename_template(tid, message.text.strip()[:60])
    elif field in _BUTTON_FIELDS:
        # подпись кнопки — без HTML
        update_template_content(tid, field, message.text.strip()[:64])
    else:
        # текст сообщения — «как есть», с HTML-разметкой
        update_template_content(tid, field, message.html_text or message.text)
    template = get_template(tid)
    if template is None:
        return
    has_value = bool(_field_value(field, template).strip())
    await edit_anchor(
        message,
        data,
        _field_text(field, template),
        _field_kb(bid, tid, field, has_value),
    )


@router.callback_query(F.data.startswith("tpl_soon:"))
async def not_ready(callback: CallbackQuery) -> None:
    await callback.answer("🚧 В разработке", show_alert=True)
