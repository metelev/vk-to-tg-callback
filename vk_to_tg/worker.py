import logging
import re
import time
from .telegram import AmbiguousSend, RetryableSend, TelegramError


_VK_LINK_MARKUP_RE = re.compile(r"\\[([^\\[\\]]*\\|[^\\[\\]]*)\\]")
_URL_RE = re.compile(r"(?i)(?:https?://|(?:www\\.)?vk\\.(?:com|ru)/)")


log = logging.getLogger("vk_to_tg.worker")


def _clean_vk_link_markup(text: str) -> str:
    """Turn VK's [target|label] text markup into readable plain text.

    VK can return a location link with the same URL in multiple fields, for
    example [#alias|vk.ru/wall-1_2|vk.ru/wall-1_2]. Telegram receives plain
    text here, so forwarding the brackets exposes the internal markup.
    """
    def replace(match: re.Match[str]) -> str:
        parts = [part.strip() for part in match.group(1).split("|") if part.strip()]
        if not parts:
            return ""
        urls = [part for part in parts if _URL_RE.search(part)]
        return urls[-1] if urls else parts[-1]

    return _VK_LINK_MARKUP_RE.sub(replace, text)


def _post_text(post: dict, notes: list[str]) -> str:
    text = _clean_vk_link_markup(post.get("text", "").strip())
    parts = [part for part in [text, *notes] if part]
    return "\n\n".join(parts)


otes: list[str]) -> str:
    text = post.get("text", "").strip()
    parts = [part for part in [text, *notes] if part]
    return "\n\n".join(parts)


def deliver_one(state, job: dict, telegram, extractor) -> str:
    key = job["key"]
    state.set_status(key, "sending")
    try:
        media, notes = extractor(job["payload"])
        result = telegram.publish(_post_text(job["payload"], notes), media)
        state.complete(key, result)
        log.info("delivered %s", key)
        return "done"
    except RetryableSend as exc:
        state.set_status(key, "pending", str(exc))
        return "retry"
    except AmbiguousSend as exc:
        state.set_status(key, "uncertain", str(exc))
        log.error("delivery result uncertain for %s; inspect Telegram", key)
        return "uncertain"
    except (TelegramError, ValueError, KeyError) as exc:
        state.set_status(key, "failed", str(exc))
        log.error("delivery failed for %s: %s", key, type(exc).__name__)
        return "failed"


def run_worker(state, telegram, extractor, stop) -> None:
    while not stop.is_set():
        jobs = state.pending()
        if not jobs:
            stop.wait(2)
            continue
        for job in jobs:
            if stop.is_set():
                break
            outcome = deliver_one(state, job, telegram, extractor)
            if outcome == "retry":
                stop.wait(30)
            else:
                stop.wait(1)
