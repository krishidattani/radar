"""Real MCP client handshake against a running Radar: initialize, tools/list, tools/call."""
import asyncio
import json
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000/mcp"


def show(label, obj, n=900):
    s = json.dumps(obj, indent=1, default=str)
    print(f"--- {label}\n{s[:n]}{' ...' if len(s) > n else ''}")


async def main():
    async with streamablehttp_client(URL) as (r, w, _):
        async with ClientSession(r, w) as s:
            init = await s.initialize()
            show("initialize", {"server": init.serverInfo.model_dump(), "protocol": init.protocolVersion})
            tools = await s.list_tools()
            show("tools/list", [t.name for t in tools.tools])
            for name, args in [("latest_companies", {"thesis_area": "robotics", "limit": 3}),
                               ("search_companies", {"query": "drone"}),
                               ("get_company", {"id": "dom:norirobotics.com"}),
                               ("run_stats", {})]:
                res = await s.call_tool(name, args)
                body = json.loads(res.content[0].text)
                show(f"tools/call {name} {args}", body, 1200)


asyncio.run(main())
