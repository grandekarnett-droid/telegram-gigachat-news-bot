import os
import re
import sys
import html
import json
import time
import uuid
import random
import mimetypes
from pathlib import Path

import requests
import feedparser
import urllib3

from http_retry import request_with_retries, run_with_network_retries

_ENV_FILE = Path(__file__).resolve().parent / ".env"


def _load_env_file() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    if _ENV_FILE.is_file():
        # utf-8-sig: BOM не попадает в значения; override: .env важнее переменных Windows
        load_dotenv(_ENV_FILE, encoding="utf-8-sig", override=True)


def _ascii_env_value(name: str, default: str = "") -> str:
    """HTTP-заголовки требуют latin-1; убираем случайную кириллицу/BOM из .env."""
    raw = os.getenv(name, default) or ""
    return "".join(c for c in raw.strip() if ord(c) < 128)


def _int_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        v = int(raw)
        return v if v >= 0 else default
    except ValueError:
        return default


_load_env_file()

from telegram_agent import (
    run_telegram_agent,
    format_candidate,
    load_simple_history,
    append_simple_history,
)
from telegram_web_parser import fetch_top_posts_from_web

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ===================== НАСТРОЙКИ =====================
# Секреты: файл .env в каталоге проекта (см. .env.example), перекрывает среду Windows.
TELEGRAM_TOKEN = _ascii_env_value("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = _ascii_env_value("TELEGRAM_CHAT_ID")
GIGACHAT_AUTH_KEY = _ascii_env_value("GIGACHAT_AUTH_KEY")
SCOPE = _ascii_env_value("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")

RSS_SOURCES = [
    "https://habr.com/ru/rss/news/",
    "https://habr.com/ru/rss/hubs/artificial_intelligence/",
    "https://vc.ru/rss",
    "https://3dnews.ru/news/rss/",
    "https://ria.ru/export/rss2/index.xml",
]

# Секунд между циклами main (переопределение: CHECK_INTERVAL в .env; 0 = без паузы).
CHECK_INTERVAL = _int_env("CHECK_INTERVAL", 45)
GIGACHAT_TOKEN_RETRY_SEC = _int_env("GIGACHAT_TOKEN_RETRY_SEC", 60)
# Уже опубликованные ссылки RSS / id постов TG — не повторять (ищем новые).
HISTORY_FILE = "bot_history.txt"
TG_HISTORY_FILE = "telegram_history.txt"
TEMP_IMG = "gigachat_news.jpg"
TEMP_TG_ANIM_PREFIX = "tg_web_anim_"
TEMP_TG_PHOTO_PREFIX = "tg_web_photo_"
USE_REAL_RSS_IMAGE = False

TG_SESSION_NAME = os.getenv("TG_SESSION_NAME", "tg_agent_session")
TG_API_ID = os.getenv("TG_API_ID", "")
TG_API_HASH = os.getenv("TG_API_HASH", "")
TG_DISCOVERY_KEYWORDS = [
    "ai",
    "искусственный интеллект",
    "it",
    "технологии",
    "ркн",
    "роскомнадзор",
]
TG_LOOKBACK_HOURS = 168
TG_MAX_CHANNELS = 20
TG_TOP_N = 5
# Пауза между постами из одного топа TG (секунды). По умолчанию 60–120 мин; для теста в .env: 5 и 10.
_tg_space_lo = _int_env("TG_POST_SPACING_MIN_SEC", 60 * 60)
_tg_space_hi = _int_env("TG_POST_SPACING_MAX_SEC", 120 * 60)
TG_POST_SPACING_MIN_SEC = min(_tg_space_lo, _tg_space_hi)
TG_POST_SPACING_MAX_SEC = max(_tg_space_lo, _tg_space_hi)
# Сколько слотов в топе стараться отдать постам с GIF/видео (остальное — фото). Не больше TG_TOP_N.
TG_WEB_MIN_ANIMATION_IN_TOP = 2
TG_MIN_REACTIONS = 0
ENABLE_TELEGRAM_AGENT = False
ENABLE_TELEGRAM_WEB_PARSER = True
# Публичные каналы: только юзернейм (тег), без URL — бот сам откроет https://t.me/s/<юзернейм>
TG_WEB_CHANNELS = [
    "tproger",
    "habr_com_news",
    "habr_com",
    "xakep_ru",
    "igromania",
    "iphonesru",
    "rozetked",
    "addmeto",
    "banksta",
    "GPTMainNews",
    "hiaimedia",
    "chatgptv",
]
TG_WEB_TOPIC_KEYWORDS = {
    "ai_it": [
        "ai",
        "ии",
        "искусственный интеллект",
        "машинное обучение",
        "машинн",
        "нейросети",
        "нейросеть",
        "llm",
        "gpt",
        "chatgpt",
        "openai",
        "it",
        "айти",
        "технологии",
        "техно",
        "разработка",
        "программирование",
    ],
    "rkn": [
        "ркн",
        "роскомнадзор",
        "блокировк",
        "реестр",
        "ограничени",
        "штраф",
    ],
}
RSS_TOPIC_KEYWORDS = {
    "ai_it": [
        "искусственный интеллект",
        "машинное обучение",
        "нейросеть",
        "нейросети",
        "llm",
        "gpt",
        "chatgpt",
        "openai",
        "большая языковая модель",
        "генеративн",
        "it",
        "айти",
        "технолог",
        "интернет",
        "кибер",
        "роскомсвоб",
    ],
    "rkn": [
        "роскомнадзор",
        "ркн",
        "реестр запрещ",
        "блокировк",
        "ограничение доступа",
        "замедление трафика",
    ],
}

# Надёжный сервис для картинок‑заглушек
PLACEHOLDER_IMG_URL = "https://picsum.photos/1200/675?random=1"

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

# Фильтр нежелательных тем
SKIP_PATTERNS = [
    r"\bвсу\b", r"\bсво\b", r"\bконтрактак?\b", r"\bконтратака\b",
    r"\bобстрел\b", r"\bудар\b", r"\bдрон\b", r"\bбеспилотник\b",
    r"\bбоев", r"\bпогиб", r"\bубит", r"\bликвидир", r"\bпотер[ьи]\b",
    r"\bармия\b", r"\bминобороны\b", r"\bтеракт\b", r"\bтеррор",
    r"\bэкстрем", r"\bсуицид\b", r"\bнаркот", r"\bпорн", r"\bподдельн.*документ",
]

# Реклама, «сервисы» утечек, явные призывы перейти по ссылке (целиком пост)
PROMO_SKIP_PATTERNS = [
    r"найден\s+сервис\s+для\s+поиска\s+слитых",
    r"поиск\s+слитых\s+данных\s+о\s+пользовател",
    r"проверить\s+(свои\s+)?данные\s+(можно\s+)?по\s+(этой\s+)?ссылк",
    r"проверьте\s+(свои\s+)?данные\s+по\s+ссылк",
    r"утечк[аи]\s+из\s+баз\s+и\s+провер",
    r"партнёрск(ий|ая|ое|ие)\s+материал",
    r"промокод\s*[:—\-]",
    r"скидк[аи]\s+\d+\s*%.*промо",
    r"реферальн(ая|ую|ой)\s+ссылк",
    r"подпишись\s+на\s+канал\s+в\s+max\b",
    r"мы\s+в\s+max\b",
    r"поддержите?\s+канал\s+голосами",
    r"\bв\s+max\b.*(голос|канал)",
    r"\bпредзаказ\w*\b",
    r"оформить\s+предварительн\w+\s+заказ",
    r"стоимость\s+возраст[её]т",
    r"\bреклама\b.*\bинн\b",
    r"\bип\s+[А-ЯA-ZЁ][^,\n]{1,60}\b.*\bинн\b",
]

# URL и t.me в тексте публикации (убираем из вывода)
_PUBLICATION_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s\)\]<>\"']+|"
    r"(?<![\w/])(?:t\.me|telegram\.me)/[^\s\)\]<>\"']+",
    re.IGNORECASE,
)
_PUBLICATION_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_])@[A-Za-z][A-Za-z0-9_]{3,31}\b")
_SKIP_PUBLICATION_LINE_RES = [
    re.compile(r"^подпис(?:аться|ывайся|ьтесь)\b", re.IGNORECASE),
    re.compile(r"^подписывайся\s+на\s+", re.IGNORECASE),
    re.compile(r"^источник\s*:", re.IGNORECASE),
    re.compile(r"^реклама\s*$", re.IGNORECASE),
    re.compile(r"^спонсорск", re.IGNORECASE),
    re.compile(r"^мы\s+в\s+max\b", re.IGNORECASE),
    re.compile(r"^поддержите?\s+канал\s+голосами", re.IGNORECASE),
    re.compile(r"^в\s+max\b", re.IGNORECASE),
    re.compile(r"^реклама\b.*\bинн\b", re.IGNORECASE),
]

# ===================== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ =====================
def log(msg: str) -> None:
    print(f"[BOT] {msg}", flush=True)

def cleanup_temp_image(path: str | None) -> None:
    try:
        if path and os.path.exists(path):
            os.remove(path)
            log(f"Удалён временный файл: {path}")
    except Exception as e:
        log(f"Ошибка удаления временного файла: {e}")


def load_history() -> set:
    if not os.path.exists(HISTORY_FILE):
        return set()
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return {line.strip() for line in f if line.strip()}
    except Exception as e:
        log(f"Ошибка чтения history: {e}")
        return set()


def append_history(link: str) -> None:
    try:
        with open(HISTORY_FILE, "a", encoding="utf-8") as f:
            f.write(link + "\n")
        log("Ссылка записана в history")
    except Exception as e:
        log(f"Ошибка записи history: {e}")


def strip_html(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()

def normalize_title(title: str) -> str:
    title = strip_html(title)
    title = title.replace('"', "").replace("«", "").replace("»", "")
    title = re.sub(r"\s+", " ", title).strip(" -—:;,.")
    return title

def contains_skip_topic(text: str) -> bool:
    lowered = (text or "").lower()
    if any(re.search(pattern, lowered) for pattern in SKIP_PATTERNS):
        return True
    return any(re.search(pattern, lowered) for pattern in PROMO_SKIP_PATTERNS)


def sanitize_publication_plain_text(text: str) -> str:
    """
    Убирает из готового текста поста: URL, @каналы, подписи источника и типичные CTA «по ссылке»,
    чтобы публикация не выдавала источник и не вела наружу.
    """
    if not (text or "").strip():
        return ""
    lines_out: list[str] = []
    for line in (text or "").split("\n"):
        raw = line.strip()
        if not raw:
            lines_out.append("")
            continue
        if any(p.match(raw) for p in _SKIP_PUBLICATION_LINE_RES):
            continue
        s = _PUBLICATION_URL_RE.sub("", raw)
        s = _PUBLICATION_MENTION_RE.sub("", s)
        s = re.sub(r"\s*по\s+этой\s+ссылке\s*\.?", " ", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*перейд[иь]те\s+по\s+ссылке\s*\.?", " ", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*забираем\s+[^.]*\s*[—\-]\s*тут\b", " ", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*[—\-]\s*тут\s*\.?\s*$", "", s, flags=re.IGNORECASE)
        s = re.sub(r"\s{2,}", " ", s).strip(" ,.;:")
        if s:
            lines_out.append(s)
    out = "\n".join(lines_out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    out = _strip_duplicate_leading_block(out)
    return out


def _strip_duplicate_leading_block(text: str) -> str:
    """Если первые два абзаца совпадают (частая ошибка модели) — оставляем один."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    if len(blocks) < 2:
        return text
    a = re.sub(r"\s+", " ", blocks[0]).replace("**", "").strip().lower()
    b = re.sub(r"\s+", " ", blocks[1]).replace("**", "").strip().lower()
    if a == b and a:
        rest = "\n\n".join(blocks[1:])
        return rest.strip()
    return text


def preprocess_source_text_for_model(text: str) -> str:
    """Чистит сырой текст до GigaChat: без ссылок и @каналов, чтобы модель их не копировала."""
    return sanitize_publication_plain_text(text)


def find_target_topic_keyword(text: str, topic_keywords: dict[str, list[str]]) -> tuple[bool, str]:
    lowered = (text or "").lower()
    if not lowered:
        return False, ""
    for words in topic_keywords.values():
        for word in words:
            if word in lowered:
                return True, word
    return False, ""

def sanitize_gigachat_noise(text: str) -> str:
    """Убирает |, лишние разделители и пустые строки-мусор из ответа модели."""
    if not text:
        return ""
    lines: list[str] = []
    for line in text.split("\n"):
        raw = line.strip()
        if not raw:
            lines.append("")
            continue
        # «Пустая» markdown-разметка: строка только из звёздочек
        if re.fullmatch(r"\*+", raw):
            continue
        if raw in {"|", "-", "—", "·", "•"}:
            continue
        if re.fullmatch(r"[|\s·•\-\—]+", raw):
            continue
        raw = re.sub(r"^\|\s*", "", raw)
        raw = re.sub(r"\s*\|\s*$", "", raw)
        raw = re.sub(r"\s*\|\s*", " ", raw)
        lines.append(raw)
    out = "\n".join(lines)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out


def _is_only_asterisks(s: str) -> bool:
    s = (s or "").strip()
    return bool(s) and bool(re.fullmatch(r"\*+", s))


def _strip_unpaired_double_asterisks(s: str) -> str:
    """
    Убирает непарные ** (частая ошибка моделей: «слово**» без открытия).
    Валидные пары **текст** оставляет как есть.
    """
    if not s:
        return ""
    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        if i + 1 < n and s[i : i + 2] == "**":
            j = s.find("**", i + 2)
            if j == -1:
                i += 2
                continue
            inner = s[i + 2 : j]
            if not inner.strip():
                i = j + 2
                continue
            out.append(s[i : j + 2])
            i = j + 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def html_escape_with_bold_markers(segment: str) -> str:
    """Текст с фрагментами **слово** -> HTML, остальное экранируется."""
    if not segment:
        return ""
    # Убираем строки, где модель оставила одни ** между абзацами
    segment = "\n".join(
        ln for ln in segment.split("\n") if ln.strip() and not _is_only_asterisks(ln)
    )
    if not segment.strip():
        return ""
    segment = _strip_unpaired_double_asterisks(segment)
    parts = re.split(r"(\*\*[^*]+\*\*)", segment)
    chunks: list[str] = []
    for p in parts:
        if not p:
            continue
        if _is_only_asterisks(p):
            continue
        m = re.fullmatch(r"\*\*([^*]+)\*\*", p.strip())
        if m:
            inner = m.group(1).strip()
            if inner:
                chunks.append(f"<b>{html.escape(inner)}</b>")
        else:
            chunks.append(html.escape(p))
    joined = "".join(chunks)
    # На случай остаточных ** в экранированных кусках
    joined = joined.replace("**", "")
    return joined


def finalize_rss_post_html(plain: str) -> str:
    """Первый абзац — заголовок жирным; дальше абзацы с **ключами** -> <b>."""
    plain = sanitize_publication_plain_text(plain)
    plain = sanitize_gigachat_noise(plain)
    plain = _strip_unpaired_double_asterisks(plain)
    if not plain:
        return ""
    parts = plain.split("\n", 1)
    title = parts[0].strip().replace("**", "").strip()
    body = parts[1].strip() if len(parts) > 1 else ""
    blocks = [
        b.strip()
        for b in re.split(r"\n\s*\n", body)
        if b.strip() and not _is_only_asterisks(b.strip())
    ]
    out: list[str] = [f"<b>{html.escape(title)}</b>"]
    for block in blocks:
        out.append(html_escape_with_bold_markers(block))
    return "\n\n".join(out)


def ensure_file_is_image(path: str) -> bool:
    if not path or not os.path.exists(path):
        return False
    try:
        if os.path.getsize(path) < 1024:
            return False
    except Exception:
        return False
    mime_type, _ = mimetypes.guess_type(path)
    if mime_type and mime_type.startswith("image/"):
        return True
    ext = os.path.splitext(path)[1].lower()
    return ext in [".jpg", ".jpeg", ".png", ".webp"]

def clean_generated_text(text: str) -> str:
    """Plain text для RSS: без HTML; **ключ** сохраняются для finalize_rss_post_html."""
    text = text.replace("#", "")
    text = text.replace("«", "").replace("»", "").replace('"', "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    lines = text.split("\n")
    cleaned = []
    bullet_count = 0
    for line in lines:
        line = line.strip()
        line = re.sub(r"^Заголовок:\s*", "", line, flags=re.IGNORECASE)
        line = re.sub(r"^[-—](\S)", r"- \1", line)
        if line in {"-", "—", "|"}:
            continue
        if re.fullmatch(r"\|+", line):
            continue
        if re.fullmatch(r"\*+", line):
            continue
        line = re.sub(r"^\|\s*", "", line)
        if line.startswith("- "):
            bullet_count += 1
            if bullet_count > 3:
                continue
        cleaned.append(line)
    fixed = []
    previous_blank = True
    for line in cleaned:
        is_blank = not line.strip()
        if is_blank and previous_blank:
            continue
        fixed.append(line)
        previous_blank = is_blank
    result = "\n".join(fixed).strip()
    return sanitize_gigachat_noise(result)


def _light_clean_tg_web_text(text: str) -> str:
    text = (text or "").replace("#", "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return sanitize_gigachat_noise(text)


def finalize_tg_web_caption_html(plain: str) -> str:
    """Заголовок — жирный; абзацы с **ключами** -> <b>. Без ссылки на источник."""
    plain = sanitize_publication_plain_text(plain)
    plain = _light_clean_tg_web_text(plain)
    plain = _strip_unpaired_double_asterisks(plain)
    if not plain:
        return ""
    blocks = [
        b.strip()
        for b in re.split(r"\n\s*\n", plain)
        if b.strip() and not _is_only_asterisks(b.strip())
    ]
    if not blocks:
        return ""
    title = blocks[0].replace("**", "").strip()
    body_blocks = blocks[1:] if len(blocks) > 1 else []
    parts_out: list[str] = [f"<b>{html.escape(title)}</b>"]
    for block in body_blocks:
        if block.lower().startswith("источник"):
            continue
        if _is_only_asterisks(block):
            continue
        parts_out.append(html_escape_with_bold_markers(block))
    return "\n\n".join(parts_out)


def generate_tg_web_post_with_gigachat(candidate, token) -> str | None:
    log("Пересказ Telegram-поста через GigaChat")
    body = (candidate.text or "").strip() or (getattr(candidate, "topic_fallback_text", "") or "").strip()
    body = preprocess_source_text_for_model(body)
    if not body or len(re.sub(r"\s+", " ", body)) < 40:
        return None
    source_text = f"Текст поста:\n{body}".strip()
    if contains_skip_topic(source_text):
        return None
    system_prompt = (
        "Ты редактор новостного Telegram-канала. Перескажи пост своими словами: факты и смысл сохрани, "
        "дословную копипасту не используй, ничего не выдумывай.\n\n"
        "Формат ответа — plain text без HTML (дальше бот переведёт ** в жирный шрифт в Telegram):\n"
        "Строка 1 — заголовок 8–14 слов, конкретно и по делу (в заголовке не используй ** и эмодзи).\n"
        "Пустая строка.\n"
        "Далее 2–3 абзаца через пустую строку: по 2–4 предложения в абзаце.\n"
        "В каждом абзаце выдели 3–6 важных слов или коротких фраз — только так: открываешь **, сразу слово или фраза без пробела после **, "
        "закрываешь ** (пример: **нейросеть**, **Роскомнадзор**). Запрещено: «слово**» без открывающих **; "
        "не ставь ** в конце предложения отдельно; каждая пара ** должна быть полной.\n"
        "Добавь по одному уместному эмодзи в первый и во второй абзацы (всего 1–3 эмодзи на пост, без спама; под тему текста: 🚀 📱 🔒 и т.п.).\n"
        "Не используй символ |, таблицы, списки с |, решётку #, хештеги и призывы подписаться.\n"
        "Не оставляй отдельную строку из одних звёздочек **.\n"
        "Не добавляй строку «Источник», не указывай @username каналов и не вставляй URL, ссылки, «по ссылке», «— тут» и куда перейти.\n"
        "Не упоминай название канала-источника, число реакций и просмотров — только суть новости."
    )
    user_prompt = f"Исходные данные:\n{source_text}\n\nСделай пересказ по формату выше."
    try:
        for temp, note in [(0.35, "base"), (0.5, "retry")]:
            data = gigachat_chat(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                token=token,
                temperature=temp,
            )
            raw = data["choices"][0]["message"]["content"].strip()
            raw = _light_clean_tg_web_text(raw)
            raw = sanitize_publication_plain_text(raw)
            blocks = [b.strip() for b in re.split(r"\n\s*\n", raw) if b.strip()]
            if len(blocks) >= 2 and len(" ".join(blocks)) >= 120:
                if not contains_skip_topic(raw):
                    log(f"Пересказ TG-web получен ({note})")
                    return raw
        log("GigaChat не дал пересказ для TG-web")
        return None
    except Exception as e:
        log(f"Ошибка пересказа TG-web: {e}")
        return None


def download_tg_animation(url: str) -> str | None:
    if not url:
        return None
    try:
        r = request_with_retries(
            "GET",
            url,
            headers=REQUEST_HEADERS,
            timeout=(15, 90),
            stream=True,
            log=log,
            log_label="TG media",
            verify=False,
        )
        ct = (r.headers.get("Content-Type") or "").lower()
        ext = ".mp4"
        if "gif" in ct:
            ext = ".gif"
        elif "webm" in ct:
            ext = ".webm"
        elif url.lower().endswith(".gif"):
            ext = ".gif"
        path = os.path.abspath(f"{TEMP_TG_ANIM_PREFIX}{uuid.uuid4().hex}{ext}")
        with open(path, "wb") as f:
            for chunk in r.iter_content(8192):
                if chunk:
                    f.write(chunk)
        if not os.path.exists(path) or os.path.getsize(path) < 512:
            try:
                os.remove(path)
            except OSError:
                pass
            return None
        return path
    except Exception as e:
        log(f"Ошибка загрузки GIF/видео: {e}")
        return None


def download_tg_photo(url: str) -> str | None:
    if not url:
        return None
    try:
        r = request_with_retries(
            "GET",
            url,
            headers=REQUEST_HEADERS,
            timeout=(15, 90),
            stream=True,
            log=log,
            log_label="TG media",
            verify=False,
        )
        ct = (r.headers.get("Content-Type") or "").lower()
        ext = ".jpg"
        if "png" in ct:
            ext = ".png"
        elif "webp" in ct:
            ext = ".webp"
        elif "jpeg" in ct or "jpg" in ct:
            ext = ".jpg"
        else:
            lu = url.lower()
            if lu.endswith(".png"):
                ext = ".png"
            elif lu.endswith(".webp"):
                ext = ".webp"
        path = os.path.abspath(f"{TEMP_TG_PHOTO_PREFIX}{uuid.uuid4().hex}{ext}")
        with open(path, "wb") as f:
            for chunk in r.iter_content(8192):
                if chunk:
                    f.write(chunk)
        if not os.path.exists(path) or os.path.getsize(path) < 256:
            try:
                os.remove(path)
            except OSError:
                pass
            return None
        return path
    except Exception as e:
        log(f"Ошибка загрузки фото TG-web: {e}")
        return None


# ===================== GIGACHAT =====================
def get_gigachat_token():
    url = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    headers = {
        "RqUID": str(uuid.uuid4()),
        "Authorization": f"Basic {GIGACHAT_AUTH_KEY}",
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }
    try:
        r = request_with_retries(
            "POST",
            url,
            headers=headers,
            data={"scope": SCOPE},
            verify=False,
            timeout=25,
            log=log,
            log_label="GigaChat OAuth",
        )
        token = r.json().get("access_token")
        if not token:
            log("Токен GigaChat не получен")
            return None
        log("Токен GigaChat получен")
        return token
    except Exception as e:
        log(f"Ошибка получения токена GigaChat: {e}")
        return None

def gigachat_chat(messages, token, temperature=0.35):
    url = "https://gigachat.devices.sberbank.ru/api/v1/chat/completions"
    payload = {"model": "GigaChat", "messages": messages, "temperature": temperature}
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    r = request_with_retries(
        "POST",
        url,
        headers=headers,
        json=payload,
        verify=False,
        timeout=120,
        log=log,
        log_label="GigaChat chat",
    )
    return r.json()


def is_relevant_telegram_text(text: str, token: str) -> bool:
    if not text:
        return False
    check_text = text[:1500]
    system_prompt = (
        "Ты классификатор. Ответь строго одним словом: YES или NO. "
        "YES, если текст относится к темам ИИ, IT, технологии, РКН/Роскомнадзор."
    )
    user_prompt = f"Текст для проверки:\n{check_text}"
    try:
        data = gigachat_chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            token=token,
            temperature=0,
        )
        result = data["choices"][0]["message"]["content"].strip().upper()
        return result.startswith("YES")
    except Exception as e:
        log(f"Ошибка AI-классификации Telegram-текста: {e}")
        return False

def generate_post_text_with_gigachat(news, token):
    log("Генерация текста через GigaChat")
    title = normalize_title(getattr(news, "title", "") or "")
    summary = strip_html(getattr(news, "summary", "") or getattr(news, "description", "") or "")
    source_text = preprocess_source_text_for_model(f"{title}\n\n{summary}".strip())
    if not title or not source_text or contains_skip_topic(source_text):
        return None
    system_prompt = (
        "Ты редактор новостного канала. Нужен плотный читаемый текст: факты, контекст, короткие выводы, без воды.\n\n"
        "Формат строго:\n"
        "1) Заголовок 8–12 слов — конкретика, крючок, без фразы 'Заголовок:' (в заголовке не используй **).\n"
        "2) Пустая строка.\n"
        "3) Абзац 1 — 2–3 предложения: что произошло, где, кто, цифры/статусы. Можно 1 уместный эмодзи.\n"
        "4) Пустая строка.\n"
        "5) Абзац 2 — 2–3 предложения: последствия, реакция, что дальше, почему важно.\n"
        "6) Пустая строка.\n"
        "7) Блок 'Мнение' — 1–3 пункта. Каждый пункт начинается с '- ' и содержит короткое осмысленное предложение.\n\n"
        "Во всех абзацах и пунктах мнения (кроме заголовка) выдели 3–8 важных слов или коротких фраз, "
        "обернув каждую в **двойные звёздочки** (пример: **ИИ**, **санкции**).\n\n"
        "Запреты: не оставляй отдельную строку из одних **; не используй символ | и таблицы; не вставляй одиночные тире строкой; не сливай слова; "
        "не повторяй заголовок; не используй # и хештеги; не выдумывай факты; не вставляй URL и ссылки; не указывай @username и «куда перейти»."
    )
    user_prompt = f"Исходные данные новости:\n{source_text}\n\nСделай готовый пост по формату выше."
    try:
        for temp, note in [(0.35, "base"), (0.55, "retry")]:
            data = gigachat_chat(
                messages=[{"role": "system", "content": system_prompt},
                          {"role": "user", "content": user_prompt}],
                token=token,
                temperature=temp,
            )
            text = data["choices"][0]["message"]["content"].strip()
            text = clean_generated_text(text)
            text = sanitize_publication_plain_text(text)
            non_empty = [line.strip() for line in text.split("\n") if line.strip()]
            if len(non_empty) >= 4 and len(" ".join(non_empty)) >= 200:
                if not contains_skip_topic(text):
                    log(f"Текст получен ({note})")
                    return finalize_rss_post_html(text)
        log("GigaChat не дал качественный текст")
        return None
    except Exception as e:
        log(f"Ошибка генерации текста: {e}")
        return None

# ===================== РАБОТА С ИЗОБРАЖЕНИЯМИ =====================
def extract_real_image_url(news):
    try:
        if hasattr(news, "enclosures") and news.enclosures:
            for enc in news.enclosures:
                href = enc.get("href")
                enc_type = enc.get("type", "")
                if href and "image" in enc_type:
                    return href
        if hasattr(news, "media_content") and news.media_content:
            for item in news.media_content:
                url = item.get("url")
                if url:
                    return url
        if hasattr(news, "links") and news.links:
            for item in news.links:
                href = item.get("href")
                if href and item.get("type", "").startswith("image/"):
                    return href
        summary = getattr(news, "summary", "")
        if summary and 'src="' in summary:
            match = re.search(r'src="([^"]+)"', summary)
            if match:
                return match.group(1)
    except Exception as e:
        log(f"Ошибка извлечения URL фото: {e}")
    return None

def get_real_image(news):
    log("Попытка взять реальное фото из RSS")
    url = extract_real_image_url(news)
    if not url:
        return None
    try:
        r = request_with_retries(
            "GET",
            url,
            headers=REQUEST_HEADERS,
            timeout=(10, 30),
            stream=True,
            log=log,
            log_label="RSS image",
            verify=False,
        )
        if "image" not in r.headers.get("Content-Type", "").lower():
            return None
        with open(TEMP_IMG, "wb") as f:
            for chunk in r.iter_content(8192):
                if chunk:
                    f.write(chunk)
        if ensure_file_is_image(TEMP_IMG):
            return os.path.abspath(TEMP_IMG)
    except Exception as e:
        log(f"Ошибка скачивания реального фото: {e}")
    return None

def get_placeholder_image():
    log("Загрузка картинки-заглушки")
    url = f"{PLACEHOLDER_IMG_URL}&_={uuid.uuid4()}"
    try:
        r = request_with_retries(
            "GET",
            url,
            headers=REQUEST_HEADERS,
            timeout=(10, 30),
            stream=True,
            log=log,
            log_label="placeholder img",
            verify=False,
        )
        with open(TEMP_IMG, "wb") as f:
            for chunk in r.iter_content(8192):
                if chunk:
                    f.write(chunk)
        if ensure_file_is_image(TEMP_IMG):
            return os.path.abspath(TEMP_IMG)
    except Exception as e:
        log(f"Ошибка загрузки заглушки: {e}")
    return None

# ===================== ОТПРАВКА В TELEGRAM =====================
def send_to_telegram(
    text: str,
    image_path: str | None = None,
    animation_path: str | None = None,
) -> bool:
    # Telegram ограничивает подпись к фото/анимации 1024 символами
    if len(text) > 1024:
        text = text[:1021] + "..."
        log("Текст обрезан до 1024 символов")

    api_url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/"
    try:
        if animation_path and os.path.exists(animation_path):

            def _send_animation():
                with open(animation_path, "rb") as anim_file:
                    files = {"animation": anim_file}
                    data = {"chat_id": TELEGRAM_CHAT_ID, "caption": text, "parse_mode": "HTML"}
                    r = requests.post(
                        api_url + "sendAnimation", data=data, files=files, timeout=120, verify=False
                    )
                    r.raise_for_status()
                    return r

            run_with_network_retries(_send_animation, log=log, log_label="Telegram sendAnimation")
            log("GIF/видео с подписью отправлено")
            return True
        if image_path and os.path.exists(image_path):

            def _send_photo():
                with open(image_path, "rb") as photo_file:
                    files = {"photo": photo_file}
                    data = {"chat_id": TELEGRAM_CHAT_ID, "caption": text, "parse_mode": "HTML"}
                    r = requests.post(
                        api_url + "sendPhoto", data=data, files=files, timeout=120, verify=False
                    )
                    r.raise_for_status()
                    return r

            run_with_network_retries(_send_photo, log=log, log_label="Telegram sendPhoto")
            log("Фото с подписью отправлено")
            return True
        data = {"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
        request_with_retries(
            "POST",
            api_url + "sendMessage",
            data=data,
            timeout=45,
            log=log,
            log_label="Telegram API",
            verify=False,
        )
        log("Текстовое сообщение отправлено")
        return True
    except Exception as e:
        log(f"Ошибка отправки в Telegram: {e}")
        if animation_path and os.path.exists(animation_path):
            try:

                def _send_video():
                    with open(animation_path, "rb") as anim_file:
                        files = {"video": anim_file}
                        data = {"chat_id": TELEGRAM_CHAT_ID, "caption": text, "parse_mode": "HTML"}
                        r = requests.post(
                            api_url + "sendVideo", data=data, files=files, timeout=120, verify=False
                        )
                        r.raise_for_status()
                        return r

                run_with_network_retries(_send_video, log=log, log_label="Telegram sendVideo")
                log("Отправлено как video (fallback)")
                return True
            except Exception as e2:
                log(f"Fallback sendVideo не удался: {e2}")
            try:
                data = {"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML"}
                request_with_retries(
                    "POST",
                    api_url + "sendMessage",
                    data=data,
                    timeout=45,
                    log=log,
                    log_label="Telegram API",
                    verify=False,
                )
                log("Медиа не отправилось, отправлен только текст")
                return True
            except Exception as e3:
                log(f"Отправка только текста не удалась: {e3}")
        return False

# ===================== RSS =====================
def get_news():
    history = load_history()
    sources = RSS_SOURCES[:]
    random.shuffle(sources)
    for src in sources:
        try:
            log(f"Проверяю источник: {src}")
            feed = feedparser.parse(src)
            if not feed.entries:
                continue
            for news in feed.entries[:10]:
                link = getattr(news, "link", "").strip()
                title = getattr(news, "title", "").strip()
                if not link or not title or link in history:
                    continue
                source_text = " ".join([
                    getattr(news, "title", "") or "",
                    getattr(news, "summary", "") or "",
                    getattr(news, "description", "") or "",
                ])
                source_text = strip_html(source_text)
                if contains_skip_topic(source_text):
                    append_history(link)
                    continue
                is_target, matched_keyword = find_target_topic_keyword(source_text, RSS_TOPIC_KEYWORDS)
                if not is_target:
                    append_history(link)
                    continue
                log(f"RSS-тема подтверждена по ключу: {matched_keyword}")
                return news
        except Exception as e:
            log(f"Ошибка RSS {src}: {e}")
    return None


def sleep_between_top_posts() -> None:
    """Пауза между постами из топа TG (см. TG_POST_SPACING_*). При 0 — без ожидания."""
    lo, hi = TG_POST_SPACING_MIN_SEC, TG_POST_SPACING_MAX_SEC
    if hi < lo:
        lo, hi = hi, lo
    if hi <= 0:
        return
    delay = random.randint(max(0, lo), max(0, hi))
    if delay <= 0:
        return
    log(f"Пауза до следующего поста из топа: {delay // 60} мин ({delay} с)")
    time.sleep(delay)


def publish_top_telegram_posts(token: str) -> bool:
    if not ENABLE_TELEGRAM_AGENT:
        return False
    tg_history = load_simple_history(TG_HISTORY_FILE)
    candidates = run_telegram_agent(
        api_id=TG_API_ID,
        api_hash=TG_API_HASH,
        session_name=TG_SESSION_NAME,
        discovery_keywords=TG_DISCOVERY_KEYWORDS,
        lookback_hours=TG_LOOKBACK_HOURS,
        max_channels=TG_MAX_CHANNELS,
        top_n=TG_TOP_N,
        min_reactions=TG_MIN_REACTIONS,
        history_ids=tg_history,
        log=log,
        ai_relevance_checker=lambda txt: is_relevant_telegram_text(txt, token),
    )
    if not candidates:
        return False

    published = False
    n = len(candidates)
    for idx, candidate in enumerate(candidates):
        text = format_candidate(candidate)
        if contains_skip_topic(text):
            log("TG-агент: пропуск по фильтру тем/рекламы")
            continue
        text = sanitize_publication_plain_text(text)
        if not (text or "").strip():
            continue
        if send_to_telegram(text):
            append_simple_history(TG_HISTORY_FILE, candidate.post_id)
            published = True
            if idx < n - 1:
                sleep_between_top_posts()
    return published


def format_web_fallback_html(candidate) -> str:
    raw = (candidate.text or getattr(candidate, "topic_fallback_text", "") or "").strip()
    raw = preprocess_source_text_for_model(raw)
    if not raw:
        return ""
    preview = raw.replace("\n", " ").strip()
    if len(preview) > 800:
        preview = preview[:797] + "..."
    dot = preview.find(". ")
    if dot != -1 and dot < 220:
        title = preview[: dot + 1].strip()
        body = preview[dot + 2 :].strip()
        plain = f"{title}\n\n{body}" if body else title
    else:
        head = preview[:100] + ("…" if len(preview) > 100 else "")
        plain = f"{head}\n\n{preview}"
    return finalize_tg_web_caption_html(plain)


def publish_top_telegram_web_posts(token: str) -> bool:
    if not ENABLE_TELEGRAM_WEB_PARSER:
        return False
    tg_history = load_simple_history(TG_HISTORY_FILE)
    candidates = fetch_top_posts_from_web(
        channels=TG_WEB_CHANNELS,
        lookback_hours=TG_LOOKBACK_HOURS,
        top_n=TG_TOP_N,
        min_reactions=TG_MIN_REACTIONS,
        history_ids=tg_history,
        topic_keywords=TG_WEB_TOPIC_KEYWORDS,
        log=log,
        request_headers=REQUEST_HEADERS,
        timeout_sec=20,
        min_animation_in_top=TG_WEB_MIN_ANIMATION_IN_TOP,
    )
    if not candidates:
        return False

    published = False
    n = len(candidates)
    for idx, candidate in enumerate(candidates):
        raw_filter = (candidate.text or "").strip() or (getattr(candidate, "topic_fallback_text", "") or "").strip()
        if raw_filter and contains_skip_topic(raw_filter):
            log("TG-web: пропуск по фильтру тем/рекламы")
            continue

        plain = generate_tg_web_post_with_gigachat(candidate, token)
        if plain:
            caption = finalize_tg_web_caption_html(plain)
        else:
            caption = format_web_fallback_html(candidate)
        if not (caption or "").strip():
            log("TG-web: пустой текст после фильтрации, пропуск")
            continue
        anim_path = None
        photo_path = None
        if getattr(candidate, "animation_url", None):
            anim_path = download_tg_animation(candidate.animation_url)
        elif getattr(candidate, "photo_url", None):
            photo_path = download_tg_photo(candidate.photo_url)
        try:
            if anim_path:
                ok = send_to_telegram(caption, animation_path=anim_path)
            elif photo_path:
                ok = send_to_telegram(caption, image_path=photo_path)
            else:
                log("TG-web: медиа не скачалось, пост пропущен")
                ok = False
        finally:
            cleanup_temp_image(anim_path)
            cleanup_temp_image(photo_path)
        if ok:
            append_simple_history(TG_HISTORY_FILE, candidate.post_id)
            published = True
            if idx < n - 1:
                sleep_between_top_posts()
    return published

def validate_env() -> None:
    missing = [
        name
        for name, val in (
            ("TELEGRAM_TOKEN", TELEGRAM_TOKEN),
            ("TELEGRAM_CHAT_ID", TELEGRAM_CHAT_ID),
            ("GIGACHAT_AUTH_KEY", GIGACHAT_AUTH_KEY),
        )
        if not val
    ]
    if missing:
        log(
            "Не заданы переменные окружения: "
            + ", ".join(missing)
            + ". Скопируйте .env.example в .env и заполните значения."
        )
        sys.exit(1)


# ===================== MAIN =====================
def main():
    validate_env()
    log("Бот запущен. Текст через GigaChat, фото — только реальное из RSS или заглушка.")
    log(
        f"Интервалы: цикл main {CHECK_INTERVAL}s, пауза между постами TG "
        f"{TG_POST_SPACING_MIN_SEC}–{TG_POST_SPACING_MAX_SEC}s (см. .env / .env.example)"
    )
    while True:
        img_path = None
        try:
            token = get_gigachat_token()
            if not token:
                log("Нет токена GigaChat, жду")
                time.sleep(GIGACHAT_TOKEN_RETRY_SEC)
                continue

            if publish_top_telegram_posts(token):
                log("Telegram-агент отправил топ-новости, RSS в этом цикле пропускаю")
                time.sleep(CHECK_INTERVAL)
                continue

            if publish_top_telegram_web_posts(token):
                log("Telegram web-парсер отправил топ-новости, RSS в этом цикле пропускаю")
                time.sleep(CHECK_INTERVAL)
                continue

            news = get_news()
            if not news:
                log("Нет новых подходящих новостей")
                time.sleep(CHECK_INTERVAL)
                continue

            log(f"Найдена новость: {news.title}")

            text = generate_post_text_with_gigachat(news, token)
            if not text:
                log("GigaChat не дал текст, пропускаем")
                append_history(news.link)
                time.sleep(CHECK_INTERVAL)
                continue

            # По умолчанию используем нейтральную заглушку, чтобы пост читался стабильнее.
            if USE_REAL_RSS_IMAGE:
                img_path = get_real_image(news)
            if not img_path:
                img_path = get_placeholder_image()

            if img_path:
                success = send_to_telegram(text, img_path)
            else:
                log("Нет изображения, отправляю только текст")
                success = send_to_telegram(text)

            if success:
                append_history(news.link)
            else:
                log("Отправка не удалась, ссылка не записана в history")

        except KeyboardInterrupt:
            log("Бот остановлен вручную")
            break
        except Exception as e:
            log(f"Ошибка в основном цикле: {e}")

        finally:
            cleanup_temp_image(img_path)

        if CHECK_INTERVAL > 0:
            log(f"Ожидание {CHECK_INTERVAL} с до следующего цикла...")
        time.sleep(CHECK_INTERVAL)

if __name__ == "__main__":
    main()