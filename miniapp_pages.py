"""
Модель страниц мини-аппа стандартного шаблона.

Раньше это был отдельный бот-конструктор (miniapp_bot). Теперь его модель
живёт здесь и используется сразу в двух местах:

  • handlers/template.py — редактор шаблона в менеджере («📱 Страницы
    мини-апп» внутри стандартного шаблона);
  • web/app.py + web/miniapp.html — рендер самой страницы мини-аппа.

Значения полей хранятся в JSON-content шаблона (таблица templates):
  • основной текст страницы — в исторических ключах page_main / page_code /
    page_2fa / page_success (их читает и web, и рантайм дочернего бота);
  • остальные поля — в ключах mp_<страница>_<поле>;
  • оформление — bg / blur / ui_color / ui_color_name.
"""

from __future__ import annotations

# (поле, подпись в карточке, ключ в content) — в порядке вывода.
PAGES: dict[str, dict] = {
    "main": {
        "title": "👋 Главная страница",
        "fields": [
            ("emoji", "😀 Эмодзи", "mp_main_emoji"),
            ("button", "💬 Текст кнопки", "mp_main_button"),
            ("waiting", "💬 Текст ожидания кода", "mp_main_waiting"),
            ("text", "💬 Текст на странице", "page_main"),
        ],
    },
    "code": {
        "title": "🔑 Страница ввода кода",
        "fields": [
            ("emoji", "😀 Эмодзи", "mp_code_emoji"),
            ("button", "💬 Текст кнопки", "mp_code_button"),
            ("text", "💬 Текст на странице", "page_code"),
            ("wrong", "🚫 Текст неверного кода", "mp_code_wrong"),
        ],
    },
    "twofa": {
        "title": "🔒 Страница с вводом 2ФА",
        "fields": [
            ("emoji", "😀 Эмодзи", "mp_2fa_emoji"),
            ("button", "💬 Текст кнопки", "mp_2fa_button"),
            ("placeholder", "💬 Текст в поле ввода 2ФА", "mp_2fa_placeholder"),
            ("hint", "💡 Текст подсказки ввода", "mp_2fa_hint"),
            ("text", "💬 Текст на странице", "page_2fa"),
        ],
    },
    "success": {
        "title": "🚀 Страница успешной авторизации",
        "fields": [
            ("emoji", "😀 Эмодзи", "mp_success_emoji"),
            ("button", "💬 Текст кнопки", "mp_success_button"),
            ("text", "💬 Текст на странице", "page_success"),
        ],
    },
}

# Значения по умолчанию (как на исходных скриншотах конструктора).
DEFAULTS: dict[str, str] = {
    "mp_main_emoji": "👋",
    "mp_main_button": "Подтвердить",
    "mp_main_waiting": "Ожидайте, не выходите!",
    "page_main": (
        "Нужно подтвердить, что вы настоящий человек, "
        "нажмите на кнопку ниже для начала!"
    ),
    "mp_code_emoji": "🔐",
    "mp_code_button": "Узнать код",
    "mp_code_wrong": (
        "❌ Вы ввели неверный код! Пожалуйста, перейдите по кнопке ниже, "
        "посмотрите код и затем введите его на клавиатуре ниже ⌨️"
    ),
    "page_code": "Введите 5-значный код, который мы вам только что отправили!",
    "mp_2fa_emoji": "🙈",
    "mp_2fa_button": "Проверить",
    "mp_2fa_placeholder": "Ваш пароль",
    "mp_2fa_hint": "Подсказка",
    "page_2fa": (
        "Вы ввели верный код, но у вас установлен облачный пароль, "
        "введите его в поле ниже!"
    ),
    "mp_success_emoji": "🎉",
    "mp_success_button": "Ок",
    "page_success": (
        "Вы сделали все правильно! Ваше место в очереди 15. "
        "Ожидайте, мы вам напишем!"
    ),
}

# Палитра цвета интерфейса: (id, подпись с emoji, HEX для web-мини-аппа).
COLORS: list[tuple[str, str, str]] = [
    ("white", "⚪ Белый", "#ffffff"),
    ("black", "⚫ Чёрный", "#000000"),
    ("green", "🟢 Зелёный", "#4caf50"),
    ("blue", "🔵 Синий", "#2196f3"),
    ("red", "🔴 Красный", "#f44336"),
    ("purple", "🟣 Фиолетовый", "#9c27b0"),
    ("yellow", "🟡 Жёлтый", "#ffeb3b"),
    ("pink", "🌸 Розовый", "#e91e63"),
    ("lightblue", "💙 Голубой", "#03a9f4"),
    ("default", "🎨 Стандартный", ""),
]
COLOR_BY_ID: dict[str, tuple[str, str]] = {
    cid: (label, hexv) for cid, label, hexv in COLORS
}

# Пресеты блюра (px) для быстрых кнопок.
BLUR_PRESETS = [0, 4, 8, 16, 24, 50]


def value(content: dict, key: str) -> str:
    """Текущее значение поля: из content, иначе значение по умолчанию."""
    val = content.get(key)
    if val is None or val == "":
        return DEFAULTS.get(key, "")
    return str(val)


def resolved_pages(content: dict) -> dict[str, dict[str, str]]:
    """Все страницы со значениями полей (с подстановкой дефолтов).

    Возвращает {page: {field_id: value}} — удобно отдавать в web-мини-апп.
    """
    out: dict[str, dict[str, str]] = {}
    for page, spec in PAGES.items():
        out[page] = {fid: value(content, key) for fid, _label, key in spec["fields"]}
    return out
