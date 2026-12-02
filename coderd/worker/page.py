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


def _html(prompt: str) -> str:
    title = re.sub(r"\s+", " ", (prompt or "").strip())[:80] or "Demo"
    safe = (
        title.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f"""<!doctype html>
<html lang="vi">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Demo Coderd</title>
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
  <h1>Giao diện demo</h1>
  <p>Trang này là file HTML trên máy, không phải khung XML.</p>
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
    return name, "Đã ghi trang demo. Mở trên điện thoại bằng nút bên dưới."
