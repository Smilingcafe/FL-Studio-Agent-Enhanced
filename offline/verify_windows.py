"""Run the configured MCP over stdio. Render the saved agent FLP only if explicitly requested."""

import argparse
import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def verify(args):
    here = Path(__file__).resolve().parent
    cmd = StdioServerParameters(
        command=sys.executable, args=[str(here / "studio.py"), "--config", str(here / "machine.local.json")]
    )
    async with (
        stdio_client(cmd) as streams,
        ClientSession(*streams, read_timeout_seconds=timedelta(seconds=1200)) as client,
    ):
        await client.initialize()

        async def call(name, **kw):
            reply = await client.call_tool(name, kw)
            if reply.isError:
                raise RuntimeError(str(reply.content))
            print(name, json.dumps(reply.structuredContent or str(reply.content), ensure_ascii=False))

        await call("plugins")
        if args.alias:
            await call("vst3_inspect", alias=args.alias)
        if args.render:
            await call("fl_export", project="@agent", min_seconds=args.min_seconds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--alias")
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--min-seconds", type=float, default=1)
    asyncio.run(verify(parser.parse_args()))
