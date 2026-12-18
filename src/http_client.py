#!/usr/bin/env python3
"""표준 라이브러리만 쓰는 HTTP GET 헬퍼.

외부 패키지(requests 등) 없이 urllib 으로 공개 페이지·RSS 를 가져온다.
오류는 FetchError 하나로 모아 상위(scout)에서 폴백 체인을 타게 한다.
"""

from __future__ import annotations

import gzip
import urllib.error
import urllib.parse
import urllib.request
import zlib

from config import REQUEST_HEADERS, timeout_seconds


class FetchError(RuntimeError):
    """네트워크 오류·HTTP 오류·응답 인코딩 오류를 한데 묶는다."""


def fetch_text(url: str, *, params: dict | None = None, timeout: float | None = None,
               headers: dict | None = None) -> str:
    if params:
        query = urllib.parse.urlencode(params)
        url = f"{url}{'&' if '?' in url else '?'}{query}"
    merged = {**REQUEST_HEADERS, **(headers or {})}
    request = urllib.request.Request(url, headers=merged)
    wait = timeout_seconds() if timeout is None else timeout
    try:
        with urllib.request.urlopen(request, timeout=wait) as response:
            raw = response.read()
            encoding = response.headers.get("Content-Encoding", "").lower()
    except urllib.error.HTTPError as exc:
        raise FetchError(f"HTTP {exc.code} ({url})") from exc
    except urllib.error.URLError as exc:
        raise FetchError(f"연결 실패: {exc.reason} ({url})") from exc
    except TimeoutError as exc:
        raise FetchError(f"시간 초과 ({wait:.1f}s): {url}") from exc
    except OSError as exc:
        raise FetchError(f"네트워크 오류: {exc} ({url})") from exc

    if "gzip" in encoding:
        try:
            raw = gzip.decompress(raw)
        except OSError as exc:
            raise FetchError(f"gzip 해제 실패: {url}") from exc
    elif "deflate" in encoding:
        try:
            raw = zlib.decompress(raw)
        except zlib.error as exc:
            raise FetchError(f"deflate 해제 실패: {url}") from exc

    for charset in ("utf-8", "euc-kr", "cp949"):
        try:
            return raw.decode(charset)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")
