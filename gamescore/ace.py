"""ACE-Step 1.5 asynchronous API. Tool callers cannot choose an HTTP origin or route."""
import json
import os
import re
from urllib.parse import parse_qs, urlsplit

import httpx

MAX_AUDIO = 80 * 1024**2
MAX_JSON = 1024**2


class ProviderError(Exception):
    """Only static, non-sensitive messages go across MCP."""


def _fetch(route, *, limit=MAX_JSON, fields=None, source=None, query=None):
    port = int(os.getenv("GAMESCORE_PORT", "8001"))
    if not 1024 <= port <= 65535:
        raise ValueError("Set GAMESCORE_PORT to your loopback ACE-Step port.")
    key = os.getenv("ACESTEP_API_KEY")
    headers = {"Accept-Encoding": "identity"}
    if key:
        headers["Authorization"] = "Bearer " + key
    opts = {}
    if source is not None:
        opts["files"] = {"src_audio": ("take.wav", source, "audio/wav")}
        opts["data"] = {k: str(v).lower() if isinstance(v, bool) else str(v)
                        for k, v in fields.items()}
    elif fields is not None:
        opts["json"] = fields
    method = "POST" if fields is not None else "GET"
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                          headers=headers, timeout=httpx.Timeout(30, connect=3),
                          follow_redirects=False) as client:
            with client.stream(method, route, params=query, **opts) as response:
                if response.status_code != 200 or response.headers.get(
                    "content-encoding", "identity"
                ) != "identity":
                    raise ProviderError(f"Unexpected provider response ({response.status_code}).")
                buf = bytearray()
                for chunk in response.iter_raw(65536):
                    if len(buf) + len(chunk) > limit:
                        raise ProviderError("Provider response too large.")
                    buf.extend(chunk)
                return bytes(buf)
    except (httpx.HTTPError, UnicodeError):
        raise ProviderError("ACE-Step unavailable. Check the local service and port.") from None


def _post(route, fields, source=None):
    try:
        doc = json.loads(_fetch(route, fields=fields, source=source))
        if isinstance(doc, dict) and doc.get("code") == 200 and not doc.get("error"):
            return doc["data"]
    except (KeyError, ValueError, RecursionError):
        pass
    raise ProviderError("Invalid response from the local ACE-Step server.")


def submit(job, seed, source=None):
    fields = dict(
        prompt=job["prompt"], lyrics="[Instrumental]", vocal_language="unknown",
        thinking=False, use_cot_caption=False, use_cot_language=False,
        model=job["model"], task_type="text2music", bpm=job["bpm"],
        key_scale=job["key"], time_signature="4", audio_format="wav",
        audio_duration=job["request_seconds"], use_random_seed=False, seed=seed,
        batch_size=1, inference_steps=8,
    )
    if source is not None:
        fields.update(task_type="repaint", chunk_mask_mode="explicit",
                      repainting_start=job["edit"]["start"],
                      repainting_end=job["edit"]["end"])
    data = _post("/release_task", fields, source)
    task = data.get("task_id") if isinstance(data, dict) else None
    if not isinstance(task, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,128}", task):
        raise ProviderError("Missing or malformed task ID; check the provider queue.")
    return task


def poll(tasks):
    rows = _post("/query_result", {"task_id_list": list(tasks)})
    if not isinstance(rows, list):
        raise ProviderError("Expected an array of tasks.")
    return {r["task_id"]: r for r in rows if isinstance(r, dict)
            and isinstance(r.get("task_id"), str) and r["task_id"] in tasks}


def download(row):
    try:
        data = row["result"]
        items = json.loads(data) if isinstance(data, str) else data
        if not isinstance(items, list) or len(items) != 1:
            raise ValueError
        item = items[0]
        url = urlsplit(item["file"])
        if url.scheme or url.netloc or url.path != "/v1/audio" or url.fragment:
            raise ValueError
        fields = parse_qs(url.query, strict_parsing=True, max_num_fields=1)
        path, = fields["path"]
        if (len(path) > 1024 or not path.lower().endswith(".wav")
                or ".." in path.replace("\\", "/").split("/")
                or re.search(r"[\x00-\x1f%?#]", path)):
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ProviderError("Invalid WAV result from provider.") from None
    # Never dereference the returned URL; rebuild the fixed loopback request.
    raw = _fetch("/v1/audio", query={"path": path}, limit=MAX_AUDIO)
    seed = str(item.get("seed_value", ""))
    model = item.get("dit_model")
    return raw, {
        "reported_seed": int(seed) if re.fullmatch("[0-9]{1,20}", seed) else None,
        "reported_model": model if isinstance(model, str)
        and re.fullmatch("[A-Za-z0-9_.-]{1,100}", model) else None,
    }
