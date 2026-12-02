from __future__ import annotations

import hashlib
import html
import math
import re
from pathlib import Path

_IMAGE = re.compile(
    r"("
    r"bức\s+ảnh|tạo\s+ảnh|tao\s+ảnh|sinh\s+ảnh|vẽ\b|ve\b|"
    r"hình\s+ảnh|tấm\s+hình|tấm\s+ảnh|bức\s+tranh|bức\s+hình|"
    r"làm\s+ảnh|làm\s+hình|làm\s+tranh|chỉnh\s+ảnh|sửa\s+ảnh|"
    r"\bảnh\b|tam\s*dương|tam\s*duong|/anh\b"
    r")",
    re.I,
)
_DODGE = re.compile(
    r"vui\s+lòng\s+cung\s+cấp|không\s+thể\s+tạo\s+ảnh|không\s+thể\s+cung\s+cấp|"
    r"quyền\s+sở\s+hữu|quyền\s+sử\s+dụng|chỉnh\s+sửa\s+hình\s+ảnh|"
    r"hãy\s+cung\s+cấp\s+một\s+ảnh|xin\s+lỗi",
    re.I,
)
_NUI = re.compile(r"\bnúi\b|\bnui\b", re.I)
_BIEN = re.compile(r"\bbiển\b|\bbien\b", re.I)
_NHA = re.compile(r"\bnhà\b|\bnha\b", re.I)
_HOA = re.compile(r"\bhoa\b", re.I)
_TAM = re.compile(r"tam\s*dương|tam\s*duong|khai\s*thái|khai\s*thai", re.I)


_GALLERY = re.compile(r"thư viện ảnh|thu vien anh|/anh-da-ve", re.I)


def wants_gallery(text: str) -> bool:
    return bool(_GALLERY.search(text or ""))


def wants_picture(text: str) -> bool:
    if wants_gallery(text):
        return False
    return bool(_IMAGE.search(text or ""))


def dodges_picture(text: str) -> bool:
    return bool(_DODGE.search(text or ""))


def _slug(prompt: str) -> str:
    if _TAM.search(prompt):
        base = "tam-duong-khai-thai"
    else:
        base = re.sub(r"[^a-z0-9]+", "-", prompt.lower())[:36].strip("-") or "anh"
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8]
    return f"{base}-{digest}.svg"


def _goat(x: int, y: int, scale: float, fill: str) -> str:
    return (
        f'<g transform="translate({x} {y}) scale({scale})" fill="{fill}">'
        '<ellipse cx="0" cy="18" rx="34" ry="16"/>'
        '<circle cx="28" cy="2" r="14"/>'
        '<path d="M18 -8 C22 -24 30 -22 28 -8" fill="none" stroke="#3a2a12" stroke-width="3"/>'
        '<path d="M34 -8 C40 -24 48 -20 40 -6" fill="none" stroke="#3a2a12" stroke-width="3"/>'
        '<rect x="-18" y="28" width="5" height="16" rx="2"/>'
        '<rect x="-4" y="28" width="5" height="16" rx="2"/>'
        '<rect x="8" y="28" width="5" height="16" rx="2"/>'
        '<rect x="18" y="28" width="5" height="16" rx="2"/>'
        "</g>"
    )


def _poster(title: str, subtitle: str) -> str:
    safe_title = html.escape(title[:48])
    safe_sub = html.escape(subtitle[:80])
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="960" height="640" viewBox="0 0 960 640">
  <defs>
    <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#7a1d34"/>
      <stop offset="1" stop-color="#e7b15a"/>
    </linearGradient>
  </defs>
  <rect width="960" height="640" fill="url(#sky)"/>
  <circle cx="760" cy="120" r="68" fill="#ffe08a"/>
  <text x="480" y="520" text-anchor="middle" font-family="Georgia, serif" font-size="42" fill="#fff8e8">{safe_title}</text>
  <text x="480" y="570" text-anchor="middle" font-family="Georgia, serif" font-size="22" fill="#fff8e8">{safe_sub}</text>
</svg>
"""


def _scene(sky_top: str, sky_bottom: str, ground: str, shapes: str, label: str) -> str:
    safe = html.escape(label[:40])
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="960" height="640" viewBox="0 0 960 640">
  <defs>
    <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="{sky_top}"/>
      <stop offset="1" stop-color="{sky_bottom}"/>
    </linearGradient>
  </defs>
  <rect width="960" height="640" fill="url(#sky)"/>
  {shapes}
  <text x="480" y="600" text-anchor="middle" font-family="Georgia, serif" font-size="36" fill="#143024">{safe}</text>
</svg>
"""


def _sea() -> str:
    return _scene(
        "#7ec8e3",
        "#e8f4f8",
        "",
        '<circle cx="760" cy="110" r="48" fill="#ffe08a"/>'
        '<path d="M0 360 Q120 320 240 360 T480 360 T720 360 T960 360 V640 H0 Z" fill="#1d4e89"/>'
        '<path d="M0 420 Q140 390 280 420 T560 420 T960 420 V640 H0 Z" fill="#163a66"/>',
        "Biển",
    )


def _house() -> str:
    return _scene(
        "#f6d7a7",
        "#fff6e8",
        "",
        '<rect x="0" y="470" width="960" height="170" fill="#7d9a6a"/>'
        '<rect x="360" y="280" width="240" height="190" fill="#f4e1c1"/>'
        '<path d="M330 280 L480 160 L630 280 Z" fill="#9a3412"/>'
        '<rect x="450" y="360" width="60" height="110" fill="#6b3f2a"/>',
        "Nhà",
    )


def _flower() -> str:
    petals = "".join(
        f'<circle cx="{480 + int(70 * math.cos(i))}" cy="{300 + int(70 * math.sin(i))}" r="48" fill="#e11d48"/>'
        for i in (0, 1.05, 2.1, 3.15, 4.2, 5.25)
    )
    return _scene(
        "#d9f2d9",
        "#fff",
        "",
        f'<rect x="470" y="330" width="20" height="220" fill="#15803d"/>{petals}<circle cx="480" cy="300" r="36" fill="#facc15"/>',
        "Hoa",
    )


def _mountain(title: str) -> str:
    safe = html.escape(title[:40] or "Núi")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="960" height="640" viewBox="0 0 960 640">
  <defs>
    <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#7eb6e6"/>
      <stop offset="1" stop-color="#f3e2c2"/>
    </linearGradient>
  </defs>
  <rect width="960" height="640" fill="url(#sky)"/>
  <circle cx="760" cy="120" r="54" fill="#ffe08a"/>
  <path d="M0 520 L180 280 L340 520 Z" fill="#3d6b4f"/>
  <path d="M220 540 L480 160 L760 540 Z" fill="#2f5d4a"/>
  <path d="M480 160 L560 250 L430 250 Z" fill="#f7f7f7"/>
  <path d="M560 540 L820 240 L960 540 Z" fill="#4d7c5d"/>
  <rect x="0" y="520" width="960" height="120" fill="#6b8f71"/>
  <text x="480" y="590" text-anchor="middle" font-family="Georgia, serif" font-size="36" fill="#143024">{safe}</text>
</svg>
"""


def _tam_duong() -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="960" height="640" viewBox="0 0 960 640">
  <defs>
    <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#6e1730"/>
      <stop offset="0.55" stop-color="#c4552a"/>
      <stop offset="1" stop-color="#f0c36a"/>
    </linearGradient>
  </defs>
  <rect width="960" height="640" fill="url(#sky)"/>
  <circle cx="780" cy="110" r="70" fill="#ffe7a3"/>
  <path d="M40 470 L160 300 L280 470 Z" fill="#1f6b45"/>
  <path d="M180 490 L320 250 L470 490 Z" fill="#174f34"/>
  <path d="M620 500 L760 280 L900 500 Z" fill="#1b5c3c"/>
  <rect x="0" y="500" width="960" height="140" fill="#c9843a"/>
  {_goat(250, 430, 1.7, "#f4e2b0")}
  {_goat(470, 400, 2.05, "#fff6df")}
  {_goat(690, 440, 1.55, "#e7c98a")}
  <text x="480" y="80" text-anchor="middle" font-family="Georgia, serif" font-size="48" fill="#fff8e8">Tam Dương Khai Thái</text>
  <text x="480" y="610" text-anchor="middle" font-family="Georgia, serif" font-size="22" fill="#3a2412">Ba dê · nắng · năm mới</text>
</svg>
"""


def make_picture(root: Path, prompt: str) -> tuple[str, str]:
    text = (prompt or "").strip()
    folder = root / "images"
    folder.mkdir(parents=True, exist_ok=True)
    name = _slug(text)
    if _TAM.search(text):
        body = _tam_duong()
        caption = "Đã vẽ Tam Dương Khai Thái (ba dê, nắng, chữ vàng) bằng hình vector trên máy này."
    elif _NUI.search(text):
        body = _mountain("Núi")
        caption = "Đã vẽ núi trên máy này."
    elif _BIEN.search(text):
        body = _sea()
        caption = "Đã vẽ biển trên máy này."
    elif _NHA.search(text):
        body = _house()
        caption = "Đã vẽ nhà trên máy này."
    elif _HOA.search(text):
        body = _flower()
        caption = "Đã vẽ hoa trên máy này."
    else:
        title = re.sub(r"\s+", " ", text)[:48] or "Coderd"
        body = _poster(title, "Hình vector do coderd vẽ trên máy")
        caption = "Đã vẽ một hình vector theo câu bạn gửi."
    (folder / name).write_text(body, encoding="utf-8")
    return name, caption


def list_pictures(root: Path, limit: int = 8) -> list[str]:
    folder = root / "images"
    if not folder.is_dir():
        return []
    files = sorted(folder.glob("*.svg"), key=lambda path: path.stat().st_mtime, reverse=True)
    return [path.name for path in files[:limit]]
