#!/usr/bin/env python3
"""공식 MCP Python SDK 클라이언트로 붙는 상호운용 테스트.

tests/test_mcp.py 가 프로토콜을 생 JSON-RPC 로 검증한다면, 이 테스트는
실제 클라이언트 라이브러리(mcp.client.stdio + ClientSession)가 이 서버를
정상적으로 인식하고 툴을 호출하는지 확인한다. 오프라인 스냅샷으로만 돈다.

    python tests/test_sdk_client.py
    (mcp 패키지가 설치된 환경에서만 실행된다)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = REPO_ROOT / "src" / "server.py"
SNAPSHOT_DIR = REPO_ROOT / "data" / "snapshots"

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ModuleNotFoundError:  # pragma: no cover
    raise unittest.SkipTest("mcp 패키지가 설치되어 있지 않습니다.") from None


def _field(obj: object, *names: str):
    """mcp 1.x(snake/camel 혼용)와 2.x 모두에서 같은 값을 꺼낸다."""
    for name in names:
        if hasattr(obj, name):
            return getattr(obj, name)
    raise AttributeError(f"{type(obj).__name__}에서 {names} 를 찾지 못했습니다.")


async def exercise(cache_dir: Path) -> dict:
    env = {
        **os.environ,
        "SCOUT_OFFLINE": "1",
        "SCOUT_CACHE_DIR": str(cache_dir),
        "SCOUT_SNAPSHOT_DIR": str(SNAPSHOT_DIR),
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_PATH)],
        env=env,
        cwd=str(REPO_ROOT),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            tools = await session.list_tools()
            trending = await session.call_tool("get_trending_keywords", {"limit": 2})
            beauty = await session.call_tool("get_popular_products",
                                             {"category": "beauty", "limit": 2})
            angle = await session.call_tool("suggest_content_angles",
                                            {"keyword": "앰플", "channel": "reels", "limit": 2})
            return {
                "server_name": _field(init, "server_info", "serverInfo").name,
                "protocol": _field(init, "protocol_version", "protocolVersion"),
                "tools": sorted(tool.name for tool in tools.tools),
                "trending": json.loads(trending.content[0].text),
                "beauty": json.loads(beauty.content[0].text),
                "angles": json.loads(angle.content[0].text),
            }


class SDKClientInteropTest(unittest.TestCase):
    def test_official_client_can_use_server(self) -> None:
        with tempfile.TemporaryDirectory(prefix="scout-mcp-sdk-") as raw:
            result = asyncio.run(exercise(Path(raw)))

        self.assertEqual(result["server_name"], "trend-product-scout-mcp")
        self.assertEqual(result["tools"], [
            "get_popular_products",
            "get_related_products",
            "get_trending_keywords",
            "suggest_content_angles",
        ])
        self.assertEqual(result["trending"]["meta"]["origin"], "snapshot")
        self.assertEqual(len(result["trending"]["keywords"]), 2)
        self.assertEqual(result["beauty"]["category"], "beauty")
        self.assertEqual(len(result["beauty"]["products"]), 2)
        self.assertEqual(result["angles"]["angles"][0]["format"], "릴스")


if __name__ == "__main__":
    unittest.main(verbosity=2)
