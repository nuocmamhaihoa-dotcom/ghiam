"""
Mẫu chạy TRONG Meta Secure Research Environment (SRE) — Hướng 3.

Copy nội dung hàm run_searches() vào notebook Python trên SRE sau khi được duyệt
Content Library API. KHÔNG tải/xuất raw Facebook data ra khỏi cleanroom.

Tài liệu: https://developers.facebook.com/docs/content-library-and-api/
"""

from __future__ import annotations

# Trên SRE, `client` do Meta inject — giữ placeholder để linter local không báo lỗi.
client = None  # type: ignore


def run_searches(queries: list[dict]) -> list[dict]:
    """
    queries: [{"q": "keyword", "since": 1704067200, "until": 1735689600}, ...]
    Trả về chỉ thống kê tổng hợp (counts, histogram) — không serialise từng post ra file.
    """
    if client is None:
        raise RuntimeError("Chỉ chạy script này bên trong Meta SRE")

    summaries: list[dict] = []
    for item in queries:
        path = "search/facebook_posts"
        params = {k: v for k, v in item.items() if v is not None}
        response = client.get(path=path, params=params)  # type: ignore[attr-defined]

        rows = []
        for page in response.pages():  # type: ignore[attr-defined]
            rows.extend(page.get("data") or [])

        summaries.append(
            {
                "q": item.get("q"),
                "since": item.get("since"),
                "until": item.get("until"),
                "matched": len(rows),
                # Ví dụ metric tổng hợp được phép phân tích trong SRE:
                "with_text": sum(1 for r in rows if (r.get("text") or "").strip()),
            }
        )
    return summaries


if __name__ == "__main__":
    example = [
        {
            "q": '"công nghệ" & (AI | "trí tuệ nhân tạo")',
            "since": 1704067200,
            "until": 1735689600,
        }
    ]
    print(run_searches(example))