"""Báo cáo HTML kho phân tích ghi âm trên PC."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any


def write_html_report(output_dir: Path, summary: dict[str, Any], reports: list[dict[str, Any]]) -> Path:
    rows = []
    for report in reports:
        intel = report.get("intel") or {}
        file_info = report.get("file") or {}
        voice = report.get("voiceProfile") or {}
        rows.append(
            "<tr>"
            f"<td>{html.escape(str(file_info.get('originalName') or report.get('recordingId') or ''))}</td>"
            f"<td>{html.escape(str(report.get('outcome') or ''))}</td>"
            f"<td>{int((report.get('quality') or {}).get('score') or 0)}</td>"
            f"<td>{int(intel.get('score') or 0)}</td>"
            f"<td>{html.escape(str(intel.get('amdLabel') or ''))}</td>"
            f"<td>{html.escape(', '.join(intel.get('objectionTopics') or []))}</td>"
            f"<td>{len(report.get('clips') or [])}</td>"
            f"<td>{voice.get('medianPitchHz') or 0}</td>"
            f"<td>{html.escape(str(report.get('status') or ''))}</td>"
            "</tr>"
        )
    body = f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <title>Báo cáo phân tích ghi âm PC</title>
  <style>
    body {{ font-family: sans-serif; margin: 24px; color: #1b1b1b; }}
    h1 {{ margin-bottom: 8px; }}
    .cards {{ display: flex; gap: 12px; flex-wrap: wrap; margin: 16px 0 24px; }}
    .card {{ border: 1px solid #ddd; border-radius: 8px; padding: 12px 16px; min-width: 140px; }}
    .card b {{ display: block; font-size: 22px; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ border-bottom: 1px solid #eee; text-align: left; padding: 8px; font-size: 14px; }}
    th {{ background: #f6f6f6; }}
  </style>
</head>
<body>
  <h1>Báo cáo phân tích ghi âm trên PC</h1>
  <p>Kho dùng khi gọi lại: clip giọng nhân viên, bài học chốt đơn, hồ sơ cao độ và tốc độ nói.</p>
  <div class="cards">
    <div class="card"><span>File đã phân tích</span><b>{int(summary.get("recordings") or 0)}</b></div>
    <div class="card"><span>Điểm transcript TB</span><b>{summary.get("avgQuality") or 0}</b></div>
    <div class="card"><span>Điểm cuộc gọi TB</span><b>{summary.get("avgCallScore") or 0}</b></div>
    <div class="card"><span>Clip NV giữ lại</span><b>{int(summary.get("clipsKept") or 0)}</b></div>
    <div class="card"><span>Clip loại</span><b>{int(summary.get("clipsRejected") or 0)}</b></div>
    <div class="card"><span>Cao độ trung vị</span><b>{summary.get("medianPitchHz") or 0} Hz</b></div>
  </div>
  <table>
    <thead>
      <tr>
        <th>File</th><th>Kết quả</th><th>Transcript</th><th>Cuộc gọi</th>
        <th>Đường dây</th><th>Phản đối</th><th>Clip</th><th>Pitch</th><th>Duyệt</th>
      </tr>
    </thead>
    <tbody>
      {''.join(rows) or '<tr><td colspan="9">Chưa có file mới trong lần chạy này.</td></tr>'}
    </tbody>
  </table>
</body>
</html>
"""
    path = output_dir / "bao-cao.html"
    path.write_text(body, encoding="utf-8")
    return path
