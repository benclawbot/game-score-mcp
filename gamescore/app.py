"""GameScore: private, local-only scene scoring via the official Python MCP SDK."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Annotated
import uuid

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from . import ace, audio

studio = FastMCP("GameScore", log_level="WARNING", instructions=(
    "Describe the scene and music with score_scene, then poll get_job no faster than "
    "once every 5 seconds. Listen to the WAVs before choosing a downbeat for export. "
    "The tempo is a request, not a measurement. Artifacts stay on the owner's computer."
))
HOME = Path(os.environ.get("GAMESCORE_HOME", Path.home() / ".gamescore")).expanduser().absolute()
MAX_JOBS, MAX_PENDING, MAX_PACKS = 48, 8, 8
MODEL = "acestep-v15-turbo"
JobID = Annotated[str, Field(pattern="^[0-9a-f]{32}$")]
Take = Annotated[int, Field(ge=1, le=4)]
BPM = Annotated[int, Field(ge=60, le=220)]
Bars = Annotated[int, Field(ge=1, le=64)]
Seed = Annotated[int, Field(ge=1, le=2147483643)]
Brief = Annotated[str, Field(min_length=1, max_length=600)]


def _folder(job_id):
    if not re.fullmatch("[a-f0-9]{32}", job_id):
        raise ValueError("Invalid job identifier.")
    root = HOME / job_id
    if root.is_symlink() or (root / "session.json").is_symlink():
        raise ValueError("Job links are not allowed.")
    return root


def _save(job):
    root = _folder(job["id"])
    tmp = root / (uuid.uuid4().hex + ".part")
    with tmp.open("x", encoding="utf-8") as f:
        json.dump(job, f, indent=2)
    tmp.replace(root / "session.json")


def _load(job_id):
    path = _folder(job_id) / "session.json"
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Unknown job or invalid session.")
    job = json.loads(path.read_text(encoding="utf-8"))
    if job.get("id") != job_id:
        raise ValueError("Corrupt job.")
    return job


def _audio(job, take):
    if not 1 <= take <= len(job["takes"]):
        raise ValueError("No such take.")
    row = job["takes"][take - 1]
    if row["state"] != "ready":
        raise ValueError("First poll get_job for a ready take.")
    wav = _folder(job["id"]) / f"take-{take}.wav"
    if wav.is_symlink() or not wav.is_file() or wav.stat().st_size > ace.MAX_AUDIO:
        raise ValueError("Invalid local take.")
    raw = wav.read_bytes()
    if hashlib.sha256(raw).hexdigest() != row["audio"]["sha256"]:
        raise ValueError("Local take has changed.")
    return raw


def _view(job):
    rows = []
    for i, item in enumerate(job["takes"], start=1):
        row = {k:v for k,v in item.items() if k != "task"}
        if row["state"] == "ready":
            row["local_wav"] = str(_folder(job["id"]) / f"take-{i}.wav")
        rows.append(dict(take=i, **row))
    return {
        "job_id": job["id"], "ready": sum(t["state"] == "ready" for t in rows),
        "pending": sum(t["state"] == "pending" for t in rows),
        "prompt": job["prompt"], "nominal_bpm": job["bpm"], "bars": job["bars"],
        "requested_model": job["model"], "request_seconds": job["request_seconds"],
        "edit": job.get("edit"), "takes": rows,
    }


def _queue(job, seeds, source=None):
    if HOME.is_symlink():
        raise ValueError("Use a dedicated non-symlink GAMESCORE_HOME.")
    HOME.mkdir(exist_ok=True, parents=True, mode=0o700)
    ids = [p.name for p in HOME.iterdir() if re.fullmatch("[0-9a-f]{32}", p.name)]
    if len(ids) >= MAX_JOBS:
        raise ValueError("Archive old job folders outside the workspace first.")
    pending = sum(t["state"] == "pending" for i in ids
                  if (_folder(i) / "session.json").is_file() for t in _load(i)["takes"])
    if pending + len(seeds) > MAX_PENDING:
        raise ValueError("Poll existing jobs first; at most eight takes may be pending.")
    job.update(id=uuid.uuid4().hex, created=int(time.time()), takes=[])
    _folder(job["id"]).mkdir(mode=0o700)
    _save(job)
    for seed in seeds:
        try:
            task = ace.submit(job, seed, source)
        except ace.ProviderError as error:
            # A timed-out POST may already be running: never silently resubmit.
            job["takes"].append(dict(seed=seed, state="submission_unconfirmed", issue=str(error)))
            _save(job)
            break
        job["takes"].append(dict(seed=seed, state="pending", task=task))
        _save(job)
    return _view(job)


@studio.tool()
def score_scene(
    artwork_description: Brief,
    direction: Brief = "Arcade funk, slap bass, electric keys and syncopated synth brass",
    bpm: BPM = 128,
    bars: Bars = 32,
    seed: Seed = 1301,
    takes: Take = 4,
    key: Annotated[str, Field(pattern="^[A-G][#b]? (Major|Minor)$")] = "D Minor",
) -> dict:
    """Queue 1–4 different seeds from a text description, not an image or URL.
    Describe the visual details and how they should sound. Returns a job ID.
    Each take requests 4/4 bars plus four seconds of handles (10–180s total).
    """
    if not artwork_description.strip() or not direction.strip():
        raise ValueError("Describe the scene and sound.")
    duration = 240 * bars / bpm + 4
    if not 10 <= duration <= 180:
        raise ValueError("Choose a tempo and bar count yielding 6–176 seconds of music.")
    prompt = (f"Original instrumental game score, no vocals. {direction.strip()}. "
              f"Scene: {artwork_description.strip()}. {bpm} BPM, 4/4, {key}. "
              "Clear first downbeat, stable pulse, memorable instrumental hook, "
              "eight-bar variations, leave space for game cues, no fade out.")
    return _queue(dict(model=MODEL, prompt=prompt, bpm=bpm, bars=bars, key=key,
                       request_seconds=round(duration, 6)), range(seed, seed + takes))


@studio.tool()
def get_job(job_id: JobID) -> dict:
    """Poll once; privately save new WAVs. Progress = ready, pending and per-take states.
    Pending includes queued/rendering and recoverable download errors. Never re-submits.
    """
    job = _load(job_id)
    tasks = {t["task"] for t in job["takes"] if t["state"] == "pending"}
    if not tasks:
        return _view(job)
    try:
        result = ace.poll(tasks)
    except ace.ProviderError as err:
        return dict(_view(job), issue=str(err))
    for i, row in enumerate(job["takes"], start=1):
        if row["state"] != "pending":
            continue
        item = result.get(row["task"], {})
        row.pop("issue", None)
        if item.get("status") == 0:
            continue
        if item.get("status") == 2:
            row.update(state="failed", issue="Generation failed on the local provider.")
        elif item.get("status") == 1:
            try:
                raw, info = ace.download(item)
                meta = audio.save_take(_folder(job_id) / f"take-{i}.wav", raw)
                row.update(state="ready", audio=meta, **info)
            except ace.ProviderError as err:
                row["issue"] = str(err)
            except ValueError:
                row.update(state="failed", issue="Invalid or silent WAV; check provider output.")
        else:
            row["issue"] = "Missing or invalid task status; check the provider queue."
        _save(job)
    return _view(job)


@studio.tool()
def revise(
    job_id: JobID, take: Take, first_bar: Bars, last_bar: Bars, direction: Brief,
    seed: Seed = 7301,
    downbeat_frame: Annotated[int, Field(ge=0, le=8_640_000)] = 0,
) -> dict:
    """Submit one non-destructive repaint of a saved take; bars are 1-based inclusive
    at the requested tempo. Provider support required; check the result by ear.
    """
    old = _load(job_id)
    if not first_bar <= last_bar <= old["bars"] or not direction.strip():
        raise ValueError("Supply a direction and a valid inclusive bar range.")
    raw = _audio(old, take)
    meta = old["takes"][take - 1]["audio"]
    width = 240 / old["bpm"]
    origin = downbeat_frame / meta["rate"]
    start, end = origin + (first_bar - 1) * width, origin + last_bar * width
    if end > meta["frames"] / meta["rate"] or not 10 <= meta["seconds"] <= 180:
        raise ValueError("Source duration does not fit this repaint.")
    job = {k:old[k] for k in ("model", "bpm", "bars", "key")}
    job.update(prompt=f"Instrumental. {direction.strip()}. Prior score: {old['prompt'][:1250]}",
               request_seconds=meta["seconds"],
               edit=dict(parent=job_id, take=take, start=start, end=end))
    return _queue(job, [seed], source=raw)


@studio.tool()
def build_game_pack(
    job_id: JobID, take: Take,
    downbeat_frame: Annotated[int, Field(ge=0, le=8_640_000)],
    bars: Bars | None = None,
    grid_bpm: Annotated[float, Field(ge=60, le=220, allow_inf_nan=False)] | None = None,
    blend_ms: Annotated[int, Field(ge=0, le=100)] = 6,
    target_rms_dbfs: Annotated[int, Field(ge=-30, le=-12)] = -18,
) -> dict:
    """Export a new private loop WAV, cue manifest and optionally an FFmpeg MP3 preview.
    Set downbeat_frame by listening/inspection (zero if the file starts on beat).
    Grid defaults to requested BPM, not measured tempo. Check the loop before shipping.
    """
    job = _load(job_id)
    raw = _audio(job, take)
    folder = _folder(job_id)
    if len(list(folder.glob("pack-*"))) >= MAX_PACKS:
        raise ValueError("Archive previous packs first (limit eight per job).")
    dest = folder / ("pack-" + uuid.uuid4().hex)
    row = job["takes"][take - 1]
    provenance = dict(job_id=job_id, take=take, requested_seed=row["seed"],
                      reported_seed=row["reported_seed"], requested_model=job["model"],
                      reported_model=row["reported_model"], source_sha256=row["audio"]["sha256"],
                      source_prompt=job["prompt"], edit=job.get("edit"),
                      rights="Local output. Check source rights and the deployed model license.",
                      model_card="https://huggingface.co/ACE-Music/Ace-Step1.5")
    result = audio.export(dest, raw, provenance, bars or job["bars"], grid_bpm or job["bpm"],
                          downbeat_frame, blend_ms, target_rms_dbfs)
    return dict(local_folder=str(dest), **result)


def main():
    if os.name == "posix":
        os.umask(0o077)
    studio.run(transport="stdio")
