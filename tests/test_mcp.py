#!/usr/bin/env python3
"""MCP 서버 stdio 프로토콜 검증 테스트.

실제로 `python src/server.py` 프로세스를 띄우고 stdin/stdout으로 JSON-RPC 2.0 메시지를
주고받으며 다음을 검증한다. 네트워크는 타지 않는다(SCOUT_OFFLINE=1, 스냅샷 폴백).

  1) initialize       : 프로토콜 버전 협상과 서버 정보
  2) tools/list       : 툴 4종 노출, 입력 스키마, readOnlyHint/openWorldHint
  3) get_trending_keywords : 스냅샷 폴백, limit/include_news, 잘못된 geo 오류
  4) get_popular_products  : 5개 카테고리 + 한글 별칭 + limit + 오류
  5) get_related_products  : 상품 매칭, 오프라인 안내, 필수 인자 오류
  6) suggest_content_angles: 키워드형·트렌드형 앵글, 채널, 긴 줄표 없음
  7) 오류 처리 후 서버 생존

실행:
    python tests/test_mcp.py          # 표준 unittest 러너
    python -m pytest tests/ -q        # pytest 가 있으면 그대로 실행 가능
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = REPO_ROOT / "src" / "server.py"
SNAPSHOT_DIR = REPO_ROOT / "data" / "snapshots"
PYTHON = sys.executable

EXPECTED_TOOLS = {
    "get_trending_keywords",
    "get_popular_products",
    "get_related_products",
    "suggest_content_angles",
}
CATEGORY_KEYS = ["beauty", "books", "snack", "living", "popular"]


class StdioMCPClient:
    """MCP stdio 클라이언트 (JSON-RPC 2.0, 줄 단위 프레이밍)."""

    def __init__(self, cache_dir: Path, stderr_path: Path) -> None:
        env = {
            **os.environ,
            "SCOUT_OFFLINE": "1",
            "SCOUT_CACHE_DIR": str(cache_dir),
            "SCOUT_SNAPSHOT_DIR": str(SNAPSHOT_DIR),
            "PYTHONPATH": str(REPO_ROOT),
            "PYTHONIOENCODING": "utf-8",
        }
        self._stderr_file = open(stderr_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [PYTHON, str(SERVER_PATH)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr_file,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=env,
            cwd=str(REPO_ROOT),
        )
        self._messages: "queue.Queue[dict | None]" = queue.Queue()
        self._next_id = 0
        threading.Thread(target=self._read_stdout, daemon=True).start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self._messages.put(json.loads(line))
            except json.JSONDecodeError:
                self._messages.put({"__unparsed__": line})
        self._messages.put(None)

    def _send(self, payload: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _wait_for(self, request_id: int, timeout: float = 30.0) -> dict:
        import time

        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"응답 대기 시간 초과 (id={request_id})")
            try:
                message = self._messages.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError(f"응답 대기 시간 초과 (id={request_id})") from exc
            if message is None:
                raise RuntimeError("서버 프로세스가 예기치 않게 종료되었습니다.")
            if message.get("id") == request_id:
                return message

    def request(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        request_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method,
                    "params": params or {}})
        return self._wait_for(request_id)

    def notify(self, method: str, params: dict | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def initialize(self) -> dict:
        response = self.request("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {"roots": {"listChanged": False}},
            "clientInfo": {"name": "unittest-stdio-client", "version": "1.0.0"},
        })
        self.notify("notifications/initialized")
        return response

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        response = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        self.assert_jsonrpc_ok(response)
        return response["result"]

    @staticmethod
    def assert_jsonrpc_ok(response: dict) -> None:
        if "error" in response:
            raise AssertionError(f"JSON-RPC 오류: {response['error']}")
        if "result" not in response:
            raise AssertionError(f"result 없음: {response}")

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        if self.proc.stdout:
            self.proc.stdout.close()
        self._stderr_file.close()


def text_payload(result: dict) -> dict:
    contents = result.get("content") or []
    if not contents or contents[0].get("type") != "text":
        raise AssertionError(f"text content 없음: {result}")
    return json.loads(contents[0]["text"])


def error_text(result: dict) -> str:
    contents = result.get("content") or []
    return " ".join(item.get("text", "") for item in contents)


class MCPProtocolTest(unittest.TestCase):
    """서버 프로세스를 실제로 띄워 프로토콜과 툴 응답을 검증한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmpdir = tempfile.TemporaryDirectory(prefix="scout-mcp-test-")
        tmp = Path(cls.tmpdir.name)
        cls.client = StdioMCPClient(tmp / "cache", tmp / "server_stderr.log")
        cls.snacks = json.loads(
            (SNAPSHOT_DIR / "snack_oasis.json").read_text(encoding="utf-8")
        )["payload"]["products"]
        # 스냅샷에 실제로 있는 단어를 키워드로 써야 오프라인에서도 매칭을 검증할 수 있다.
        cls.match_keyword = "만두"
        if not any(cls.match_keyword in p["name"] for p in cls.snacks):
            cls.match_keyword = cls.snacks[0]["name"].split()[0]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.close()
        log_path = Path(cls.tmpdir.name) / "server_stderr.log"
        if log_path.exists():
            for line in log_path.read_text(encoding="utf-8").splitlines():
                if "Traceback" in line or "Error" in line:
                    print(f"[server stderr] {line}", file=sys.stderr)
        cls.tmpdir.cleanup()

    # -- 1) 초기화 --------------------------------------------------------
    def test_01_initialize_negotiates_protocol(self) -> None:
        response = self.client.initialize()
        self.assertIn("result", response)
        result = response["result"]
        self.assertIn("protocolVersion", result)
        self.assertEqual(result["serverInfo"]["name"], "trend-product-scout-mcp")
        self.assertIn("tools", result.get("capabilities", {}))

    def test_02_ping(self) -> None:
        response = self.client.request("ping")
        self.assertEqual(response.get("result"), {})

    # -- 2) 툴 목록 -------------------------------------------------------
    def test_03_tools_list_exposes_four_tools(self) -> None:
        response = self.client.request("tools/list")
        tools = response["result"]["tools"]
        names = {tool["name"] for tool in tools}
        self.assertEqual(names, EXPECTED_TOOLS)

        by_name = {tool["name"]: tool for tool in tools}
        for tool in tools:
            self.assertTrue(tool.get("description"), f"{tool['name']}: 설명 없음")
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertIs(tool["annotations"]["readOnlyHint"], True, tool["name"])
            self.assertIs(tool["annotations"]["destructiveHint"], False, tool["name"])
            self.assertIs(tool["annotations"]["openWorldHint"], True, tool["name"])

        related = by_name["get_related_products"]
        self.assertIn("keyword", related["inputSchema"]["properties"])
        self.assertIn("keyword", related["inputSchema"]["required"])
        angle_props = by_name["suggest_content_angles"]["inputSchema"]["properties"]
        for prop in ("keyword", "channel", "limit", "geo"):
            self.assertIn(prop, angle_props)

    # -- 3) get_trending_keywords ----------------------------------------
    def test_04_trending_uses_snapshot_when_offline(self) -> None:
        payload = text_payload(self.client.call_tool("get_trending_keywords"))
        self.assertEqual(payload["tool"], "get_trending_keywords")
        self.assertEqual(payload["geo"], "KR")
        self.assertEqual(payload["meta"]["origin"], "snapshot")
        self.assertTrue(payload["meta"]["offline"])
        self.assertEqual(len(payload["keywords"]), 10)
        self.assertEqual([k["rank"] for k in payload["keywords"]], list(range(1, 11)))
        for item in payload["keywords"]:
            self.assertTrue(item["keyword"])
            self.assertIn("news", item)
            self.assertEqual(item["news_count"], len(item["news"]))

    def test_05_trending_limit_and_news_toggle(self) -> None:
        payload = text_payload(self.client.call_tool(
            "get_trending_keywords", {"limit": 3, "include_news": False}
        ))
        self.assertEqual(len(payload["keywords"]), 3)
        for item in payload["keywords"]:
            self.assertNotIn("news", item)

    def test_06_trending_rejects_bad_geo(self) -> None:
        result = self.client.call_tool("get_trending_keywords", {"geo": "KOREA"})
        self.assertTrue(result.get("isError"))
        self.assertIn("2자리", error_text(result))

    def test_07_trending_unknown_geo_without_snapshot_errors(self) -> None:
        result = self.client.call_tool("get_trending_keywords", {"geo": "ZZ"})
        self.assertTrue(result.get("isError"))
        self.assertTrue(error_text(result))

    # -- 4) get_popular_products -----------------------------------------
    def test_08_popular_products_all_categories(self) -> None:
        for category in CATEGORY_KEYS:
            with self.subTest(category=category):
                payload = text_payload(self.client.call_tool(
                    "get_popular_products", {"category": category, "limit": 3}
                ))
                self.assertEqual(payload["tool"], "get_popular_products")
                self.assertEqual(payload["category"], category)
                self.assertEqual(payload["meta"]["origin"], "snapshot")
                self.assertEqual(len(payload["products"]), 3)
                self.assertEqual([p["rank"] for p in payload["products"]], [1, 2, 3])
                for product in payload["products"]:
                    self.assertTrue(product["name"])
                    self.assertIn("price", product)
                    self.assertIn("url", product)
                    self.assertIsInstance(product["tags"], list)
                keys = [c["key"] for c in payload["available_categories"]]
                self.assertEqual(keys, CATEGORY_KEYS)

    def test_09_popular_products_accepts_korean_alias(self) -> None:
        payload = text_payload(self.client.call_tool(
            "get_popular_products", {"category": "뷰티", "limit": 2}
        ))
        self.assertEqual(payload["category"], "beauty")
        self.assertEqual(payload["category_label"], "뷰티")
        self.assertEqual(len(payload["products"]), 2)

    def test_10_popular_products_unknown_category_errors(self) -> None:
        result = self.client.call_tool("get_popular_products", {"category": "우주선"})
        self.assertTrue(result.get("isError"))
        message = error_text(result)
        for key in CATEGORY_KEYS:
            self.assertIn(key, message)

    # -- 5) get_related_products -----------------------------------------
    def test_11_related_products_matches_catalog_offline(self) -> None:
        result = self.client.call_tool(
            "get_related_products",
            {"keyword": self.match_keyword, "include_news": False, "limit": 5},
        )
        payload = text_payload(result)
        self.assertEqual(payload["tool"], "get_related_products")
        self.assertEqual(payload["keyword"], self.match_keyword)
        self.assertGreaterEqual(len(payload["related_products"]), 1)
        top = payload["related_products"][0]
        self.assertEqual(top["category"], "snack")
        self.assertIn(self.match_keyword, top["name"])
        self.assertTrue(top["match_reason"])
        self.assertEqual(payload["related_news"], [])
        self.assertIn("naver_search", payload["search_links"])
        # 오프라인이라 자동완성은 못 썼고, 그 사실이 notice 에 남는다.
        notices = payload["meta"]["notice"] or ""
        self.assertIn("연관 검색어", notices)

    def test_12_related_products_offline_news_notice(self) -> None:
        payload = text_payload(self.client.call_tool(
            "get_related_products", {"keyword": self.match_keyword}
        ))
        self.assertEqual(payload["related_news"], [])
        notices = payload["meta"]["notice"] or ""
        self.assertIn("관련 뉴스", notices)

    def test_13_related_products_requires_keyword(self) -> None:
        result = self.client.call_tool("get_related_products", {})
        self.assertTrue(result.get("isError"))
        self.assertTrue(error_text(result))

    def test_14_related_products_rejects_bad_category(self) -> None:
        result = self.client.call_tool(
            "get_related_products", {"keyword": self.match_keyword, "category": "우주선"}
        )
        self.assertTrue(result.get("isError"))

    # -- 6) suggest_content_angles ----------------------------------------
    def test_15_angles_from_keyword(self) -> None:
        result = self.client.call_tool(
            "suggest_content_angles",
            {"keyword": self.match_keyword, "channel": "threads", "limit": 5},
        )
        payload = text_payload(result)
        self.assertEqual(payload["tool"], "suggest_content_angles")
        self.assertEqual(payload["mode"], "keyword")
        self.assertEqual(payload["channel"], "스레드")
        self.assertTrue(payload["angles"])
        self.assertLessEqual(len(payload["angles"]), 5)
        for angle in payload["angles"]:
            self.assertEqual(angle["format"], "스레드")
            self.assertIn("type", angle)
            self.assertTrue(angle["title"])
            self.assertTrue(angle["hook"])
            self.assertTrue(angle["outline"])
            self.assertTrue(angle["evidence"])
            self.assertTrue(all(tag.startswith("#") for tag in angle["hashtags"]))
        self.assertNotIn("—", json.dumps(payload, ensure_ascii=False))

    def test_16_angles_from_trending_without_keyword(self) -> None:
        payload = text_payload(self.client.call_tool(
            "suggest_content_angles", {"limit": 3, "channel": "auto"}
        ))
        self.assertEqual(payload["mode"], "trending")
        self.assertIsNone(payload["keyword"])
        self.assertEqual(payload["meta"]["origin"], "snapshot")
        self.assertEqual(len(payload["angles"]), 3)
        self.assertEqual(payload["angles"][0]["format"], "스레드")
        self.assertEqual(payload["angles"][1]["format"], "릴스")
        self.assertNotIn("—", json.dumps(payload, ensure_ascii=False))

    def test_17_angles_rejects_bad_channel(self) -> None:
        result = self.client.call_tool(
            "suggest_content_angles", {"keyword": self.match_keyword, "channel": "팩스"}
        )
        self.assertTrue(result.get("isError"))
        self.assertIn("채널", error_text(result))
        self.assertIn("threads", error_text(result))

    # -- 7) 오류 처리 -----------------------------------------------------
    def test_18_unknown_tool_returns_error(self) -> None:
        result = self.client.call_tool("no_such_tool")
        self.assertTrue(result.get("isError"))

    def test_19_server_still_alive_after_errors(self) -> None:
        response = self.client.request("ping")
        self.assertEqual(response.get("result"), {})
        payload = text_payload(self.client.call_tool(
            "get_popular_products", {"category": "books", "limit": 1}
        ))
        self.assertEqual(payload["category"], "books")
        self.assertEqual(payload["meta"]["origin"], "snapshot")


if __name__ == "__main__":
    unittest.main(verbosity=2)
