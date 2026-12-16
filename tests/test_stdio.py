"""Real stdio MCP client/server, ephemeral loopback ACE contract fixture (no model)."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
from threading import Thread
import unittest
from urllib.parse import parse_qs, urlsplit

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import numpy as np
import soundfile as sf


def fixture():
    rate = 8000
    t = np.arange(64 * rate) / rate
    wave = np.column_stack([np.sin(2*np.pi*f*t) * 0.5 for f in (220, 330)])
    output = io.BytesIO()
    sf.write(output, wave, rate, format="WAV", subtype="FLOAT")
    return output.getvalue()


WAV = fixture()
TOKEN = "test-only-private-token"


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data):
        if isinstance(data, bytes):
            payload = data
        else:
            payload = json.dumps({"code": 200, "data": data, "error": None}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def auth(self):
        if self.headers.get("Authorization") == f"Bearer {TOKEN}":
            return True
        self.send_error(403)
        return False

    def do_POST(self):
        if not self.auth():
            return
        data = self.rfile.read(int(self.headers["Content-length"]))
        if self.path == "/release_task":
            if self.server.mode == "bad_post":
                self.send_error(503)
                return
            if "multipart/form-data" in self.headers["Content-Type"]:
                self.server.repaints.append(data)
            else:
                self.server.requests.append(json.loads(data))
            seq = len(self.server.requests) + len(self.server.repaints)
            self.reply({"task_id": f"id-{seq}", "status": "queued", "queue_position": seq})
        elif self.path == "/query_result":
            rows = []
            for task in json.loads(data)["task_id_list"]:
                mode = self.server.mode
                status = 0 if mode == "pending" else 2 if mode == "failed" else 1
                link = f"/v1/audio?path=%2Ftmp%2Fapi_audio%2F{task}.wav"
                if mode == "unexpected_url":
                    link = "https://example.com/private.wav"
                if mode == "traversal":
                    link = "/v1/audio?path=%2Ftmp%2F..%2Fprivate.wav"
                if mode == "missing":
                    continue
                result = json.dumps([dict(file=link, seed_value="123",
                                          dit_model="acestep-v15-turbo", generation_info=TOKEN)])
                rows.append(dict(task_id=task, status=status, result=result))
            self.reply(rows[::-1])
        else:
            self.send_error(404)

    def do_GET(self):
        if not self.auth():
            return
        url = urlsplit(self.path)
        if url.path != "/v1/audio":
            self.send_error(404)
            return
        self.server.downloads.append(parse_qs(url.query)["path"][0])
        if self.server.mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "/other")
            self.end_headers()
            return
        self.reply(b"garbage" if self.server.mode == "invalid" else WAV)


class Scoring(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        cls.thread = Thread(target=cls.http.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.http.shutdown()
        cls.http.server_close()
        cls.thread.join()

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.http.requests, self.http.downloads, self.http.repaints = [], [], []
        self.http.mode = "pending"
        self.params = StdioServerParameters(command=sys.executable, args=["-m", "gamescore"], env={
            "GAMESCORE_HOME": self.work.name, "GAMESCORE_PORT": str(self.http.server_port),
            "ACESTEP_API_KEY": TOKEN, "HTTP_PROXY": "http://127.0.0.1:1",
        })

    async def run_client(self, scenario):
        async with stdio_client(self.params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                self.session = session
                await scenario()

    async def tool(self, name, error=False, **kwargs):
        result = await self.session.call_tool(name, kwargs)
        self.assertEqual(result.isError, error, str(result.content)[:500])
        self.assertNotIn(TOKEN, str(result.content))
        if not error:
            return result.structuredContent or json.loads(result.content[0].text)

    async def score(self, **kwargs):
        return await self.tool("score_scene", artwork_description="Neon Heights: wet neon rooftop", **kwargs)

    async def test_roundtrip_restart_export_repaint(self):
        async def queue():
            tools = (await self.session.list_tools()).tools
            self.assertEqual({t.name for t in tools}, {"get_job","score_scene","revise","build_game_pack"})
            job = await self.score()
            self.job = job["job_id"]
            self.assertEqual(job["pending"], 4)
            self.assertEqual([i["seed"] for i in self.http.requests], list(range(1301,1305)))
            for r in self.http.requests:
                self.assertEqual((r["bpm"], r["audio_duration"], r["time_signature"]), (128,64,"4"))
                self.assertEqual(r["task_type"], "text2music")
                self.assertEqual(r["batch_size"], 1)
                self.assertFalse(r["use_random_seed"])
                self.assertIn("wet neon", r["prompt"])
            self.assertEqual((await self.tool("get_job", job_id=self.job))["ready"], 0)

        async def retrieve():
            self.http.mode = "ready"
            job = await self.tool("get_job", job_id=self.job)
            self.assertEqual(job["ready"], 4)
            self.assertEqual(self.http.downloads, [f"/tmp/api_audio/id-{i}.wav" for i in range(1,5)])
            await self.tool("get_job", job_id=self.job)
            self.assertEqual(len(self.http.downloads), 4)
            self.assertEqual(job["takes"][0]["audio"]["seconds"],64)
            pack = await self.tool("build_game_pack", job_id=self.job, take=2, downbeat_frame=803)
            self.assertEqual(pack["frames"], 480000)
            root = Path(pack["local_folder"])
            loop = root / "loop.wav"
            self.assertEqual(pack["sha256"], hashlib.sha256(loop.read_bytes()).hexdigest())
            with sf.SoundFile(loop) as f:
                self.assertEqual((f.channels, len(f), f.samplerate), (2, 480000, 8000))
                pcm = f.read()
                self.assertLess(abs(20*np.log10(np.sqrt(np.mean(pcm**2)))+18), 0.1)
                self.assertEqual(len(np.tile(pcm,(10,1))), 4800000)
            self.assertTrue((root / "manifest.json").exists())
            if pack["audition_mp3"]:
                self.assertTrue((root / "preview.mp3").stat().st_size > 1000)
            await self.tool("build_game_pack", job_id=self.job, take=2, downbeat_frame=64000, error=True)
            rev = await self.tool("revise", job_id=self.job, take=2, first_bar=2, last_bar=5,
                                  direction="Bring in electric piano.")
            self.assertNotEqual(rev["job_id"], self.job)
            self.assertEqual(rev["edit"]["parent"], self.job)
            self.assertEqual((rev["edit"]["start"], rev["edit"]["end"]), (1.875, 9.375))
            body, = self.http.repaints
            for value in (b'name="src_audio"', b"RIFF", b"repaint", b"explicit", b"1.875", b"9.375"):
                self.assertIn(value, body)
            self.assertEqual((await self.tool("get_job",job_id=rev["job_id"]))["ready"], 1)
            self.assertTrue(loop.exists())
            for path in Path(self.work.name).rglob("*.json"):
                self.assertNotIn(TOKEN, path.read_text())

        await self.run_client(queue)
        await self.run_client(retrieve)

    def test_neon_client(self):
        def invoke(*argv):
            proc = subprocess.run(
                [sys.executable, "-m", "gamescore.neon", *argv], check=True,
                env={**os.environ, **self.params.env}, capture_output=True, timeout=40,
            )
            return json.loads(proc.stdout)
        job = invoke("--render")
        self.assertEqual(job["pending"], 4)
        self.http.mode = "ready"
        status = invoke("--status", job["job_id"])
        self.assertEqual(status["ready"], 4)
        pack = invoke("--export", job["job_id"], "--take", "1", "--start", "0")
        self.assertEqual(pack["seconds"], 60.0)

    async def test_bounds_and_no_provider_writes(self):
        async def check():
            for bad in (dict(bpm=10), dict(takes=5), dict(bars=64, bpm=60), dict(bars=1),
                        dict(key="unvalidated"),dict(seed=-1),dict(direction=" ")):
                await self.score(error=True, **bad)
            await self.tool("get_job", job_id="../../out", error=True)
            self.assertFalse(self.http.requests)
            await self.score()
            await self.score()
            await self.score(error=True)
            self.assertEqual(len(self.http.requests), 8)
        await self.run_client(check)

    async def test_provider_states_retries_and_no_redirect(self):
        async def check():
            job = (await self.score(takes=1))["job_id"]
            for mode in ("unexpected_url","traversal","missing","redirect"):
                self.http.mode = mode
                result = await self.tool("get_job", job_id=job)
                self.assertEqual(result["pending"], 1)
                self.assertIn("issue", result["takes"][0])
            self.assertEqual(len(self.http.downloads), 1)
            self.http.mode = "ready"
            self.assertEqual((await self.tool("get_job",job_id=job))["ready"], 1)
            for mode in ("invalid", "failed"):
                self.http.mode = mode
                bad = await self.score(takes=1)
                result = await self.tool("get_job",job_id=bad["job_id"])
                self.assertEqual(result["takes"][0]["state"], "failed")
            self.http.mode = "bad_post"
            uncertain = await self.score()
            self.assertEqual(uncertain["takes"][0]["state"], "submission_unconfirmed")
            self.assertEqual(len(uncertain["takes"]),1)
        await self.run_client(check)

    async def test_local_modification_rejected(self):
        async def check():
            job = await self.score(takes=1)
            self.http.mode = "ready"
            data = await self.tool("get_job", job_id=job["job_id"])
            path = Path(data["takes"][0]["local_wav"])
            path.write_bytes(b"modified")
            await self.tool("build_game_pack", job_id=job["job_id"], take=1,
                            downbeat_frame=0, error=True)
            self.assertEqual(list(path.parent.glob("pack-*")), [])
        await self.run_client(check)


if __name__ == "__main__":
    unittest.main()
