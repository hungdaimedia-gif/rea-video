"""Export rea-video breakdowns into standard NLE & automation formats:
  - subtitles.srt          : Standard SubRip subtitles (CapCut / Premiere / DaVinci Resolve)
  - timeline.edl           : CMX 3600 EDL with shot cuts & production-method comments
  - remotion_blueprint.json: Clean shot/overlay/audio timeline for Remotion or custom renderers
  - cut_shots.ps1 / .sh    : Zero-dependency FFmpeg scripts to split the reference video by shot
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .util import read_json, write_json

EXPORT_FORMATS = ("all", "srt", "edl", "remotion", "ffmpeg")


def _fmt_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000.0)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_smpte(seconds: float, fps: float) -> str:
    fps_i = max(1, int(round(fps or 30.0)))
    total_frames = max(0, int(round(seconds * fps_i)))
    frames = total_frames % fps_i
    total_s = total_frames // fps_i
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h:02d}:{m:02d}:{s:02d}:{frames:02d}"


def build_srt(b: dict[str, Any]) -> str:
    """Build standard SRT content from packaging text cues or ASR transcript."""
    pack = b.get("packaging") or {}
    raw_cues = list(pack.get("text_cues") or [])
    entries: list[tuple[float, float, str]] = []
    for c in raw_cues:
        if c.get("kind") == "scene" or c.get("part_of_picture"):
            continue
        txt = (c.get("text") or "").strip()
        if not txt:
            continue
        t0 = float(c.get("t0", c.get("start", 0.0)) or 0.0)
        t1 = float(c.get("t1", c.get("end", t0 + 0.5)) or (t0 + 0.5))
        if t1 <= t0:
            t1 = t0 + 0.5
        entries.append((t0, t1, txt))

    # Fallback to ASR segments if no packaging text cues exist
    if not entries:
        speech = (b.get("audio") or {}).get("speech") or {}
        for seg in speech.get("segments") or []:
            txt = (seg.get("text") or "").strip()
            if not txt:
                continue
            t0 = float(seg.get("start", 0.0) or 0.0)
            t1 = float(seg.get("end", t0 + 0.5) or (t0 + 0.5))
            if t1 <= t0:
                t1 = t0 + 0.5
            entries.append((t0, t1, txt))

    entries.sort(key=lambda x: (x[0], x[1]))
    blocks: list[str] = []
    for idx, (t0, t1, txt) in enumerate(entries, start=1):
        blocks.append(f"{idx}\n{_fmt_srt_time(t0)} --> {_fmt_srt_time(t1)}\n{txt}\n")
    return "\n".join(blocks)


def build_edl(b: dict[str, Any], title: str | None = None) -> str:
    """Build CMX 3600 EDL for DaVinci Resolve / Premiere Pro / CapCut."""
    src = b.get("source") or {}
    fps = float(src.get("fps") or 30.0)
    clip_name = Path(src.get("filename") or src.get("path") or "source.mp4").name
    edl_title = (title or Path(clip_name).stem or "REA_VIDEO").upper()[:64]
    lines = [
        f"TITLE: {edl_title}",
        "FCM: NON-DROP FRAME",
        "",
    ]
    rec_cursor = 0.0
    for idx, sh in enumerate(b.get("shots") or [], start=1):
        s0 = float(sh.get("start", 0.0) or 0.0)
        s1 = float(sh.get("end", s0) or s0)
        dur = max(1.0 / max(fps, 1.0), s1 - s0)
        rec_start = rec_cursor
        rec_end = rec_cursor + dur
        rec_cursor = rec_end
        lbl = (sh.get("base") or {}).get("label", "unknown")
        lines.append(
            f"{idx:03d}  AX       V     C        "
            f"{_fmt_smpte(s0, fps)} {_fmt_smpte(s1, fps)} {_fmt_smpte(rec_start, fps)} {_fmt_smpte(rec_end, fps)}"
        )
        lines.append(f"* FROM CLIP NAME: {clip_name}")
        lines.append(f"* COMMENT: shot_{int(sh.get('index', idx)):03d} | method={lbl} | dur={dur:.2f}s")
        lines.append("")
    return "\n".join(lines)


def build_remotion_blueprint(b: dict[str, Any]) -> dict[str, Any]:
    """Build clean frame-accurate blueprint JSON for Remotion or automated video pipelines."""
    src = b.get("source") or {}
    fps = float(src.get("fps") or 30.0)
    duration = float(src.get("duration") or 0.0)
    w = int(src.get("width") or 1080)
    h = int(src.get("height") or 1920)
    audio = b.get("audio") or {}
    music = audio.get("music") or {}

    shots_out = []
    for sh in b.get("shots") or []:
        s0 = float(sh.get("start", 0.0) or 0.0)
        s1 = float(sh.get("end", s0) or s0)
        dur = max(0.0, s1 - s0)
        shots_out.append({
            "index": int(sh.get("index", len(shots_out) + 1)),
            "start_s": round(s0, 3),
            "end_s": round(s1, 3),
            "duration_s": round(dur, 3),
            "from_frame": int(round(s0 * fps)),
            "duration_in_frames": max(1, int(round(dur * fps))),
            "label": (sh.get("base") or {}).get("label", "unknown"),
            "confidence": (sh.get("base") or {}).get("confidence"),
            "description": (sh.get("vlm") or {}).get("description") or sh.get("description") or "",
            "prompt": (sh.get("vlm") or {}).get("prompt") or sh.get("prompt") or "",
        })

    overlays_out = []
    for c in (b.get("packaging") or {}).get("text_cues") or []:
        if c.get("kind") == "scene" or c.get("part_of_picture"):
            continue
        txt = (c.get("text") or "").strip()
        if not txt:
            continue
        t0 = float(c.get("t0", c.get("start", 0.0)) or 0.0)
        t1 = float(c.get("t1", c.get("end", t0 + 0.5)) or (t0 + 0.5))
        overlays_out.append({
            "text": txt,
            "kind": c.get("kind", "subtitle"),
            "from_frame": int(round(t0 * fps)),
            "duration_in_frames": max(1, int(round(max(0.1, t1 - t0) * fps))),
            "start_s": round(t0, 3),
            "end_s": round(t1, 3),
        })

    return {
        "schema": "rea-video.remotion_blueprint.v1",
        "composition": {
            "width": w,
            "height": h,
            "fps": round(fps, 3),
            "duration_s": round(duration, 3),
            "duration_in_frames": max(1, int(math.ceil(duration * fps))) if duration > 0 else 1,
        },
        "source": src.get("filename") or src.get("path") or "",
        "audio": {
            "bpm": music.get("bpm") or audio.get("bpm"),
            "has_voice": bool((audio.get("voice") or {}).get("present")),
            "has_music": bool(music.get("present")),
        },
        "shots": shots_out,
        "overlays": overlays_out,
    }


def build_ffmpeg_cut_scripts(b: dict[str, Any]) -> tuple[str, str]:
    """Generate PowerShell (.ps1) and Bash (.sh) scripts to split source video into per-shot clips."""
    src = b.get("source") or {}
    src_path = src.get("path") or src.get("filename") or "input.mp4"
    ps_lines = [
        f'$Src = "{src_path}"',
        '$OutDir = "shots_clips"',
        'New-Item -ItemType Directory -Force -Path $OutDir | Out-Null',
    ]
    sh_lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        f'SRC="{src_path}"',
        'OUTDIR="shots_clips"',
        'mkdir -p "$OUTDIR"',
    ]
    for sh in b.get("shots") or []:
        idx = int(sh.get("index", 0))
        s0 = float(sh.get("start", 0.0) or 0.0)
        dur = float(sh.get("duration", max(0.0, float(sh.get("end", s0)) - s0)) or 0.0)
        lbl = (sh.get("base") or {}).get("label", "shot")
        name = f"shot_{idx:03d}_{lbl}.mp4"
        ps_lines.append(
            f'ffmpeg -v error -y -ss {s0:.3f} -i $Src -t {dur:.3f} -c:v libx264 -crf 18 -c:a aac (Join-Path $OutDir "{name}")'
        )
        sh_lines.append(
            f'ffmpeg -v error -y -ss {s0:.3f} -i "$SRC" -t {dur:.3f} -c:v libx264 -crf 18 -c:a aac "$OUTDIR/{name}"'
        )
    return "\n".join(ps_lines) + "\n", "\n".join(sh_lines) + "\n"


def export_edit_bundle(
    out_dir: Path,
    *,
    fmt: str = "all",
    dest_dir: Path | None = None,
) -> dict[str, str]:
    if fmt not in EXPORT_FORMATS:
        raise ValueError(f"unsupported export format {fmt!r} (choose from {', '.join(EXPORT_FORMATS)})")
    out_dir = Path(out_dir)
    b = read_json(out_dir / "breakdown.json")
    dest = Path(dest_dir) if dest_dir else (out_dir / "edit_export")
    dest.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}

    if fmt in ("all", "srt"):
        p = dest / "subtitles.srt"
        p.write_text(build_srt(b), encoding="utf-8")
        written["srt"] = str(p)
    if fmt in ("all", "edl"):
        p = dest / "timeline.edl"
        p.write_text(build_edl(b), encoding="utf-8")
        written["edl"] = str(p)
    if fmt in ("all", "remotion"):
        p = write_json(dest / "remotion_blueprint.json", build_remotion_blueprint(b))
        written["remotion"] = str(p)
    if fmt in ("all", "ffmpeg"):
        ps_txt, sh_txt = build_ffmpeg_cut_scripts(b)
        p_ps = dest / "cut_shots.ps1"
        p_sh = dest / "cut_shots.sh"
        p_ps.write_text(ps_txt, encoding="utf-8")
        p_sh.write_text(sh_txt, encoding="utf-8")
        written["ffmpeg_ps1"] = str(p_ps)
        written["ffmpeg_sh"] = str(p_sh)
    return written
