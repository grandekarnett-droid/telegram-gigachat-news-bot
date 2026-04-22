import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

try:
    from telethon import TelegramClient
    from telethon.tl import functions
    from telethon.tl.types import Channel, Chat
except Exception:
    TelegramClient = None
    functions = None
    Channel = None
    Chat = None


TOPIC_KEYWORDS = {
    "ai_it": [
        "ai",
        "ии",
        "искусственный интеллект",
        "машинное обучение",
        "нейросеть",
        "нейросети",
        "it",
        "айти",
        "информационные технологии",
        "технологии",
        "программирование",
        "разработка",
    ],
    "rkn": [
        "ркн",
        "роскомнадзор",
        "блокировк",
        "реестр",
        "ограничени",
        "запрет",
        "штраф",
    ],
}


@dataclass
class TgCandidate:
    post_id: str
    channel_title: str
    channel_username: str
    message_id: int
    date: datetime
    text: str
    reactions_count: int
    link: str
    topic: str
    score: int


def _safe_text(value: str) -> str:
    return (value or "").strip()


def _extract_reactions_count(msg) -> int:
    reactions = getattr(msg, "reactions", None)
    if not reactions or not getattr(reactions, "results", None):
        return 0
    total = 0
    for item in reactions.results:
        total += int(getattr(item, "count", 0) or 0)
    return total


def _fast_topic_check(text: str) -> str | None:
    lowered = _safe_text(text).lower()
    if not lowered:
        return None
    if any(word in lowered for word in TOPIC_KEYWORDS["rkn"]):
        return "rkn"
    if any(word in lowered for word in TOPIC_KEYWORDS["ai_it"]):
        return "ai_it"
    return None


def _build_tme_link(username: str, message_id: int) -> str:
    if username:
        return f"https://t.me/{username}/{message_id}"
    return ""


def _discover_channels(client, keywords: list[str], max_channels: int, log: Callable[[str], None]) -> list:
    if not functions:
        return []
    entities = {}
    for keyword in keywords:
        try:
            result = client(functions.contacts.SearchRequest(q=keyword, limit=20))
            for chat in getattr(result, "chats", []):
                if not isinstance(chat, (Channel, Chat)):
                    continue
                username = _safe_text(getattr(chat, "username", ""))
                if not username:
                    continue
                entities[username.lower()] = chat
        except Exception as e:
            log(f"[TG-AGENT] Ошибка поиска по '{keyword}': {e}")
    selected = list(entities.values())[:max_channels]
    log(f"[TG-AGENT] Найдено каналов: {len(selected)}")
    return selected


def _looks_ambiguous(text: str) -> bool:
    lowered = _safe_text(text).lower()
    if not lowered:
        return True
    matched = sum(1 for group in TOPIC_KEYWORDS.values() if any(w in lowered for w in group))
    return matched == 0


def run_telegram_agent(
    api_id: str,
    api_hash: str,
    session_name: str,
    discovery_keywords: list[str],
    lookback_hours: int,
    max_channels: int,
    top_n: int,
    min_reactions: int,
    history_ids: set[str],
    log: Callable[[str], None],
    ai_relevance_checker: Callable[[str], bool] | None = None,
) -> list[TgCandidate]:
    if not TelegramClient:
        log("[TG-AGENT] Telethon не установлен. Пропускаю Telegram-агент.")
        return []
    if not api_id or not api_hash:
        log("[TG-AGENT] Нет TG_API_ID/TG_API_HASH. Пропускаю Telegram-агент.")
        return []

    candidates: list[TgCandidate] = []
    threshold = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)

    try:
        with TelegramClient(session_name, int(api_id), api_hash) as client:
            channels = _discover_channels(client, discovery_keywords, max_channels, log)
            for channel in channels:
                channel_title = _safe_text(getattr(channel, "title", ""))
                username = _safe_text(getattr(channel, "username", ""))
                try:
                    for msg in client.iter_messages(channel, limit=100):
                        msg_date = getattr(msg, "date", None)
                        if not msg_date:
                            continue
                        msg_date = msg_date.astimezone(timezone.utc)
                        if msg_date < threshold:
                            break
                        text = _safe_text(getattr(msg, "message", "") or "")
                        if not text:
                            continue
                        post_id = f"{username}:{msg.id}"
                        if post_id in history_ids:
                            continue

                        topic = _fast_topic_check(text)
                        if not topic and _looks_ambiguous(text) and ai_relevance_checker:
                            try:
                                if ai_relevance_checker(text):
                                    topic = "ai_check"
                            except Exception as e:
                                log(f"[TG-AGENT] Ошибка AI-проверки: {e}")
                        if not topic:
                            continue

                        reactions_count = _extract_reactions_count(msg)
                        if reactions_count < min_reactions:
                            continue
                        link = _build_tme_link(username, msg.id)
                        candidate = TgCandidate(
                            post_id=post_id,
                            channel_title=channel_title or username,
                            channel_username=username,
                            message_id=msg.id,
                            date=msg_date,
                            text=text,
                            reactions_count=reactions_count,
                            link=link,
                            topic=topic,
                            score=reactions_count,
                        )
                        candidates.append(candidate)
                except Exception as e:
                    log(f"[TG-AGENT] Ошибка чтения канала {channel_title or username}: {e}")
    except Exception as e:
        log(f"[TG-AGENT] Ошибка запуска клиента: {e}")
        return []

    candidates.sort(key=lambda x: (x.score, x.date.timestamp()), reverse=True)
    top_items = candidates[:top_n]
    log(f"[TG-AGENT] Подходящих постов: {len(candidates)}, в топе: {len(top_items)}")
    return top_items


def format_candidate(candidate: TgCandidate) -> str:
    preview = candidate.text.replace("\n", " ").strip()
    if len(preview) > 800:
        preview = preview[:797] + "..."
    return preview


def load_simple_history(path: str) -> set[str]:
    if not os.path.exists(path):
        return set()
    try:
        with open(path, "r", encoding="utf-8") as f:
            return {line.strip() for line in f if line.strip()}
    except Exception:
        return set()


def append_simple_history(path: str, item_id: str) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(item_id + "\n")
