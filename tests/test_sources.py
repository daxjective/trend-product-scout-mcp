#!/usr/bin/env python3
"""파서·캐시 폴백·로컬 목 서버 테스트.

네트워크에 나가지 않고 fixtures/ 의 실제 응답 조각으로 파서를 검증하고,
127.0.0.1 위의 작은 HTTP 목 서버로 라이브 조회 -> 캐시 -> 오래된 캐시 -> 스냅샷
폴백 체인을 그대로 검증한다.

실행:
    python tests/test_sources.py
    python -m pytest tests/test_sources.py -q
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import cache  # noqa: E402
import parsers  # noqa: E402
import scout  # noqa: E402
import sources  # noqa: E402

FIXTURES = REPO_ROOT / "tests" / "fixtures"
SNAPSHOT_DIR = REPO_ROOT / "data" / "snapshots"


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class ParserTest(unittest.TestCase):
    def test_google_trends_rss(self) -> None:
        payload = parsers.parse_google_trends_rss(read_fixture("google_trends_kr.xml"), "KR")
        self.assertEqual(payload["geo"], "KR")
        self.assertEqual(len(payload["keywords"]), 2)
        first = payload["keywords"][0]
        self.assertEqual(first["rank"], 1)
        self.assertTrue(first["keyword"])
        self.assertTrue(first["approx_traffic"])
        self.assertTrue(first["published_at"].endswith("+09:00"))
        self.assertIsInstance(first["news"], list)

    def test_naver_autocomplete(self) -> None:
        suggestions = parsers.parse_naver_autocomplete(
            read_fixture("naver_autocomplete.json"), "캐리어"
        )
        self.assertIn("캐릭터캐리어", suggestions)
        self.assertNotIn("캐리어", suggestions)
        self.assertEqual(len(suggestions), len(set(suggestions)))

    def test_google_news_rss(self) -> None:
        payload = parsers.parse_google_news_rss(read_fixture("google_news.xml"), "캐리어", limit=2)
        self.assertEqual(len(payload["items"]), 2)
        first = payload["items"][0]
        self.assertTrue(first["title"])
        self.assertTrue(first["url"].startswith("http"))

    def test_hwahae_rankings(self) -> None:
        payload = parsers.parse_hwahae_rankings(read_fixture("hwahae_rankings.html"))
        self.assertEqual(payload["category"], "beauty")
        self.assertEqual(payload["rating_scale"], 5.0)
        self.assertEqual(len(payload["products"]), 2)
        first = payload["products"][0]
        self.assertEqual(first["rank"], 1)
        self.assertTrue(first["name"])
        self.assertTrue(first["brand"])
        self.assertIsInstance(first["price"], int)
        self.assertTrue(first["url"].startswith("https://www.hwahae.co.kr/products/"))
        self.assertIsInstance(first["tags"], list)

    def test_yes24_bestsellers(self) -> None:
        payload = parsers.parse_yes24_bestsellers(read_fixture("yes24_bestsellers.html"))
        self.assertEqual(payload["category"], "books")
        self.assertEqual(payload["rating_scale"], 10.0)
        self.assertEqual(len(payload["products"]), 2)
        first = payload["products"][0]
        self.assertEqual(first["name"], "서늘한 대화")
        self.assertEqual(first["author"], "정재승")
        self.assertEqual(first["price"], 19800)
        self.assertEqual(first["original_price"], 22000)
        self.assertEqual(first["discount_rate"], 10)
        self.assertEqual(first["rating"], 9.7)
        self.assertEqual(first["review_count"], 127)
        self.assertTrue(first["url"].startswith("https://www.yes24.com/product/goods/"))

    def test_oasis_products(self) -> None:
        payload = parsers.parse_oasis_products(read_fixture("oasis_snack.html"), "119", "간식")
        self.assertEqual(payload["category_id"], "119")
        self.assertEqual(len(payload["products"]), 2)
        first = payload["products"][0]
        self.assertEqual(first["rank"], 1)
        self.assertTrue(first["name"])
        self.assertIsInstance(first["price"], int)
        self.assertIsInstance(first["original_price"], int)
        self.assertIsInstance(first["discount_rate"], int)
        self.assertTrue(first["url"].startswith("https://www.oasis.co.kr/product/detail/"))

    def test_parse_errors_on_empty_input(self) -> None:
        calls = [
            lambda: parsers.parse_google_trends_rss("", "KR"),
            lambda: parsers.parse_naver_autocomplete("not json", "x"),
            lambda: parsers.parse_google_news_rss("", "x"),
            lambda: parsers.parse_hwahae_rankings("<html></html>"),
            lambda: parsers.parse_yes24_bestsellers("<html></html>"),
            lambda: parsers.parse_oasis_products("<html></html>", "119", "간식"),
        ]
        for index, call in enumerate(calls):
            with self.subTest(index=index):
                with self.assertRaises(parsers.ParseError):
                    call()


# --- 로컬 목 서버 ----------------------------------------------------------------

class MockState:
    def __init__(self) -> None:
        self.fail = False
        self.hits: dict[str, int] = {}


def make_handler(state: MockState):
    routes = {
        "/trending": ("application/xml; charset=utf-8", "google_trends_kr.xml"),
        "/naver": ("application/json; charset=utf-8", "naver_autocomplete.json"),
        "/gnews": ("application/xml; charset=utf-8", "google_news.xml"),
        "/hwahae": ("text/html; charset=utf-8", "hwahae_rankings.html"),
        "/yes24": ("text/html; charset=utf-8", "yes24_bestsellers.html"),
        "/oasis": ("text/html; charset=utf-8", "oasis_snack.html"),
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - 표준 라이브러리 규약
            parsed = urlparse(self.path)
            state.hits[parsed.path] = state.hits.get(parsed.path, 0) + 1
            if state.fail:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b"boom")
                return
            if parsed.path == "/naver":
                # 요청한 q 를 기준으로 자동완성 응답을 그대로 돌려준다.
                query = parse_qs(parsed.query).get("q", [""])[0]
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps(
                    {"query": [query], "items": [[[f"{query} 추천", "0"], ["캐릭터캐리어", "0"]]]},
                    ensure_ascii=False,
                ).encode("utf-8"))
                return
            if parsed.path not in routes:
                self.send_response(404)
                self.end_headers()
                return
            content_type, filename = routes[parsed.path]
            body = (FIXTURES / filename).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args) -> None:  # noqa: A002 - 조용히
            return

    return Handler


class FallbackChainTest(unittest.TestCase):
    """목 서버로 live -> cache -> stale_cache -> snapshot 체인을 검증한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.state = MockState()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.state))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="scout-sources-")
        self.cache_dir = Path(self.tmp.name) / "cache"
        self.snapshot_dir = Path(self.tmp.name) / "snapshots"
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        for name in ("trending_KR.json", "beauty_hwahae.json"):
            shutil.copy(SNAPSHOT_DIR / name, self.snapshot_dir / name)

        self.saved_env = dict(os.environ)
        base = f"http://127.0.0.1:{self.port}"
        os.environ.update({
            "SCOUT_CACHE_DIR": str(self.cache_dir),
            "SCOUT_SNAPSHOT_DIR": str(self.snapshot_dir),
            "SCOUT_URL_TRENDING": base + "/trending?geo={geo}",
            "SCOUT_URL_NAVER_AC": base + "/naver",
            "SCOUT_URL_GNEWS_SEARCH": base + "/gnews",
            "SCOUT_URL_HWAHAE": base + "/hwahae",
            "SCOUT_URL_YES24": base + "/yes24",
            "SCOUT_URL_OASIS": base + "/oasis",
            "SCOUT_TIMEOUT": "5",
        })
        os.environ.pop("SCOUT_OFFLINE", None)
        os.environ.pop("SCOUT_TTL_TRENDING", None)
        os.environ.pop("SCOUT_TTL_CATALOG", None)
        self.state.fail = False
        self.state.hits.clear()

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self.saved_env)
        self.tmp.cleanup()

    def test_live_then_cache_then_stale_then_snapshot(self) -> None:
        first = scout.get_trending_keywords(limit=5)
        self.assertEqual(first["meta"]["origin"], "live")
        self.assertEqual(len(first["keywords"]), 2)  # fixture has 2 items
        self.assertTrue(cache.cache_path("trending_KR").exists())
        self.assertEqual(self.state.hits.get("/trending"), 1)

        second = scout.get_trending_keywords(limit=5)
        self.assertEqual(second["meta"]["origin"], "cache")
        self.assertEqual(self.state.hits.get("/trending"), 1, "캐시가 있으면 다시 요청하지 않는다")

        # 캐시를 아주 오래된 것으로 바꿔 만료시키고, 서버를 망가뜨리면 오래된 캐시로 폴백.
        cache_file = cache.cache_path("trending_KR")
        record = json.loads(cache_file.read_text(encoding="utf-8"))
        record["fetched_at"] = "2000-01-01T00:00:00+09:00"
        cache_file.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        self.state.fail = True
        stale = scout.get_trending_keywords(limit=5)
        self.assertEqual(stale["meta"]["origin"], "stale_cache")
        self.assertTrue(stale["meta"]["stale"])
        self.assertIn("실시간 조회 실패", stale["meta"]["notice"])
        self.assertEqual(len(stale["keywords"]), 2)

        # 캐시를 지우면 내장 스냅샷으로 폴백.
        for path in self.cache_dir.glob("*.json"):
            path.unlink()
        snap = scout.get_trending_keywords(limit=5)
        self.assertEqual(snap["meta"]["origin"], "snapshot")
        self.assertTrue(snap["meta"]["stale"])
        self.assertEqual(len(snap["keywords"]), 5)
        self.assertIn("스냅샷", snap["meta"]["notice"])

    def test_offline_mode_uses_cache_or_snapshot_only(self) -> None:
        os.environ["SCOUT_OFFLINE"] = "1"
        result = scout.get_popular_products("beauty", limit=3)
        self.assertEqual(result["meta"]["origin"], "snapshot")
        self.assertEqual(result["category"], "beauty")
        self.assertEqual(len(result["products"]), 3)
        self.assertEqual(self.state.hits, {}, "오프라인 모드에서는 요청이 나가면 안 된다")

    def test_related_and_angles_with_mock_sources(self) -> None:
        payload = scout.get_related_products("펩타이드", limit=5)
        self.assertEqual(payload["keyword"], "펩타이드")
        self.assertTrue(payload["related_keywords"])
        self.assertGreaterEqual(len(payload["related_products"]), 1)
        matched = payload["related_products"][0]
        self.assertEqual(matched["category"], "beauty")
        self.assertTrue(matched["match_reason"])
        self.assertGreaterEqual(len(payload["related_news"]), 1)
        self.assertIn("naver_search", payload["search_links"])
        origins = {item["origin"] for item in payload["meta"]["sources"]}
        self.assertIn("live", origins)

        angles = scout.suggest_content_angles("펩타이드", channel="threads", limit=5)
        self.assertEqual(angles["mode"], "keyword")
        self.assertGreaterEqual(len(angles["angles"]), 3)
        self.assertLessEqual(len(angles["angles"]), 5)
        for angle in angles["angles"]:
            self.assertEqual(angle["format"], "스레드")
            self.assertTrue(angle["title"])
            self.assertTrue(angle["hook"])
            self.assertTrue(angle["outline"])
            self.assertTrue(angle["evidence"])
            self.assertTrue(all(tag.startswith("#") for tag in angle["hashtags"]))
        self.assertNotIn("—", json.dumps(angles, ensure_ascii=False))

    def test_unknown_category_lists_valid_options(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            sources.normalize_category("우주선")
        message = str(ctx.exception)
        for key in ("beauty", "books", "snack", "living", "popular"):
            self.assertIn(key, message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
