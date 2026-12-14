"""Thin wrappers around ffmpeg/ffprobe."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path


class AudioError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: int = 3600) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise AudioError(f"{cmd[0]} failed: {r.stderr.strip()[-400:]}")
    return r


def probe_duration(path: Path) -> float:
    r = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], 120)
    try:
        return float(r.stdout.strip())
    except ValueError as e:
        raise AudioError(f"could not read duration: {path.name}") from e


def to_mp3(src: Path, dst: Path) -> None:
    """Mono 16 kHz 64 kbps: small (about 5 MB per 10 minutes) and enough for speech."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
          "-c:a", "libmp3lame", "-b:a", "64k", str(dst)])


def split_to_mp3(src: Path, out_dir: Path, chunk_sec: float) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("chunk_*.mp3"):
        old.unlink()
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
          "-c:a", "libmp3lame", "-b:a", "64k", "-f", "segment", "-segment_time", str(chunk_sec),
          "-reset_timestamps", "1", str(out_dir / "chunk_%03d.mp3")])
    return sorted(out_dir.glob("chunk_*.mp3"))


def max_volume_db(path: Path) -> float | None:
    """Peak volume in dB. Very low means silence. None if it could not be read."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=600)
    m = re.search(r"max_volume:\s*(-?[\d.]+|-inf) dB", r.stderr)
    if not m:
        return None
    return float("-inf") if m.group(1) == "-inf" else float(m.group(1))


def to_wav16k(src: Path, dst: Path) -> None:
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)])
