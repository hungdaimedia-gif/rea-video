"""Tests for Vietnamese i18n (--lang vi), viral-audit, and export-edit NLE bundle."""
from __future__ import annotations

import json
from pathlib import Path

from rea_video.classify import LABEL_ZH
from rea_video.cli import main
from rea_video.export_edit import build_edl, build_ffmpeg_cut_scripts, build_remotion_blueprint, build_srt, export_edit_bundle
from rea_video.i18n import T, set_lang
from rea_video.viral import audit_breakdown, render_viral_markdown, run_viral_audit
from rea_video.visual import LABEL_SHORT


def _sample_breakdown() -> dict:
    return {
        "lang": "vi",
        "source": {
            "filename": "demo_short.mp4",
            "path": "/tmp/demo_short.mp4",
            "duration": 18.0,
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
        },
        "summary": {"verdict": "mixed", "confidence": 0.85, "vlm": "none", "shots": 4},
        "shots": [
            {"index": 1, "start": 0.0, "end": 2.2, "duration": 2.2, "base": {"label": "ai_video", "confidence": 0.9}, "features": {"motion_mean": 4.2}},
            {"index": 2, "start": 2.2, "end": 5.0, "duration": 2.8, "base": {"label": "live_action", "confidence": 0.88}, "features": {"motion_mean": 3.1}},
            {"index": 3, "start": 5.0, "end": 12.5, "duration": 7.5, "base": {"label": "static_hold", "confidence": 0.95}, "features": {"motion_mean": 0.2}},
            {"index": 4, "start": 12.5, "end": 18.0, "duration": 5.5, "base": {"label": "code_render", "confidence": 0.91}, "features": {"motion_mean": 2.5}},
        ],
        "packaging": {
            "text_cues": [
                {"id": "t1", "kind": "title", "t0": 0.2, "t1": 2.0, "text": "3 giây giữ chân người xem!"},
                {"id": "t2", "kind": "subtitle", "t0": 2.3, "t1": 4.8, "text": "Bí quyết cắt cảnh theo nhịp"},
                {"id": "t3", "kind": "subtitle", "t0": 13.0, "t1": 17.5, "text": "Lưu lại để áp dụng ngay"},
            ]
        },
        "audio": {
            "has_audio": True,
            "voice": {"present": True, "ratio": 0.85},
            "music": {"present": True, "ratio": 0.9, "bpm": 120.0, "beats": [0.0, 2.2, 5.0, 12.5]},
            "sfx": [{"t": 0.5, "kind": "whoosh"}],
        },
    }


def test_vietnamese_i18n_and_fallback():
    try:
        set_lang("vi")
        assert T("实拍", "live action", "quay thật") == "quay thật"
        assert T("实拍", "live action") == "live action"  # falls back to en when vi omitted
        assert LABEL_ZH["ai_video"] == "video AI tạo sinh"
        assert LABEL_SHORT["code_render"] == "Code/UI"
    finally:
        set_lang("zh")


def test_viral_audit_scores_and_markdown(tmp_path: Path):
    b = _sample_breakdown()
    (tmp_path / "breakdown.json").write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    audit, json_path, md_path = run_viral_audit(tmp_path, platform="tiktok", topic="AI chạy offline 16GB", lang_code="vi")
    assert json_path.is_file() and md_path.is_file()
    assert audit["hook_audit"]["score"] >= 80
    assert audit["pacing"]["beat_sync_ratio"] == 1.0
    # Shot #3 (7.5s static_hold) must be flagged as drop-off risk
    assert any(r["shot"] == 3 for r in audit["pacing"]["dropoff_risks"])
    md = md_path.read_text(encoding="utf-8")
    assert "AI chạy offline 16GB" in md
    assert "TIKTOK" in md
    assert "Shot #3" in md


def test_export_edit_all_formats(tmp_path: Path):
    b = _sample_breakdown()
    (tmp_path / "breakdown.json").write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    written = export_edit_bundle(tmp_path, fmt="all")
    assert set(written.keys()) == {"srt", "edl", "remotion", "ffmpeg_ps1", "ffmpeg_sh"}

    srt = Path(written["srt"]).read_text(encoding="utf-8")
    assert "00:00:00,200 --> 00:00:02,000" in srt
    assert "3 giây giữ chân người xem!" in srt

    edl = Path(written["edl"]).read_text(encoding="utf-8")
    assert "TITLE: DEMO_SHORT" in edl
    assert "shot_001 | method=ai_video" in edl

    rm = json.loads(Path(written["remotion"]).read_text(encoding="utf-8"))
    assert rm["schema"] == "rea-video.remotion_blueprint.v1"
    assert len(rm["shots"]) == 4 and len(rm["overlays"]) == 3

    ps1 = Path(written["ffmpeg_ps1"]).read_text(encoding="utf-8")
    sh = Path(written["ffmpeg_sh"]).read_text(encoding="utf-8")
    assert "shot_001_ai_video.mp4" in ps1 and "shot_001_ai_video.mp4" in sh


def test_cli_viral_audit_and_export_edit(tmp_path: Path, capsys):
    b = _sample_breakdown()
    (tmp_path / "breakdown.json").write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    rc1 = main(["viral-audit", str(tmp_path), "--lang", "vi", "--platform", "all", "--topic", "Test CLI"])
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["hook_score"] >= 80 and out1["dropoff_risks"] >= 1

    rc2 = main(["export-edit", str(tmp_path), "--format", "all"])
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert Path(out2["exported"]["edl"]).is_file()
    assert Path(out2["exported"]["srt"]).is_file()
