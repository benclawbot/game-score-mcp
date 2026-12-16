"""Neon Heights example: a plain Python client using the same tools as any MCP host."""
import argparse
import asyncio
import json
import os
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SCENE = {
    "artwork_description": (
        "Pink signs reflected across the rain on a rooftop arena, amber tower glowing above "
        "a midnight skyline. Sparkling electric piano echoes the wet lights; the tower gets "
        "a rising synth-brass answer."
    ),
    "direction": (
        "Bright arcade fighting groove. Snapped slap bass, punchy live breakbeat, playful "
        "syncopations, no four-on-the-floor, short dramatic stops every eight bars."
    ),
    "bars": 32, "bpm": 128, "seed": 1301, "takes": 4,
}


async def run(args):
    env = {k: os.environ[k] for k in ("GAMESCORE_HOME", "GAMESCORE_PORT", "ACESTEP_API_KEY")
           if k in os.environ}
    server = StdioServerParameters(command=sys.executable, args=["-m", "gamescore"], env=env)
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            if args.render:
                result = await client.call_tool("score_scene", SCENE)
            elif args.export:
                result = await client.call_tool("build_game_pack", dict(
                    job_id=args.export, take=args.take, downbeat_frame=args.start,
                    grid_bpm=args.bpm, bars=args.bars,
                ))
            else:
                result = await client.call_tool("get_job", {"job_id": args.status})
            if result.isError:
                print(result.content[0].text, file=sys.stderr)
                return 1
            data = result.structuredContent or json.loads(result.content[0].text)
            print(json.dumps(data, indent=2))
            if data.get("issue") or any(t["state"] in ("failed", "submission_unconfirmed")
                                        for t in data.get("takes", [])):
                return 2
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--render", action="store_true", help="Submit four new jobs. Run once.")
    action.add_argument("--status", metavar="ID", help="Poll an existing job, saving completed takes.")
    action.add_argument("--export", metavar="ID", help="Cut a local WAV on a user-confirmed grid.")
    parser.add_argument("--take", type=int, choices=[1,2,3,4])
    parser.add_argument("--start", type=int, help="First downbeat sample frame (zero based).")
    parser.add_argument("--bpm", type=float)
    parser.add_argument("--bars", type=int)
    args = parser.parse_args()
    if args.export and (args.take is None or args.start is None):
        parser.error("--export requires --take and --start")
    if not args.export and any(v is not None for v in (args.take,args.start,args.bpm,args.bars)):
        parser.error("Grid/take overrides require --export")
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
