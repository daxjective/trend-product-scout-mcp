#!/usr/bin/env python3
"""캐시·스냅샷 폴백 계층.

조회 흐름:
  1) (온라인) 신선한 캐시가 있으면 그대로 사용          -> origin "cache"
  2) (온라인) 직접 조회 성공 -> 캐시 저장 후 반환        -> origin "live"
  3) 조회 실패(또는 오프라인) -> 오래된 캐시라도 사용     -> origin "stale_cache"
  4) 캐시도 없으면 저장소에 동봉된 스냅샷 사용           -> origin "snapshot"
  5) 그것도 없으면 SourceUnavailable

캐시 파일: <cache_dir>/<key>.json   (기본 data/cache, gitignore)
스냅샷   : <snapshot_dir>/<key>.json (기본 data/snapshots, 커밋됨)
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config

KST = timezone(timedelta(hours=9))


class SourceUnavailable(RuntimeError):
    """라이브 조회도 실패하고, 캐시·스냅샷도 없을 때."""


@dataclass
class ScoutResult:
    payload: dict
    origin: str              # live | cache | stale_cache | snapshot
    fetched_at: str          # ISO 8601 (KST)
    source_key: str
    source_name: str
    source_url: str
    stale: bool = False
    note: str | None = None
    error: str | None = None

    def meta(self, *, age_now: datetime | None = None) -> dict:
        now = age_now or now_kst()
        return {
            "key": self.source_key,
            "name": self.source_name,
            "url": self.source_url,
            "origin": self.origin,
            "fetched_at": self.fetched_at,
            "age_seconds": age_seconds(self.fetched_at, now),
            "stale": self.stale,
            "note": self.note,
        }


def now_kst() -> datetime:
    return datetime.now(KST).replace(microsecond=0)


def now_iso() -> str:
    return now_kst().isoformat()


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt


def age_seconds(value: str | None, now: datetime | None = None) -> int | None:
    dt = parse_iso(value)
    if dt is None:
        return None
    ref = now or now_kst()
    return max(0, int((ref - dt).total_seconds()))


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def cache_path(key: str) -> Path:
    return config.cache_dir() / f"{config.safe_key(key)}.json"


def snapshot_path(key: str) -> Path:
    return config.snapshot_dir() / f"{config.safe_key(key)}.json"


def load_cache(key: str) -> dict | None:
    data = _read_json(cache_path(key))
    if not data or "payload" not in data:
        return None
    return data


def save_cache(key: str, payload: dict, source_url: str, fetched_at: str | None = None) -> None:
    _write_json(cache_path(key), {
        "key": key,
        "fetched_at": fetched_at or now_iso(),
        "source_url": source_url,
        "payload": payload,
    })


def load_snapshot(key: str) -> dict | None:
    data = _read_json(snapshot_path(key))
    if not data or "payload" not in data:
        return None
    return data


def save_snapshot(key: str, payload: dict, source_url: str, captured_at: str | None = None) -> Path:
    path = snapshot_path(key)
    _write_json(path, {
        "key": key,
        "captured_at": captured_at or now_iso(),
        "source_url": source_url,
        "payload": payload,
    })
    return path


def get_or_fetch(
    key: str,
    *,
    fetcher,
    source_name: str,
    source_url: str,
    ttl: int,
    snapshot_key: str | None = None,
    force_refresh: bool = False,
) -> ScoutResult:
    """캐시 -> 라이브 -> 오래된 캐시 -> 스냅샷 순서로 결과를 돌려준다."""
    snap_key = snapshot_key or key
    cached = load_cache(key)
    now = now_kst()

    if not config.offline() and not force_refresh and cached:
        cached_at = parse_iso(cached.get("fetched_at"))
        if cached_at is not None and (now - cached_at).total_seconds() <= ttl:
            return ScoutResult(
                payload=cached["payload"],
                origin="cache",
                fetched_at=cached["fetched_at"],
                source_key=key,
                source_name=source_name,
                source_url=cached.get("source_url", source_url),
                stale=False,
            )

    error: str | None = None
    if config.offline():
        error = "오프라인 모드(SCOUT_OFFLINE=1)"
    else:
        try:
            payload = fetcher()
            fetched_at = now_iso()
            save_cache(key, payload, source_url, fetched_at)
            return ScoutResult(
                payload=payload,
                origin="live",
                fetched_at=fetched_at,
                source_key=key,
                source_name=source_name,
                source_url=source_url,
                stale=False,
            )
        except Exception as exc:  # noqa: BLE001 - 폴백 체인이 모든 실패를 받는다
            error = f"{type(exc).__name__}: {exc}"

    if cached:
        return ScoutResult(
            payload=cached["payload"],
            origin="stale_cache",
            fetched_at=cached.get("fetched_at") or now_iso(),
            source_key=key,
            source_name=source_name,
            source_url=cached.get("source_url", source_url),
            stale=True,
            note=f"실시간 조회 실패로 최근 캐시를 사용했습니다. ({error})",
            error=error,
        )

    snap = load_snapshot(snap_key)
    if snap:
        return ScoutResult(
            payload=snap["payload"],
            origin="snapshot",
            fetched_at=snap.get("captured_at") or now_iso(),
            source_key=key,
            source_name=source_name,
            source_url=snap.get("source_url", source_url),
            stale=True,
            note=f"실시간 조회 실패로 내장 스냅샷을 사용했습니다. ({error})",
            error=error,
        )

    raise SourceUnavailable(
        f"'{source_name}' 데이터를 가져오지 못했고, 캐시·스냅샷도 없습니다. "
        f"원인: {error}"
    )
