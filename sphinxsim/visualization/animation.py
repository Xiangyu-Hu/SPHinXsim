"""Shared frame-directory and video encoding utilities."""

from __future__ import annotations

from contextlib import contextmanager
import os
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any, Iterator

from sphinxsim.runtime.export_vtp import hash_file


def find_ffmpeg_executable(explicit_path: str | Path | None = None) -> str | None:
    """Locate ffmpeg via an explicit path, PATH, or a relative executable."""
    if explicit_path:
        found = shutil.which(str(explicit_path))
        if found:
            return found
        candidate = Path(explicit_path).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate.resolve())
        raise FileNotFoundError(f"ffmpeg executable was not found or is not executable: {explicit_path}")
    return shutil.which("ffmpeg")


@contextmanager
def animation_frame_directory(
    sequence_dir: str | Path | None,
    video_path: str | Path | None,
    ffmpeg_executable: str | Path | None = None,
) -> Iterator[Path]:
    """Provide persistent or temporary frames and check the encoder before rendering."""
    if video_path is not None and find_ffmpeg_executable(ffmpeg_executable) is None:
        raise RuntimeError(
            "ffmpeg was not found on PATH. Install ffmpeg, set --ffmpeg PATH, or use "
            "--sequence-dir DIR to retain PNG frames without encoding."
        )
    if sequence_dir is not None:
        directory = Path(sequence_dir).resolve()
        directory.mkdir(parents=True, exist_ok=True)
        yield directory
    elif video_path is not None:
        with tempfile.TemporaryDirectory(prefix="sphinxsim_animation_frames_") as temporary:
            yield Path(temporary)
    else:
        raise ValueError("A sequence directory or video path is required")


def encode_video(
    rendered_files: list[str | Path],
    video_path: str | Path,
    *,
    fps: float = 30.0,
    ffmpeg_executable: str | Path | None = None,
) -> dict[str, Any]:
    """Encode rendered PNG frames into a broadly compatible video."""
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("Animation frame rate must be greater than zero")
    frames = [Path(path).resolve() for path in rendered_files]
    if not frames:
        raise RuntimeError("No rendered PNG frames are available to encode")
    missing = [path for path in frames if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Rendered PNG frame is missing: {missing[0]}")

    ffmpeg = find_ffmpeg_executable(ffmpeg_executable)
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg was not found on PATH. Install ffmpeg, set --ffmpeg PATH, or render "
            "only a PNG sequence with --sequence-dir DIR."
        )
    destination = Path(video_path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sphinxsim_ffmpeg_") as tmp:
        concat_file = Path(tmp) / "frames.txt"
        duration = 1.0 / float(fps)
        concat_lines = []
        for frame in frames:
            quoted_path = "'" + str(frame).replace("'", "'\\''") + "'"
            concat_lines.append(f"file {quoted_path}\n")
            concat_lines.append(f"option framerate {float(fps)}\n")
            concat_lines.append(f"duration {duration:.12f}\n")
        concat_file.write_text("".join(concat_lines), encoding="utf-8")
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat",
            "-safe", "0", "-i", str(concat_file), "-vf",
            "pad=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p",
            "-r", str(float(fps)), "-c:v", "libx264", "-movflags", "+faststart",
            str(destination),
        ]
        print(f"🎬 Encoding {len(frames)} frames to {destination} at {float(fps):g} fps…", flush=True)
        proc = subprocess.run(command, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not destination.is_file():
            detail = "\n".join((proc.stderr or proc.stdout or "").splitlines()[-20:])
            raise RuntimeError(f"ffmpeg failed to encode animation: {detail}")

    print(f"✅ Encoded animation: {destination}", flush=True)
    return {
        "file": str(destination),
        "frames": len(frames),
        "fps": float(fps),
        "bytes": destination.stat().st_size,
        "sha256": hash_file(destination),
    }
