"""WAV validation and sample-grid exports. No tempo or downbeat inference."""
import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import uuid

import numpy as np
import soundfile as sf


def read_pcm(raw):
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("Only RIFF WAV is supported.")
    try:
        with sf.SoundFile(io.BytesIO(raw)) as f:
            if (f.format not in ("WAV", "WAVEX") or f.channels not in (1, 2)
                    or f.subtype not in ("PCM_16", "PCM_24", "PCM_32", "FLOAT")
                    or not 8000 <= f.samplerate <= 48000
                    or not 1 <= len(f) <= 190 * f.samplerate):
                raise ValueError("Invalid audio dimensions.")
            pcm = f.read(dtype="float32", always_2d=True)
            if len(pcm) != len(f) or not np.isfinite(pcm).all():
                raise ValueError("Invalid or truncated PCM.")
            return pcm, f.samplerate
    except (sf.LibsndfileError, RuntimeError):
        raise ValueError("Invalid audio stream.") from None


def stats(pcm, rate):
    peak = float(np.max(np.abs(pcm)))
    rms = math.sqrt(float(np.mean(np.square(pcm, dtype="float64"))))
    if peak < 1e-6 or peak > 8:
        raise ValueError("Silent or out-of-range audio.")
    return dict(seconds=round(len(pcm) / rate, 6), rate=rate,
                channels=pcm.shape[1], frames=len(pcm),
                peak_dbfs=round(20 * math.log10(peak), 2),
                rms_dbfs=round(20 * math.log10(rms), 2),
                near_full_scale_samples=int(np.count_nonzero(np.abs(pcm) >= 0.9999)))


def write_wav(path, pcm, rate):
    tmp = path.with_suffix(".part-" + uuid.uuid4().hex)
    with tmp.open("xb") as dest:
        sf.write(dest, pcm, rate, format="WAV", subtype="PCM_16")
    digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
    tmp.replace(path)
    return digest


def save_take(path, raw):
    pcm, rate = read_pcm(raw)
    details = stats(pcm, rate)
    peak = float(np.max(np.abs(pcm)))
    gain = min(1, 0.999 / peak)
    details["export_gain"] = gain
    details["sha256"] = write_wav(path, pcm * gain, rate)
    return details


def cut(raw, bars, bpm, start, blend_ms, target_db):
    pcm, rate = read_pcm(raw)
    n = round(rate * 240 * bars / bpm)
    width = round(blend_ms * rate / 1000)
    if start + n + width > len(pcm):
        raise ValueError("Not enough audio. Use fewer bars, an earlier start or a shorter blend.")
    out = pcm[start:start+n].copy()
    if width:
        phase = np.linspace(0, np.pi, width, dtype=np.float32)[:, None]
        w = 0.5 - 0.5 * np.cos(phase)
        # Use the post-roll to wrap the attack, without shortening the rendered loop.
        out[:width] = out[:width] * w + pcm[start+n:start+n+width] * (1 - w)
    before = stats(out, rate)
    peak = float(np.max(np.abs(out)))
    gain = min(10 ** ((target_db - before["rms_dbfs"]) / 20), 0.89 / peak, 4.0)
    out *= gain
    return out, rate, dict(
        source_start_frame=start, loop_start_frame=0, loop_end_frame_exclusive=n,
        bars=bars, grid_bpm=bpm, blend_frames=width, gain=gain,
        target_rms_dbfs=target_db, **stats(out, rate),
        seam_step_peak=float(np.max(np.abs(out[-1] - out[0]))),
        review="Grid duration only. Verify downbeat, tempo drift, seam and mix by ear.",
    )


def export(folder, raw, meta, bars, bpm, start, blend_ms, target_db):
    pcm, rate, report = cut(raw, bars, bpm, start, blend_ms, target_db)
    folder.mkdir(mode=0o700)
    report.update(meta)
    report["sha256"] = write_wav(folder / "loop.wav", pcm, rate)
    report["audition_mp3"] = False
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        # Only our own PCM WAV, fixed command, clean environment, no network protocols.
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "PATH", "TEMP", "TMP") if k in os.environ}
        try:
            subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-n", "-protocol_whitelist",
                            "file", "-f", "wav", "-i", "loop.wav", "-codec:a", "libmp3lame",
                            "-b:a", "192k", "preview.mp3"], cwd=folder, check=True, timeout=30,
                           env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            report["audition_mp3"] = True
        except (subprocess.SubprocessError, OSError):
            (folder / "preview.mp3").unlink(missing_ok=True)
    (folder / "manifest.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
