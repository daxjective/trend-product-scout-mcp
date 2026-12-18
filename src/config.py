#!/usr/bin/env python3
"""환경 설정과 엔드포인트 정의.

모든 값은 실행 시점에 환경 변수에서 읽는다(테스트가 임시 캐시·로컬 목 서버로
갈아끼울 수 있게 하기 위함). 외부 API 키는 전혀 쓰지 않는다.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = REPO_ROOT / "data" / "cache"
DEFAULT_SNAPSHOT_DIR = REPO_ROOT / "data" / "snapshots"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 trend-product-scout-mcp/0.1"
)
REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
}

# {geo} 는 호출부에서 치환한다. 테스트에서는 SCOUT_URL_<NAME> 로 로컬 서버를 가리킨다.
DEFAULT_ENDPOINTS = {
    "trending": "https://trends.google.com/trending/rss?geo={geo}",
    "naver_ac": "https://ac.search.naver.com/nx/ac",
    "gnews_search": "https://news.google.com/rss/search",
    "hwahae": "https://www.hwahae.co.kr/rankings",
    "yes24": "https://www.yes24.com/Product/Category/BestSeller?CategoryNumber=001",
    "oasis": "https://www.oasis.co.kr/product/list",
}

ENDPOINT_ENV = {
    "trending": "SCOUT_URL_TRENDING",
    "naver_ac": "SCOUT_URL_NAVER_AC",
    "gnews_search": "SCOUT_URL_GNEWS_SEARCH",
    "hwahae": "SCOUT_URL_HWAHAE",
    "yes24": "SCOUT_URL_YES24",
    "oasis": "SCOUT_URL_OASIS",
}

DEFAULT_TTL_SECONDS = {
    "trending": 900,      # 15분
    "catalog": 3600,      # 1시간
    "suggest": 21600,     # 6시간
    "news": 1800,         # 30분
}


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def offline() -> bool:
    """SCOUT_OFFLINE=1 이면 네트워크를 전혀 타지 않고 캐시·스냅샷만 쓴다."""
    return env_flag("SCOUT_OFFLINE")


def cache_dir() -> Path:
    raw = os.environ.get("SCOUT_CACHE_DIR", "").strip()
    return Path(raw) if raw else DEFAULT_CACHE_DIR


def snapshot_dir() -> Path:
    raw = os.environ.get("SCOUT_SNAPSHOT_DIR", "").strip()
    return Path(raw) if raw else DEFAULT_SNAPSHOT_DIR


def timeout_seconds() -> float:
    raw = os.environ.get("SCOUT_TIMEOUT", "").strip()
    try:
        value = float(raw)
    except ValueError:
        return 6.0
    return max(1.0, min(30.0, value))


def ttl_seconds(kind: str) -> int:
    raw = os.environ.get(f"SCOUT_TTL_{kind.upper()}", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return DEFAULT_TTL_SECONDS[kind]


def endpoint(name: str) -> str:
    override = os.environ.get(ENDPOINT_ENV[name], "").strip()
    return override or DEFAULT_ENDPOINTS[name]


def stable_hash(text: str, length: int = 12) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def safe_key(key: str) -> str:
    """파일 이름으로 쓸 수 있게 키를 정리한다."""
    cleaned = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in key)
    if cleaned != key:
        cleaned = f"{cleaned}-{stable_hash(key, 8)}"
    return cleaned
