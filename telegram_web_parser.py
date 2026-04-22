import html
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from http_retry import request_with_retries


@dataclass
class TgWebCandidate:
    post_id: str
    channel_title: str
    channel_username: str
    message_id: int
    date: datetime
    text: str
    reactions_count: int
    views_count: int
    link: str
    topic: str
    score: int
    animation_url: str | None = None
    photo_url: str | None = None
    topic_fallback_text: str = ""


def _safe_text(value: str) -> str:
    return (value or "").strip()


def _strip_html_text(value: str) -> str:
    plain = html.unescape(value or "")
    plain = re.sub(r"<br\s*/?>", "\n", plain, flags=re.IGNORECASE)
    plain = re.sub(r"<[^>]+>", " ", plain)
    plain = re.sub(r"\s+", " ", plain)
    return plain.strip()


def _extract_widget_message_text_inner_html(block_html: str) -> str | None:
    """Берём HTML внутри div.tgme_widget_message_text с учётом вложенных div."""
    open_match = re.search(
        r'<div\s+class="tgme_widget_message_text[^"]*"[^>]*>',
        block_html,
        flags=re.IGNORECASE,
    )
    if not open_match:
        return None
    start = open_match.end()
    depth = 1
    pos = start
    n = len(block_html)
    while pos < n and depth > 0:
        next_open = block_html.find("<div", pos)
        next_close = block_html.find("</div>", pos)
        if next_close == -1:
            return None
        if next_open != -1 and next_open < next_close:
            depth += 1
            gt = block_html.find(">", next_open)
            if gt == -1:
                return None
            pos = gt + 1
        else:
            depth -= 1
            if depth == 0:
                return block_html[start:next_close]
            pos = next_close + len("</div>")
    return None


def _parse_k_counter(raw: str) -> int:
    value = _safe_text(raw).lower().replace(" ", "").replace(",", ".")
    match = re.search(r"(\d+(?:\.\d+)?)([km]?)", value)
    if not match:
        return 0
    number = float(match.group(1))
    suffix = match.group(2)
    if suffix == "k":
        number *= 1000
    elif suffix == "m":
        number *= 1_000_000
    return int(number)


def _extract_topic(text: str, topic_keywords: dict[str, list[str]]) -> str | None:
    lowered = _safe_text(text).lower()
    if not lowered:
        return None
    for topic, words in topic_keywords.items():
        if any(word in lowered for word in words):
            return topic
    return None


def _iter_message_blocks(page_html: str) -> list[str]:
    marker = '<div class="tgme_widget_message_wrap'
    starts = [m.start() for m in re.finditer(re.escape(marker), page_html)]
    if not starts:
        # Fallback for channels where wrapper class differs.
        alt_marker = '<div class="tgme_widget_message '
        starts = [m.start() for m in re.finditer(re.escape(alt_marker), page_html)]
    blocks = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(page_html)
        blocks.append(page_html[start:end])
    return blocks


def _normalize_media_url(url: str) -> str:
    u = _safe_text(url)
    if not u:
        return ""
    if u.startswith("//"):
        return "https:" + u
    return u


def _is_blurred_or_sensitive_media(block_html: str) -> bool:
    """Чувствительный контент / спойлер / размытие в превью t.me/s."""
    h = block_html.lower()
    compact = re.sub(r"\s+", "", h)
    if "media_spoiler" in h or "message_spoiler" in h:
        return True
    if "tgme_widget_message_media_spoiler" in h:
        return True
    if "filter:blur" in compact or "backdrop-filter:blur" in compact:
        return True
    if re.search(r'class="[^"]*\bspoiler\b[^"]*"', block_html, re.IGNORECASE):
        return True
    if "blur(" in h and ("tgme_widget_message_photo" in h or "tgme_widget_message_video" in h):
        return True
    return False


def _extract_photo_url(block_html: str) -> str | None:
    """Превью фото (background-image или img) в виджете сообщения."""
    for m in re.finditer(
        r"background-image\s*:\s*url\(\s*['\"]?(//[^'\")\s]+|https?://[^'\")\s]+)['\"]?\s*\)",
        block_html,
        flags=re.IGNORECASE,
    ):
        u = _normalize_media_url(m.group(1))
        if not u.startswith("http"):
            continue
        lu = u.lower()
        if any(lu.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif")):
            return u
        if "cdn" in lu or "telesco" in lu or "telegram" in lu:
            return u
    for m in re.finditer(r'<img[^>]+src="([^"]+)"', block_html, flags=re.IGNORECASE):
        u = _normalize_media_url(m.group(1))
        if u.startswith("http"):
            return u
    return None


def _extract_animation_url(block_html: str) -> str | None:
    """URL видео/GIF в посте (t.me/s отдаёт чаще всего mp4 без звука)."""
    candidates: list[str] = []
    for m in re.finditer(r'<video[^>]+src="([^"]+)"', block_html, flags=re.IGNORECASE):
        candidates.append(m.group(1))
    for m in re.finditer(r'<source[^>]+src="([^"]+)"', block_html, flags=re.IGNORECASE):
        candidates.append(m.group(1))
    for m in re.finditer(
        r'data-(?:src|video-url)="([^"]+\.(?:mp4|webm|gif)[^"]*)"',
        block_html,
        flags=re.IGNORECASE,
    ):
        candidates.append(m.group(1))
    for m in re.finditer(r'href="([^"]+\.(?:mp4|webm|gif)[^"]*)"', block_html, flags=re.IGNORECASE):
        candidates.append(m.group(1))
    for raw in candidates:
        fixed = _normalize_media_url(raw)
        if fixed.startswith("http"):
            return fixed
    return None


def _extract_channel_title(page_html: str, fallback_username: str) -> str:
    title_match = re.search(
        r'<div class="tgme_channel_info_header_title">\s*<span dir="auto">(.+?)</span>',
        page_html,
        flags=re.DOTALL,
    )
    if title_match:
        return _strip_html_text(title_match.group(1))
    return fallback_username


def _parse_block(block_html: str, channel_title: str, username: str) -> TgWebCandidate | None:
    post_match = re.search(r'data-post="([^"]+)"', block_html)
    date_match = re.search(r'<time datetime="([^"]+)"', block_html)
    if not post_match or not date_match:
        return None
    if _is_blurred_or_sensitive_media(block_html):
        return None

    animation_url = _extract_animation_url(block_html)
    photo_url = _extract_photo_url(block_html)
    if not animation_url and not photo_url:
        return None

    text_inner = _extract_widget_message_text_inner_html(block_html)
    if text_inner is None:
        text_inner = ""

    post_value = post_match.group(1)  # username/123
    msg_id_str = post_value.rsplit("/", 1)[-1]
    if not msg_id_str.isdigit():
        return None
    message_id = int(msg_id_str)
    date_iso = date_match.group(1)
    try:
        date = datetime.fromisoformat(date_iso.replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None

    text = _strip_html_text(text_inner)
    topic_fallback_text = _strip_html_text(block_html)[:8000]

    views_match = re.search(r'tgme_widget_message_views[^>]*>([^<]+)<', block_html)
    views_count = _parse_k_counter(views_match.group(1) if views_match else "")

    # На t.me/s реакции могут отображаться как tgme_widget_message_reactions
    reactions_count = 0
    reaction_values = re.findall(r'tgme_widget_message_reaction_count[^>]*>([^<]+)<', block_html)
    if reaction_values:
        reactions_count = sum(_parse_k_counter(v) for v in reaction_values)
    else:
        compact_reactions = re.search(r'tgme_widget_message_reactions[^>]*>(.*?)</div>', block_html, flags=re.DOTALL)
        if compact_reactions:
            reactions_count = sum(_parse_k_counter(v) for v in re.findall(r'(\d+(?:[.,]\d+)?[km]?)', compact_reactions.group(1), flags=re.IGNORECASE))

    link = f"https://t.me/{username}/{message_id}"
    post_id = f"{username}:{message_id}"
    score = reactions_count if reactions_count > 0 else views_count
    return TgWebCandidate(
        post_id=post_id,
        channel_title=channel_title,
        channel_username=username,
        message_id=message_id,
        date=date,
        text=text,
        reactions_count=reactions_count,
        views_count=views_count,
        link=link,
        topic="",
        score=score,
        animation_url=animation_url,
        photo_url=photo_url,
        topic_fallback_text=topic_fallback_text,
    )


def _take_mixed_top_by_media(
    candidates_sorted: list[TgWebCandidate],
    top_n: int,
    min_with_animation: int,
) -> list[TgWebCandidate]:
    """
    Набор топа: сначала до min_with_animation лучших постов с GIF/видео (animation_url),
    затем добор лучшими фото. Если анимаций в пуле нет или мало — слоты заполняются фото.
    """
    if top_n <= 0:
        return []
    if min_with_animation <= 0:
        return candidates_sorted[:top_n]

    with_anim = [c for c in candidates_sorted if c.animation_url]
    photo_only = [c for c in candidates_sorted if not c.animation_url]
    want_anim = min(min_with_animation, len(with_anim), top_n)

    out: list[TgWebCandidate] = []
    seen: set[str] = set()

    for c in with_anim:
        if len(out) >= want_anim:
            break
        out.append(c)
        seen.add(c.post_id)

    for c in photo_only:
        if len(out) >= top_n:
            break
        if c.post_id in seen:
            continue
        out.append(c)
        seen.add(c.post_id)

    if len(out) < top_n:
        for c in candidates_sorted:
            if len(out) >= top_n:
                break
            if c.post_id in seen:
                continue
            out.append(c)
            seen.add(c.post_id)

    return out[:top_n]


def fetch_top_posts_from_web(
    channels: list[str],
    lookback_hours: int,
    top_n: int,
    min_reactions: int,
    history_ids: set[str],
    topic_keywords: dict[str, list[str]],
    log: Callable[[str], None],
    request_headers: dict[str, str] | None = None,
    timeout_sec: int = 20,
    min_animation_in_top: int = 0,
) -> list[TgWebCandidate]:
    now_utc = datetime.now(timezone.utc)
    threshold = now_utc - timedelta(hours=lookback_hours)
    results: list[TgWebCandidate] = []

    for username in channels:
        username = _safe_text(username).lstrip("@")
        if not username:
            continue
        url = f"https://t.me/s/{username}"
        try:
            resp = request_with_retries(
                "GET",
                url,
                headers=request_headers or {},
                timeout=(10, max(timeout_sec, 25)),
                log=log,
                log_label="[TG-WEB]",
            )
            page_html = resp.text
        except Exception as e:
            log(f"[TG-WEB] Ошибка загрузки {url}: {e}")
            continue

        channel_title = _extract_channel_title(page_html, username)
        blocks = _iter_message_blocks(page_html)
        if not blocks:
            log(f"[TG-WEB] В канале @{username} не найдено блоков сообщений")
            continue

        channel_added = 0
        channel_recent_candidates: list[TgWebCandidate] = []
        for block in blocks:
            candidate = _parse_block(block, channel_title, username)
            if not candidate:
                continue
            channel_recent_candidates.append(candidate)
            if candidate.date < threshold:
                continue
            if candidate.post_id in history_ids:
                continue
            topic = _extract_topic(candidate.text, topic_keywords) or _extract_topic(
                candidate.topic_fallback_text, topic_keywords
            )
            if not topic:
                continue
            candidate.topic = topic
            if candidate.reactions_count < min_reactions and candidate.views_count == 0:
                continue
            results.append(candidate)
            channel_added += 1

        # Fallback: если за lookback окно ничего не нашлось, берём последние посты канала
        # (без ограничения по дате), чтобы лента не была пустой.
        if channel_added == 0 and channel_recent_candidates:
            for candidate in channel_recent_candidates[:20]:
                if candidate.post_id in history_ids:
                    continue
                topic = _extract_topic(candidate.text, topic_keywords) or _extract_topic(
                    candidate.topic_fallback_text, topic_keywords
                )
                if not topic:
                    continue
                candidate.topic = topic
                if candidate.reactions_count < min_reactions and candidate.views_count == 0:
                    continue
                results.append(candidate)
                channel_added += 1
        log(f"[TG-WEB] @{username}: добавлено постов {channel_added}")
        time.sleep(0.75)

    results.sort(key=lambda x: (x.score, x.date.timestamp()), reverse=True)
    top_items = _take_mixed_top_by_media(results, top_n, min_animation_in_top)
    anim_in_top = sum(1 for x in top_items if x.animation_url)
    log(
        f"[TG-WEB] Подходящих постов: {len(results)}, в топе: {len(top_items)} "
        f"(GIF/видео: {anim_in_top})"
    )
    return top_items


def format_web_candidate(candidate: TgWebCandidate) -> str:
    preview = candidate.text.replace("\n", " ").strip()
    if len(preview) > 800:
        preview = preview[:797] + "..."
    return preview
