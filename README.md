![GameScore MCP — from stage to soundtrack](assets/project-house-creative-hero.webp)

# GameScore MCP

**Give a scene a sound.** Describe the art, audition four original instrumental takes, repaint a section, then cut a loop on your own beat grid. A local [MCP](https://github.com/modelcontextprotocol/python-sdk) server for [ACE-Step 1.5](https://github.com/ACE-Music/ACE-Step-1.5), not a hosted music subscription. Model and audio stay on the machine running the service.

**Prototype status:** The automated tests use the real MCP transport with a simulated ACE-Step API and synthetic test tones. They check the audio processing and protocol, not the quality of the music. The pinned installer fetches the weights separately. No binary weights or recordings are committed. Native Windows, GPU performance and actual ACE-Step generation still need local validation.

## Quick start on Windows

Install Python 3.12 and Git. In PowerShell, clone the repo (or extract the ZIP and start inside its folder):

```powershell
git clone https://github.com/benclawbot/game-score-mcp.git
cd game-score-mcp
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The tests require **no GPU or downloaded checkpoint**. No PowerShell activation or policy changes are needed.

**macOS / Linux:** In this folder, run `python3 -m venv .venv`, then `.venv/bin/python -m pip install .` and `.venv/bin/python -m unittest discover -s tests -v`. In the examples below, substitute `.venv/bin/python` for the Windows interpreter.

## Install the pinned weights

[Official model files](https://huggingface.co/ACE-Music/Ace-Step1.5/tree/19671f406d603126926c1b7e2adc169acbcade22) · [Integrity manifest](gamescore/weights.json) · [Installer](gamescore/weights.py)

The public repo includes a pinned installer, **not** the 10.1 GB checkpoint binaries. Install ACE-Step in a separate checkout first. In GameScore, point the commands below at the **checkpoints** directory of that checkout **before** starting the provider. Use a fresh directory. The first check is offline; only the final command requests the checkpoint download.

~~~powershell
.\.venv\Scripts\python.exe -m pip install ".[weights]"
.\.venv\Scripts\python.exe -m gamescore.weights --dest C:\Music\ACE-Step-1.5\checkpoints
.\.venv\Scripts\python.exe -m gamescore.weights --dest C:\Music\ACE-Step-1.5\checkpoints --download
~~~

The pinned bundle includes Turbo, the VAE, Qwen3 embedding and the 1.7B music language model. It includes model implementation files as published upstream; use a trusted environment. No Hugging Face token is required. Allow ample free space for the runtime, downloads and outputs. Files are checked against Hugging Face LFS SHA-256 or regular Git blob IDs. Rerun to resume at a file boundary. Different existing files are left untouched. The offline tests verify integrity logic, not a full hardware download.

## Generate a real score

1. Install [ACE-Step 1.5](https://github.com/ACE-Music/ACE-Step-1.5#readme) separately. Check [hardware requirements](https://github.com/ACE-Music/ACE-Step-1.5/blob/main/docs/en/GPU_COMPATIBILITY.md) and free disk space first. Use the standard `acestep-v15-turbo` checkpoint. Start the API from the ACE-Step checkout with `uv run acestep-api` (Windows package: `start_api_server.bat`). Keep the API on **127.0.0.1:8001**, not a public interface. Wait for model initialization and check [health](http://127.0.0.1:8001/health).
2. Return to GameScore in a second terminal. The included MCP client runs a **Neon Heights** session. Rain on a rooftop arena, pink signs reflected in puddles, an amber tower overhead. Electric piano echoes the reflections and a brass hook rises over slap bass and a punchy breakbeat. **128 BPM · 4/4 · 32 bars · 60 s**, with four extra seconds for editing.
3. Submit once, copy the `job_id`, poll, then listen to the paths returned under `local_wav`.

```powershell
.\.venv\Scripts\python.exe -m gamescore.neon --render
# Replace JOB_ID; repeat only the status command every 5–15 seconds.
.\.venv\Scripts\python.exe -m gamescore.neon --status JOB_ID
# Example: take 2, first downbeat at sample frame 0. Adjust after listening.
.\.venv\Scripts\python.exe -m gamescore.neon --export JOB_ID --take 2 --start 0
```

A submission queues four **separate** generation jobs, one per seed. Status polls once and saves ready takes. The first beat and actual tempo can differ from the prompt. Use a DAW to inspect the waveform. Set `--start` to the first downbeat in sample frames; override the grid with `--bpm 127.8` or use `--bars 16` for a shorter clip.

## Connect your MCP host

Replace the path below with your installed virtual environment’s absolute Python path. On macOS/Linux the executable ends in `.venv/bin/python`.

```json
{
  "mcpServers": {
    "gamescore": {
      "command": "C:/Music/game-score-mcp/.venv/Scripts/python.exe",
      "args": ["-m", "gamescore"]
    }
  }
}
```

| Tool | Purpose |
|---|---|
| `score_scene` | Give a text description of artwork, a musical direction, tempo, key, bars and seed. Queues 1–4 instrumental takes. No image upload or vision model. |
| `get_job` | Fetch progress and save new WAVs. Reports sample rate, peak, RMS and local paths. Never re-submits. |
| `revise` | Repaint an inclusive, 1-based range of bars via a local upload of an existing take. Keeps the original intact. Requires provider repaint support. |
| `build_game_pack` | Export from a confirmed downbeat with optional tempo, bar count, wrap blend and level target. |

Try: *Score a moonlit cargo port. Turn the hanging chains into metallic percussion. Use rolling breaks and a detuned bass hook at 164 BPM in F Minor. Give me four 32-bar takes. Wait for my choice before exporting.*

## What’s in each game pack?

- **loop.wav**: 16-bit PCM. Length is rounded once to the nearest frame: sample rate × 240 × bars ÷ BPM. The optional 6 ms cosine blend folds post-roll onto the head without shortening the loop. Short sources are rejected, not padded.
- **manifest.json**: source hash, requested and reported seed/model, scene prompt, exact frame boundaries, grid, gain and seam step. Keep it private if the prompt is private.
- **preview.mp3** if FFmpeg with libmp3lame is on PATH. Use WAV for looping; compressed previews may add delay.

The default RMS target is −18 dBFS with gain and peak limits. This is not LUFS normalization or true-peak measurement. Play ten repetitions and compare on headphones and phone speakers with actual game sounds. A small sample discontinuity does not prove the transition works musically. Automated beat correction, adaptive stems and publication are outside this prototype.

## Privacy and limits

- The server uses stdio. ACE-Step is contacted only on 127.0.0.1 without redirects or environment proxies. Set `GAMESCORE_PORT` for a different local port. If needed, pass `ACESTEP_API_KEY` through your MCP host's private environment, never a prompt. Only run trusted local software.
- One server process per dedicated private workspace (`GAMESCORE_HOME`, default `~/.gamescore`). Prompts and paths are returned to your MCP host. A cloud-connected host may see them. No arbitrary input path or remote fetch tool.
- 10–180 seconds including handles, 8 pending takes, 48 job folders, 8 packs/job and 80 MiB per WAV response. Archive old folders manually outside the workspace. Keep the port and workspace unchanged between polls. On an unconfirmed submission, check the local queue before trying again. Retry interrupted downloads with `get_job`.
- [API contract](https://github.com/ACE-Music/ACE-Step-1.5/blob/main/docs/en/API.md) · [Model card](https://huggingface.co/ACE-Music/Ace-Step1.5) · [MIT license for this code](LICENSE). Check the deployed model and each source’s rights before releasing audio.
