"""
Mẫu chạy TRONG Meta Secure Research Environment (SRE) — Hướng 3.

Sinh notebook đầy đủ bằng: fb-poller meta cl-notebook --q "..."
Không tải raw Facebook data ra khỏi cleanroom.
"""

from meta_public.content_library.notebook import render_notebook
from meta_public.content_library.query_builder import FacebookPostSearch

__all__ = ["render_notebook", "FacebookPostSearch"]
