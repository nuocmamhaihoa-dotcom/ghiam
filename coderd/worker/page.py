from __future__ import annotations

import hashlib
import re
from pathlib import Path

_DEMO = re.compile(
    r"(giao\s*diện|giao\s*dien|trang\s+demo|tạo\s+trang|làm\s+trang|làm\s+web|tạo\s+web|/trang\b)",
    re.I,
)


def wants_demo(text: str) -> bool:
    return bool(_DEMO.search(text or ""))


def _name(prompt: str) -> str:
    digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8]
    return f"demo-{digest}.html"


def _escape(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _variant(prompt: str) -> tuple[str, str]:
    low = (prompt or "").lower()
    if "cửa hàng" in low or "cua hang" in low:
        return "Cửa hàng", "Danh sách sản phẩm mẫu trên máy này."
    if "liên hệ" in low or "lien he" in low:
        return "Liên hệ", "Để lại lời nhắn. Trang này nằm trên máy."
    return "Giao diện demo", "Trang này là file HTML trên máy, không phải khung XML."


def _html(prompt: str) -> str:
    heading, blurb = _variant(prompt)
    safe = _escape(re.sub(r"\s+", " ", (prompt or "").strip())[:80] or "Demo")
    return f"""<!doctype html>
<html lang="vi">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_escape(heading)}</title>
<style>
  body {{ margin: 0; font-family: system-ui, sans-serif; background: #f6f1ea; color: #1c140c; }}
  main {{ max-width: 440px; margin: 0 auto; padding: 32px 18px 64px; }}
  h1 {{ font-size: 32px; line-height: 1.15; margin: 0 0 12px; }}
  p {{ font-size: 17px; line-height: 1.5; }}
  button {{
    border: 0; border-radius: 999px; padding: 12px 18px;
    background: #9a3412; color: white; font-size: 16px;
  }}
  .card {{ background: white; border-radius: 18px; padding: 16px; margin-top: 18px; }}
</style>
<main>
  <p>Coderd</p>
  <h1 id="tieu-de">{_escape(heading)}</h1>
  <p>{_escape(blurb)}</p>
  <div class="card">
    <p>{safe}</p>
    <button type="button" onclick="this.textContent='Đã bấm'">Bấm thử</button>
  </div>
</main>
</html>
"""


def make_demo(root: Path, prompt: str) -> tuple[str, str]:
    folder = root / "pages"
    folder.mkdir(parents=True, exist_ok=True)
    name = _name(prompt or "demo")
    (folder / name).write_text(_html(prompt), encoding="utf-8")
    heading, _blurb = _variant(prompt)
    return name, f"Đã ghi trang «{heading}». Mở trên điện thoại bằng nút bên dưới."


_EDIT = re.compile(r"(đổi màu|doi mau|đổi nút|doi nut|thêm tiêu đề|them tieu de|sửa trang|sua trang)", re.I)


def wants_edit(text: str) -> bool:
    return bool(_EDIT.search(text or ""))


def edit_last_page(root: Path, prompt: str) -> tuple[str, str] | None:
    folder = root / "pages"
    if not folder.is_dir():
        return None
    files = [path for path in folder.glob("*.html") if path.is_file()]
    if not files:
        return None
    path = max(files, key=lambda item: item.stat().st_mtime)
    text = path.read_text(encoding="utf-8")
    low = prompt.lower()
    if "xanh" in low:
        text = text.replace("#9a3412", "#1d4ed8")
    elif "đỏ" in low or re.search(r"\bdo\b", low):
        text = text.replace("#9a3412", "#b91c1c")
    if "tiêu đề" in low or "tieu de" in low:
        text = text.replace("<h1 id=\"tieu-de\">", "<h1 id=\"tieu-de\">Mới · ", 1)
    path.write_text(text, encoding="utf-8")
    return path.name, "Đã sửa trang vừa tạo."
