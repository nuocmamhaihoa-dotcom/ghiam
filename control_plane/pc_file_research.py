"""Nghiên cứu từng file ghi âm và tái tạo câu bằng giọng nhân viên đã cắt."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from control_plane.call_close import redact_phones
from control_plane.call_learn import cut_clip, new_clip_name
from control_plane.voice_match import semantic_score
from control_plane.call_store import list_voice_clips
from control_plane.customers import collapse
from control_plane.pc_voice_clone import clone_profile
from control_plane.pc_voice_lab import analyze_one, load_saved_reports
from control_plane.voice_recreate import recreate_line
from control_plane.voice_stt import stt_available

MAX_TEXT = 400


def _safe_name(name: str) -> str:
    return Path(str(name or "")).name


def find_report(output_dir: Path, name: str) -> dict[str, Any] | None:
    wanted = _safe_name(name)
    if not wanted:
        return None
    matches: list[dict[str, Any]] = []
    folder = output_dir / "reports"
    if folder.is_dir():
        for path in folder.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            file_info = data.get("file") if isinstance(data.get("file"), dict) else {}
            if collapse(file_info.get("originalName") or "") == wanted:
                data["_mtime"] = path.stat().st_mtime
                matches.append(data)
    if not matches:
        return None
    matches.sort(
        key=lambda item: (
            1 if item.get("hasTranscript") else 0,
            len(item.get("turns") or []),
            len(item.get("clips") or []),
            float(item.get("_mtime") or 0),
        ),
        reverse=True,
    )
    chosen = dict(matches[0])
    chosen.pop("_mtime", None)
    return chosen


def _clip_public(clip: dict[str, Any]) -> dict[str, Any]:
    stored = _safe_name(str(clip.get("storedName") or ""))
    return {
        "text": redact_phones(collapse(clip.get("text") or "")),
        "duration": round(float(clip.get("duration") or 0), 2),
        "quality": int(clip.get("quality") or 0),
        "snrDb": clip.get("snrDb") or 0,
        "pitchHz": clip.get("pitchHz") or 0,
        "storedName": stored,
        "audioUrl": f"/v1/pc/voice/clips/{stored}" if stored else "",
    }


def research_payload(output_dir: Path, name: str) -> dict[str, Any]:
    report = find_report(output_dir, name)
    if report is None:
        return {"ok": False, "reason": "chua_phan_tich", "name": _safe_name(name)}
    file_info = report.get("file") if isinstance(report.get("file"), dict) else {}
    audio = report.get("audio") if isinstance(report.get("audio"), dict) else {}
    silence = report.get("silence") if isinstance(report.get("silence"), dict) else {}
    convo = report.get("conversation") if isinstance(report.get("conversation"), dict) else {}
    intel = report.get("intel") if isinstance(report.get("intel"), dict) else {}
    quality = report.get("quality") if isinstance(report.get("quality"), dict) else {}
    profile = report.get("voiceProfile") if isinstance(report.get("voiceProfile"), dict) else {}
    clone = report.get("voiceClone") if isinstance(report.get("voiceClone"), dict) else clone_profile(report)
    turns = []
    for turn in list(report.get("turns") or [])[:40]:
        if not isinstance(turn, dict):
            continue
        turns.append(
            {
                "role": turn.get("role") or "",
                "text": redact_phones(collapse(turn.get("text") or ""))[:MAX_TEXT],
                "start": turn.get("start"),
                "end": turn.get("end"),
            }
        )
    lessons = []
    for lesson in list(report.get("lessons") or [])[:20]:
        if not isinstance(lesson, dict):
            continue
        lessons.append(
            {
                "kind": lesson.get("kind") or "",
                "agentText": redact_phones(collapse(lesson.get("agentText") or ""))[:MAX_TEXT],
                "customerText": redact_phones(collapse(lesson.get("customerText") or ""))[:MAX_TEXT],
                "intent": lesson.get("intent") or "",
            }
        )
    clips = [_clip_public(clip) for clip in list(report.get("clips") or [])[:30] if isinstance(clip, dict)]
    return {
        "ok": True,
        "name": _safe_name(name),
        "status": report.get("status") or "",
        "outcome": report.get("outcome") or "",
        "aligned": bool(report.get("aligned")),
        "hasTranscript": bool(report.get("hasTranscript")),
        "discountLeak": bool(report.get("discountLeak")),
        "file": {
            "durationSec": file_info.get("durationSec") or 0,
            "sampleRate": file_info.get("sampleRate") or 0,
            "channels": file_info.get("channels") or 0,
            "codec": file_info.get("codec") or "",
            "byteSize": file_info.get("byteSize") or 0,
        },
        "audio": {
            "snrDb": audio.get("snrDb") or 0,
            "meanVolumeDb": audio.get("meanVolumeDb") or 0,
            "clippingRatio": audio.get("clippingRatio") or 0,
            "pitchHz": audio.get("pitchHz") or 0,
            "jitter": audio.get("jitter") or 0,
            "shimmer": audio.get("shimmer") or 0,
            "spectralCentroidHz": audio.get("spectralCentroidHz") or 0,
        },
        "silence": {
            "speechRatio": silence.get("speechRatio") or 0,
            "silenceRatio": silence.get("silenceRatio") or 0,
            "longestSilenceSec": silence.get("longestSilenceSec") or 0,
        },
        "conversation": {
            "agentTurns": convo.get("agentTurns") or 0,
            "customerTurns": convo.get("customerTurns") or 0,
            "talkRatioAgent": convo.get("talkRatioAgent") or 0,
            "talkRatioCustomer": convo.get("talkRatioCustomer") or 0,
        },
        "quality": {"score": quality.get("score") or 0, "notes": list(quality.get("notes") or [])[:6]},
        "intel": {
            "score": intel.get("score") or 0,
            "sentiment": intel.get("sentiment") or "",
            "amdLabel": intel.get("amdLabel") or "",
            "objectionTopics": list(intel.get("objectionTopics") or []),
            "buyingSignals": list(intel.get("buyingSignals") or [])[:8],
            "unansweredQuestions": intel.get("unansweredQuestions") or 0,
        },
        "voiceProfile": {
            "clipCount": profile.get("clipCount") or len(clips),
            "rejectedClips": profile.get("rejectedClips") or 0,
            "medianPitchHz": profile.get("medianPitchHz") or 0,
            "speakingRateCharsPerSec": profile.get("speakingRateCharsPerSec") or 0,
        },
        "voiceClone": clone,
        "transcript": redact_phones(str(report.get("transcript") or ""))[:4000],
        "turns": turns,
        "lessons": lessons,
        "clips": clips,
        "diarization": {
            "engine": (report.get("diarization") or {}).get("engine") or "",
            "overlapSec": (report.get("diarization") or {}).get("overlapSec") or 0,
            "bargeInCount": (report.get("diarization") or {}).get("bargeInCount") or 0,
        },
    }


def collect_agent_clips(output_dir: Path, *, file_name: str = "") -> list[dict[str, Any]]:
    clips: list[dict[str, Any]] = []
    wanted = _safe_name(file_name)
    db_path = output_dir / "calls.db"
    if db_path.is_file() and not wanted:
        clips.extend(item for item in list_voice_clips(db_path, limit=5000) if item.get("role") == "agent")
    seen = {str(item.get("storedName") or "") for item in clips}
    for report in load_saved_reports(output_dir):
        file_info = report.get("file") if isinstance(report.get("file"), dict) else {}
        if wanted and collapse(file_info.get("originalName") or "") != wanted:
            continue
        for clip in report.get("clips") or []:
            if not isinstance(clip, dict) or str(clip.get("role") or "agent") != "agent":
                continue
            stored = str(clip.get("storedName") or "")
            if stored and stored in seen:
                continue
            clips.append(clip)
            if stored:
                seen.add(stored)
    return clips


def _clip_ready(voice_dir: Path, clip: dict[str, Any]) -> bool:
    name = Path(str(clip.get("storedName") or "")).name
    return bool(name) and (voice_dir / name).is_file()


def ensure_agent_clips(
    recordings_dir: Path,
    output_dir: Path,
    *,
    file_name: str = "",
    cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Lấy clip nhân viên đã cắt. Nếu file chưa có clip thì phân tích lại file đó."""
    voice_dir = output_dir / "call-audio" / "voice"
    voice_dir.mkdir(parents=True, exist_ok=True)
    clips = [clip for clip in collect_agent_clips(output_dir, file_name=file_name) if _clip_ready(voice_dir, clip)]
    if clips:
        return clips
    wanted = _safe_name(file_name)
    sources: list[Path] = []
    if wanted:
        candidate = recordings_dir / wanted
        if candidate.is_file():
            sources.append(candidate)
    else:
        for report in reversed(load_saved_reports(output_dir)):
            name = _safe_name(str((report.get("file") or {}).get("originalName") or ""))
            path = recordings_dir / name
            if name and path.is_file():
                sources.append(path)
            if len(sources) >= 3:
                break
    settings = dict(cfg or {})
    settings.setdefault("stt", "auto")
    settings.setdefault("sttModel", "small")
    settings.setdefault("minClipSnrDb", 0)
    settings.setdefault("minClipSec", 0.35)
    settings.setdefault("maxClipSec", 12)
    settings.setdefault("cleanAudio", True)
    for source in sources:
        if source.stat().st_size < 1000:
            continue
        try:
            report = analyze_one(
                source,
                recording_id=source.stem,
                transcript="",
                outcome="",
                voice_dir=voice_dir,
                cfg=settings,
            )
        except Exception:
            continue
        report_path = output_dir / "reports" / f"{source.stem}.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        clips = [clip for clip in collect_agent_clips(output_dir, file_name=source.name) if _clip_ready(voice_dir, clip)]
        if not clips:
            clips = _harvest_agent_turns(source, report, voice_dir)
            if clips:
                report["clips"] = clips
                report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if clips:
            return clips
    return []


def _harvest_agent_turns(source: Path, report: dict[str, Any], voice_dir: Path) -> list[dict[str, Any]]:
    """Cắt lượt nhân viên để tái tạo, kể cả câu dài hơn ngưỡng kho clip."""
    harvested: list[dict[str, Any]] = []
    for turn in report.get("turns") or []:
        if not isinstance(turn, dict) or turn.get("role") != "agent":
            continue
        if turn.get("start") is None or turn.get("end") is None:
            continue
        start = float(turn["start"])
        end = float(turn["end"])
        if end - start < 0.6:
            continue
        if end - start > 20:
            end = start + 20
        stored = new_clip_name()
        dest = voice_dir / stored
        if not cut_clip(source, dest, start, end):
            continue
        harvested.append(
            {
                "role": "agent",
                "text": redact_phones(collapse(turn.get("text") or "")),
                "storedName": stored,
                "start": start,
                "end": end,
                "duration": round(end - start, 2),
                "quality": 60,
                "agentId": report.get("agentId") or "nv-chung",
            }
        )
    return harvested


def recreate_from_recordings(
    output_dir: Path,
    text: str,
    *,
    file_name: str = "",
    recordings_dir: Path | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spoken = collapse(text)
    if not spoken:
        return {"ok": False, "reason": "Nhập câu cần tái tạo."}
    if len(spoken) > 280:
        return {"ok": False, "reason": "Câu quá dài, tối đa 280 ký tự."}
    source_dir = recordings_dir or output_dir
    clips = ensure_agent_clips(source_dir, output_dir, file_name=file_name, cfg=cfg)
    if not clips and file_name:
        clips = ensure_agent_clips(source_dir, output_dir, cfg=cfg)
    if not clips:
        stt = stt_available()
        reason = "Chưa cắt được giọng nhân viên từ file ghi âm."
        if not stt.get("available"):
            reason += " Cần cài faster-whisper hoặc đặt file lời thoại cạnh ghi âm."
        return {"ok": False, "reason": reason, "text": spoken, "fileName": _safe_name(file_name), "clipCount": 0}
    voice_dir = output_dir / "call-audio" / "voice"
    render_dir = output_dir / "renders"
    render_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(f"{spoken}|{file_name}".encode("utf-8")).hexdigest()[:16]
    dest = render_dir / f"render-{digest}.wav"
    result = recreate_line(spoken, clips, voice_dir, dest, allow_clone=False)
    ok = bool(result.get("ok")) and dest.is_file() and dest.stat().st_size > 80
    engine = str(result.get("engine") or "")
    coverage = float(result.get("coverage") or 0)
    note = ""
    if not ok and clips:
        ranked = sorted(clips, key=lambda clip: semantic_score(spoken, str(clip.get("text") or "")), reverse=True)
        best = ranked[0]
        src = voice_dir / Path(str(best.get("storedName") or "")).name
        if src.is_file():
            dest.write_bytes(src.read_bytes())
            ok = dest.stat().st_size > 80
            engine = "clip-ghi-am"
            coverage = round(semantic_score(spoken, str(best.get("text") or "")), 3)
            note = "Câu này chưa có sẵn trong ghi âm. Đang phát câu nhân viên gần nhất đã cắt từ file."
    return {
        "ok": ok,
        "reason": "" if ok else "Chưa tái tạo được. Cần clip giọng nhân viên từ file đã phân tích, hoặc bộ đọc local.",
        "note": note,
        "text": spoken,
        "fileName": _safe_name(file_name),
        "engine": engine,
        "coverage": coverage,
        "clipCount": len(clips),
        "renderName": dest.name if ok else "",
        "audioUrl": f"/v1/pc/voice/renders/{dest.name}" if ok else "",
    }
