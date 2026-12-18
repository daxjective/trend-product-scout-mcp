#!/usr/bin/env python3
"""공개 소스에서 받은 최신 데이터를 오프라인 폴백용 스냅샷으로 저장한다.

사용:
  python scripts/refresh_snapshots.py                 # 전체 갱신
  python scripts/refresh_snapshots.py --only trending_KR
  python scripts/refresh_snapshots.py --list          # 대상 목록만 출력
  python scripts/refresh_snapshots.py --offline-check # 저장된 스냅샷 요약만 출력

스냅샷은 data/snapshots/<key>.json 에 저장되며, 네트워크가 끊겼을 때
서버가 이 파일을 마지막 폴백으로 사용한다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import cache  # noqa: E402
import sources  # noqa: E402


def _summary(payload: dict) -> str:
    if "keywords" in payload:
        return f"keywords {len(payload['keywords'])}개"
    if "products" in payload:
        return f"products {len(payload['products'])}개"
    return "items"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="스냅샷 갱신")
    parser.add_argument("--only", action="append", default=[],
                        help="특정 스냅샷 키만 갱신 (여러 번 지정 가능)")
    parser.add_argument("--list", action="store_true", help="대상 목록 출력")
    parser.add_argument("--offline-check", action="store_true", help="저장된 스냅샷 요약 출력")
    args = parser.parse_args(argv)

    jobs = sources.snapshot_jobs()
    if args.list:
        for job in jobs:
            print(f"{job['key']}: {job['source_name']} -> {job['source_url']}")
        return 0

    if args.offline_check:
        missing = 0
        for job in jobs:
            snap = cache.load_snapshot(job["key"])
            if not snap:
                print(f"[missing] {job['key']}")
                missing += 1
                continue
            print(f"[ok] {job['key']}: {_summary(snap['payload'])}, "
                  f"captured_at={snap.get('captured_at')}")
        return 1 if missing else 0

    selected = set(args.only)
    failures = 0
    for job in jobs:
        if selected and job["key"] not in selected:
            continue
        try:
            payload = job["fetcher"]()
            path = cache.save_snapshot(job["key"], payload, job["source_url"])
            print(f"[ok] {job['key']}: {_summary(payload)} -> {path}")
        except Exception as exc:  # noqa: BLE001 - 한 소스가 실패해도 나머지는 계속
            failures += 1
            print(f"[fail] {job['key']}: {type(exc).__name__}: {exc}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
