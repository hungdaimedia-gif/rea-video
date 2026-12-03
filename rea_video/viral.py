"""Viral short-form retention audit & shot-by-shot remake blueprint.

Combines rea-video's deterministic shot/audio/packaging forensics with structured
short-form retention mechanics (TikTok, Instagram Reels, YouTube Shorts):
  - 0-3s Hook strength score (visual cuts, motion energy, opening text hook, audio punch)
  - Pacing & drop-off risk detection (long low-motion / no-overlay stretches)
  - Beat-sync ratio against detected BGM beats (when available)
  - Actionable shot-by-shot remake blueprint (Hook -> Escalation -> Payoff -> CTA)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .classify import LABEL_ZH
from .i18n import T, set_lang
from .util import fmt_time, read_json, write_json

PLATFORMS = ("tiktok", "reels", "shorts", "all")

_PLATFORM_TIPS = {
    "tiktok": {
        "vi": [
            "Giữ Hook 0–2.5s có chuyển cảnh hoặc chữ to rõ ngay khung hình đầu để chặn tay lướt FYP.",
            "Nhịp cắt tối ưu 1.5–3.0s/cảnh; chèn câu hỏi mở hoặc chi tiết gây tranh luận nhẹ ở 20% cuối để kéo comment.",
            "Tận dụng câu chốt vòng lặp (loop) nối câu cuối về lại câu đầu để đẩy tỷ lệ xem lại >100%.",
        ],
        "en": [
            "Land a visual cut or bold on-screen hook within 0-2.5s to stop the FYP scroll.",
            "Aim for 1.5-3.0s average cut pacing; add a mild curiosity or debate cue in the final 20% to drive comments.",
            "Bridge the closing line back into the opening line for a seamless watch-loop (>100% completion).",
        ],
        "zh": [
            "前 0–2.5 秒给出画面切镜或大字钩子，先停住信息流划走的手。",
            "平均切镜控制在 1.5–3.0 秒；结尾 20% 留一个轻量讨论点拉动评论。",
            "把结尾句和开头句做成无缝循环，拉高完播率。",
        ],
    },
    "reels": {
        "vi": [
            "Tối ưu khung chữ trong vùng an toàn (tránh 25% dưới cùng bị che bởi caption và nút tương tác).",
            "Ưu tiên giá trị dễ Lưu (Save) và Gửi cho bạn bè (Send/Share): checklist ngắn, trước-sau, hoặc bước làm cụ thể.",
            "Caption 2–3 dòng đầu nên mở rộng góc nhìn thay vì lặp lại y nguyên lời thoại.",
        ],
        "en": [
            "Keep text overlays inside the safe zone (avoid the bottom 25% covered by captions and buttons).",
            "Optimize for Saves and Sends (DM shares): concise checklists, before/after proofs, or repeatable frameworks.",
            "Use the first 2-3 caption lines to add context rather than repeating the spoken script verbatim.",
        ],
        "zh": [
            "字幕与花字避开底部 25% 交互遮挡区。",
            "重点做高收藏 / 高转发内容（清单、前后对比、可复用步骤）。",
            "文案前 2–3 行补充增量信息，不要照抄口播。",
        ],
    },
    "shorts": {
        "vi": [
            "Xóa sạch 1–2 giây thừa/hít thở đầu video; vào thẳng kết quả hoặc câu hỏi trung tâm.",
            "Dùng chữ nổi đồng bộ từng cụm 2–4 từ để người xem không bật tiếng vẫn hiểu trọn ý.",
            "Chốt video gọn gàng không kéo dài câu 'nhớ like và subscribe' (tránh tụt retention đột ngột ở 3s cuối).",
        ],
        "en": [
            "Trim all dead air in the first 1-2s; open directly on the payoff or core question.",
            "Sync 2-4 word punch captions so silent viewers still follow the entire arc.",
            "Avoid long 'like & subscribe' outros that cause a sharp drop-off in the final 3 seconds.",
        ],
        "zh": [
            "剪掉开头 1–2 秒空白气口，直接抛出结果或核心问题。",
            "每 2–4 个词做一组高亮字幕，静音也能看懂。",
            "不要拉长求赞求关注尾声，避免最后 3 秒完播断崖。",
        ],
    },
}


def _shot_motion_score(sh: dict[str, Any]) -> float:
    f = sh.get("features") or {}
    for k in ("motion_mean", "flow_mean", "diff_mean", "motion"):
        val = f.get(k)
        if isinstance(val, (int, float)):
            return float(val)
    return 0.0


def _collect_text_cues(b: dict[str, Any]) -> list[dict[str, Any]]:
    pack = b.get("packaging") or {}
    cues = list(pack.get("text_cues") or [])
    out = []
    for c in cues:
        if c.get("kind") == "scene" or c.get("part_of_picture"):
            continue
        txt = (c.get("text") or "").strip()
        if not txt:
            continue
        t0 = float(c.get("t0", c.get("start", 0.0)) or 0.0)
        t1 = float(c.get("t1", c.get("end", t0)) or t0)
        out.append({"t0": t0, "t1": t1, "text": txt, "kind": c.get("kind", "subtitle")})
    out.sort(key=lambda x: (x["t0"], x["t1"]))
    return out


def _assign_narrative_role(start: float, end: float, duration: float, idx: int, total: int) -> str:
    if start < 3.0 or idx == 1:
        return "hook"
    if duration <= 0:
        return "body"
    ratio = start / duration
    if idx == total or ratio >= 0.85:
        return "cta"
    if ratio >= 0.62:
        return "payoff"
    if ratio >= 0.25:
        return "escalation"
    return "setup"


_ROLE_LABELS = {
    "hook": ("钩子 (0–3s 抓注意)", "Hook (0-3s Attention)", "Hook (0–3s Giữ chân)"),
    "setup": ("铺垫背景", "Setup / Context", "Mở bối cảnh"),
    "escalation": ("推进 / 证据", "Escalation / Proof", "Đẩy cao trào / Dẫn chứng"),
    "payoff": ("核心结果 / 反转", "Payoff / Reveal", "Kết quả / Điểm bùng nổ"),
    "cta": ("收尾 / 引导行动", "Close / CTA", "Chốt & Kêu gọi hành động (CTA)"),
    "body": ("主体内容", "Body", "Nội dung chính"),
}


def _role_text(role: str) -> str:
    zh, en, vi = _ROLE_LABELS.get(role, _ROLE_LABELS["body"])
    return T(zh, en, vi)


def audit_breakdown(
    b: dict[str, Any],
    *,
    platform: str = "all",
    topic: str = "",
    lang_code: str | None = None,
) -> dict[str, Any]:
    """Compute deterministic viral retention audit & remake blueprint from breakdown dict."""
    if platform not in PLATFORMS:
        raise ValueError(f"unsupported platform {platform!r} (choose from {', '.join(PLATFORMS)})")
    use_lang = set_lang(lang_code or b.get("lang") or "en")

    src = b.get("source") or {}
    duration = float(src.get("duration") or 0.0)
    shots = list(b.get("shots") or [])
    if duration <= 0 and shots:
        duration = max(float(sh.get("end", 0.0) or 0.0) for sh in shots)

    cues = _collect_text_cues(b)
    audio = b.get("audio") or {}
    music = audio.get("music") or {}
    beats = list(music.get("beats") or audio.get("beats") or [])
    bpm = music.get("bpm") or audio.get("bpm")
    raw_sfx = audio.get("sfx") or audio.get("events") or []
    if isinstance(raw_sfx, dict):
        sfx = list(raw_sfx.get("events") or raw_sfx.get("candidates") or raw_sfx.get("items") or [])
    elif isinstance(raw_sfx, list):
        sfx = raw_sfx
    else:
        sfx = []

    # 1. Hook audit (0 - 3.0s)
    hook_shots = [sh for sh in shots if float(sh.get("start", 0.0)) < 3.0]
    hook_cuts = max(0, len(hook_shots) - 1)
    hook_has_text = any(c["t0"] <= 1.8 for c in cues)
    hook_has_sfx = any(
        isinstance(e, dict) and float(e.get("t", e.get("start", e.get("time", 99.0))) or 99.0) <= 3.0
        for e in sfx
    )
    hook_motion = max((_shot_motion_score(sh) for sh in hook_shots), default=0.0)
    hook_first_dur = float(hook_shots[0].get("duration", duration)) if hook_shots else duration

    hook_score = 45
    hook_reasons: list[str] = []
    if hook_cuts >= 1:
        hook_score += 20
        hook_reasons.append(T(
            f"前 3 秒有 {hook_cuts} 次切镜，节奏紧凑",
            f"{hook_cuts} cut(s) inside the first 3s keep visual momentum",
            f"Có {hook_cuts} lần chuyển cảnh trong 3 giây đầu, giữ nhịp thị giác tốt",
        ))
    elif hook_first_dur <= 3.2:
        hook_score += 12
        hook_reasons.append(T(
            f"首镜时长 {hook_first_dur:.1f}s，切入较利落",
            f"Opening shot is {hook_first_dur:.1f}s (tight entry)",
            f"Cảnh mở đầu dài {hook_first_dur:.1f}s, vào đề khá gọn",
        ))
    else:
        hook_score -= 10
        hook_reasons.append(T(
            f"首镜过长（{hook_first_dur:.1f}s），前 3 秒缺少视觉变化",
            f"Opening shot runs {hook_first_dur:.1f}s with no cut in the first 3s",
            f"Cảnh đầu dài {hook_first_dur:.1f}s, thiếu đổi góc/cắt cảnh trong 3s đầu",
        ))

    if hook_has_text:
        hook_score += 15
        hook_reasons.append(T(
            "前 1.8 秒内出现字幕/大字钩子",
            "On-screen text/hook appears within 1.8s",
            "Có chữ nổi/phụ đề xuất hiện ngay trong 1.8 giây đầu",
        ))
    else:
        hook_reasons.append(T(
            "前 1.8 秒未检测到文字钩子，复刻时建议加 3–5 字醒目标题",
            "No text hook detected in first 1.8s; add a 3-5 word visual title on remake",
            "Chưa thấy chữ Hook trong 1.8s đầu; khi remake nên thêm tiêu đề nổi 3–5 từ",
        ))

    if hook_has_sfx:
        hook_score += 10
        hook_reasons.append(T(
            "前 3 秒有音效/节奏重音配合",
            "Audio punch / SFX detected in the first 3s",
            "Có hiệu ứng âm thanh (SFX) nhấn nhịp trong 3 giây đầu",
        ))

    if hook_motion >= 2.0:
        hook_score += 10
    elif hook_shots and (hook_shots[0].get("base") or {}).get("label") in ("static_hold",):
        hook_score -= 10
        hook_reasons.append(T(
            "首镜为静帧，建议复刻时加入推拉动效或动态开场",
            "Opening shot is a static hold; add motion or zoom-in for remake",
            "Cảnh mở đầu là ảnh đứng yên; khi remake nên thêm zoom/chuyển động",
        ))

    hook_score = max(0, min(100, hook_score))

    # 2. Pacing & drop-off risk zones
    durs = [float(sh.get("duration", 0.0) or 0.0) for sh in shots if float(sh.get("duration", 0.0) or 0.0) > 0]
    avg_shot = (sum(durs) / len(durs)) if durs else duration
    cuts_per_min = (len(shots) / (duration / 60.0)) if duration > 0 else 0.0

    dropoff_risks: list[dict[str, Any]] = []
    for sh in shots:
        s0 = float(sh.get("start", 0.0) or 0.0)
        s1 = float(sh.get("end", s0) or s0)
        dur = float(sh.get("duration", s1 - s0) or 0.0)
        lbl = (sh.get("base") or {}).get("label", "unknown")
        has_cue = any(c["t0"] < s1 and c["t1"] > s0 for c in cues)
        mot = _shot_motion_score(sh)
        if dur >= 4.0 and (lbl in ("static_hold", "still_motion") or (not has_cue and mot < 1.5)):
            dropoff_risks.append({
                "shot": int(sh.get("index", 0)),
                "start": round(s0, 2),
                "end": round(s1, 2),
                "duration": round(dur, 2),
                "label": lbl,
                "reason": T(
                    f"持续 {dur:.1f}s 且画面/文字变化弱，易导致划走",
                    f"Runs {dur:.1f}s with low visual/text change (scroll-away risk)",
                    f"Kéo dài {dur:.1f}s nhưng ít đổi hình/chữ, dễ khiến người xem lướt qua",
                ),
            })

    # 3. Beat-sync ratio
    beat_sync_ratio: float | None = None
    if beats and len(shots) > 1:
        cut_times = [float(sh.get("start", 0.0) or 0.0) for sh in shots[1:]]
        synced = sum(1 for ct in cut_times if any(abs(ct - float(bt)) <= 0.15 for bt in beats))
        beat_sync_ratio = round(synced / len(cut_times), 3)

    # 4. Shot-by-shot remake blueprint
    blueprint: list[dict[str, Any]] = []
    total_shots = len(shots)
    for sh in shots:
        idx = int(sh.get("index", len(blueprint) + 1))
        s0 = float(sh.get("start", 0.0) or 0.0)
        s1 = float(sh.get("end", s0) or s0)
        dur = float(sh.get("duration", max(0.0, s1 - s0)) or 0.0)
        lbl = (sh.get("base") or {}).get("label", "unknown")
        role = _assign_narrative_role(s0, s1, duration, idx, total_shots)
        shot_cues = [c["text"] for c in cues if c["t0"] < s1 and c["t1"] > s0]
        vlm_desc = (sh.get("vlm") or {}).get("description") or sh.get("description") or ""
        vlm_prompt = (sh.get("vlm") or {}).get("prompt") or sh.get("prompt") or ""
        blueprint.append({
            "shot": idx,
            "start": round(s0, 2),
            "end": round(s1, 2),
            "duration": round(dur, 2),
            "role": role,
            "role_label": _role_text(role),
            "production_method": lbl,
            "production_label": LABEL_ZH.get(lbl, lbl) if lbl in LABEL_ZH else lbl,
            "original_text": " / ".join(shot_cues[:3]),
            "visual_reference": vlm_desc,
            "remake_prompt": vlm_prompt,
            "new_script_slot": T(
                f"[填入关于「{topic or '你的主题'}」的{_role_text(role)}台词，约 {max(4, int(dur * 3.5))} 字]",
                f"[Write {_role_text(role)} line for '{topic or 'your topic'}', ~{max(4, int(dur * 2.6))} words]",
                f"[Viết lời thoại {_role_text(role)} cho chủ đề '{topic or 'chủ đề của bạn'}', khoảng {max(4, int(dur * 2.8))} từ]",
            ),
        })

    selected_platforms = ["tiktok", "reels", "shorts"] if platform == "all" else [platform]
    platform_checklist = {p: _PLATFORM_TIPS[p][use_lang] for p in selected_platforms}

    return {
        "lang": use_lang,
        "source": src.get("filename") or src.get("path") or "unknown",
        "duration": round(duration, 2),
        "shot_count": total_shots,
        "topic": topic,
        "platform": platform,
        "hook_audit": {
            "score": hook_score,
            "grade": "A" if hook_score >= 80 else ("B" if hook_score >= 65 else ("C" if hook_score >= 50 else "D")),
            "cuts_first_3s": hook_cuts,
            "has_opening_text": hook_has_text,
            "has_opening_sfx": hook_has_sfx,
            "reasons": hook_reasons,
        },
        "pacing": {
            "avg_shot_s": round(avg_shot, 2),
            "min_shot_s": round(min(durs), 2) if durs else 0.0,
            "max_shot_s": round(max(durs), 2) if durs else 0.0,
            "cuts_per_min": round(cuts_per_min, 1),
            "bpm": bpm,
            "beat_sync_ratio": beat_sync_ratio,
            "dropoff_risks": dropoff_risks,
        },
        "platform_checklist": platform_checklist,
        "blueprint": blueprint,
    }


def render_viral_markdown(audit: dict[str, Any]) -> str:
    """Render VIRAL_REMAKE.md from audit_breakdown() output."""
    set_lang(audit.get("lang") or "en")
    hk = audit["hook_audit"]
    pc = audit["pacing"]
    lines = [
        "# " + T(
            "短视频留存诊断与复刻脚本蓝图 (VIRAL_REMAKE)",
            "Short-Form Viral Retention Audit & Remake Blueprint",
            "Phân Tích Giữ Chân & Bản Thiết Kế Remake Video Ngắn (VIRAL_REMAKE)",
        ),
        "",
        f"- **{T('来源视频', 'Source video', 'Video gốc')}:** `{audit['source']}` ({audit['duration']:.1f}s, {audit['shot_count']} shots)",
    ]
    if audit.get("topic"):
        lines.append(f"- **{T('复刻主题', 'Remake topic', 'Chủ đề remake')}:** {audit['topic']}")
    lines += [
        f"- **{T('前 3 秒钩子评分', '0-3s Hook Score', 'Điểm Hook 3 giây đầu')}:** **{hk['score']}/100 ({hk['grade']})**",
        f"- **{T('剪辑节奏', 'Pacing', 'Nhịp cắt cảnh')}:** {pc['cuts_per_min']} cuts/min | "
        f"avg {pc['avg_shot_s']}s (min {pc['min_shot_s']}s / max {pc['max_shot_s']}s)"
        + (f" | BPM: {pc['bpm']}" if pc.get("bpm") else "")
        + (f" | Beat-sync: {int(pc['beat_sync_ratio'] * 100)}%" if pc.get("beat_sync_ratio") is not None else ""),
        "",
        "## 1. " + T("前 3 秒钩子诊断", "0-3s Hook Diagnostics", "Chẩn Đoán Hook 3 Giây Đầu"),
        "",
    ]
    for r in hk["reasons"]:
        lines.append(f"- {r}")

    lines += [
        "",
        "## 2. " + T("留存流失风险点", "Drop-off Risk Zones", "Các Đoạn Nguy Cơ Tụt Người Xem"),
        "",
    ]
    if pc["dropoff_risks"]:
        for risk in pc["dropoff_risks"]:
            lines.append(f"- **Shot #{risk['shot']}** (`{fmt_time(risk['start'])}–{fmt_time(risk['end'])}`, `{risk['label']}`): {risk['reason']}")
    else:
        lines.append("- " + T(
            "未发现明显拖沓镜头，整体视觉节奏保持良好。",
            "No obvious drop-off stretches detected; visual pacing stays active.",
            "Không phát hiện đoạn kéo dài gây nhàm chán; nhịp hình ảnh giữ ổn định.",
        ))

    lines += [
        "",
        "## 3. " + T("逐镜头复刻脚本表", "Shot-by-Shot Remake Blueprint", "Bảng Kịch Bản Remake Từng Cảnh"),
        "",
        "| Shot | " + T("时间段", "Time", "Thời gian") + " | " + T("叙事作用", "Role", "Vai trò") + " | "
        + T("制作方式", "Method", "Cách dựng") + " | " + T("原字幕/文字", "Original Text", "Chữ gốc") + " | "
        + T("复刻台词/画面位", "Remake Slot", "Ô kịch bản mới") + " |",
        "| :---: | :---: | --- | --- | --- | --- |",
    ]
    for row in audit["blueprint"]:
        orig = row["original_text"].replace("|", "\\|") if row["original_text"] else "—"
        slot = row["new_script_slot"].replace("|", "\\|")
        lines.append(
            f"| #{row['shot']} | `{fmt_time(row['start'])}–{fmt_time(row['end'])}` ({row['duration']:.1f}s) "
            f"| {row['role_label']} | {row['production_label']} | {orig} | {slot} |"
        )

    lines += [
        "",
        "## 4. " + T("平台发布优化清单", "Platform Optimization Checklist", "Checklist Tối Ưu Theo Nền Tảng"),
        "",
    ]
    for plat, tips in audit["platform_checklist"].items():
        lines.append(f"### {plat.upper()}")
        for tip in tips:
            lines.append(f"- {tip}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def run_viral_audit(
    out_dir: Path,
    *,
    platform: str = "all",
    topic: str = "",
    lang_code: str | None = None,
) -> tuple[dict[str, Any], Path, Path]:
    out_dir = Path(out_dir)
    b = read_json(out_dir / "breakdown.json")
    audit = audit_breakdown(b, platform=platform, topic=topic, lang_code=lang_code)
    json_path = write_json(out_dir / "viral_audit.json", audit)
    md_path = out_dir / "VIRAL_REMAKE.md"
    md_path.write_text(render_viral_markdown(audit), encoding="utf-8")
    return audit, json_path, md_path

