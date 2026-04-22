"""
Повторы HTTP при обрывах (WinError 10054, reset by peer, timeout).
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import Any, TypeVar

import requests

_TRANSIENT = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)

T = TypeVar("T")


def request_with_retries(
    method: str,
    url: str,
    *,
    max_attempts: int = 5,
    base_delay_sec: float = 2.0,
    max_delay_sec: float = 45.0,
    timeout: float | tuple[float, float] | None = 30,
    log: Callable[[str], None] | None = None,
    log_label: str = "",
    **kwargs: Any,
) -> requests.Response:
    if timeout is not None and "timeout" not in kwargs:
        kwargs["timeout"] = timeout
    last_exc: BaseException | None = None
    label = f"{log_label}: " if log_label else ""

    for attempt in range(max_attempts):
        try:
            if method.upper() == "GET":
                r = requests.get(url, **kwargs)
            elif method.upper() == "POST":
                r = requests.post(url, **kwargs)
            else:
                raise ValueError(f"Unsupported method: {method}")
            r.raise_for_status()
            return r
        except _TRANSIENT as e:
            last_exc = e
            if log and attempt < max_attempts - 1:
                log(f"{label}сеть оборвалась, попытка {attempt + 2}/{max_attempts}… ({e!r})")
        except requests.exceptions.HTTPError as e:
            last_exc = e
            code = e.response.status_code if e.response is not None else 0
            if code in (429, 502, 503, 504) and attempt < max_attempts - 1:
                if log:
                    log(f"{label}HTTP {code}, повтор {attempt + 2}/{max_attempts}…")
            else:
                raise
        if attempt == max_attempts - 1:
            break
        delay = min(
            base_delay_sec * (2**attempt) + random.uniform(0, 1.0),
            max_delay_sec,
        )
        time.sleep(delay)

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("request_with_retries: no response")


def run_with_network_retries(
    fn: Callable[[], T],
    *,
    max_attempts: int = 5,
    base_delay_sec: float = 2.0,
    max_delay_sec: float = 45.0,
    log: Callable[[str], None] | None = None,
    log_label: str = "",
) -> T:
    """Вызывает fn() до max_attempts раз при сетевых сбоях (удобно для upload с открытием файла заново)."""
    last_exc: BaseException | None = None
    label = f"{log_label}: " if log_label else ""

    for attempt in range(max_attempts):
        try:
            return fn()
        except _TRANSIENT as e:
            last_exc = e
            if log and attempt < max_attempts - 1:
                log(f"{label}сеть оборвалась, попытка {attempt + 2}/{max_attempts}… ({e!r})")
        if attempt == max_attempts - 1:
            break
        delay = min(
            base_delay_sec * (2**attempt) + random.uniform(0, 1.0),
            max_delay_sec,
        )
        time.sleep(delay)

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("run_with_network_retries: no result")
