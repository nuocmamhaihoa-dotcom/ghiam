"""Dữ liệu giả để chạy pipeline phân tích Hướng 3 trên máy local.

Đây không phải dữ liệu Facebook thật và không thay thế Content Library API.
"""

from __future__ import annotations

MOCK_POSTS: list[dict] = [
    {
        "id": "mock-1",
        "text": "Cap nhat giao thong Ha Noi buoi sang",
        "creation_time": "2026-12-01T01:10:00+0000",
        "lang": "vi",
        "statistics": {"reaction_count": 12, "comment_count": 3, "share_count": 1},
    },
    {
        "id": "mock-2",
        "text": "Thong bao lich cat dien tai Ha Noi",
        "creation_time": "2026-12-01T08:00:00+0000",
        "lang": "vi",
        "statistics": {"reaction_count": 40, "comment_count": 9, "share_count": 6},
    },
    {
        "id": "mock-3",
        "text": "Weather update for Da Nang",
        "creation_time": "2026-12-02T02:30:00+0000",
        "lang": "en",
        "statistics": {"reaction_count": 5, "comment_count": 0, "share_count": 0},
    },
    {
        "id": "mock-4",
        "text": "Ha Noi mo them tuyen bus moi",
        "creation_time": "2026-12-02T11:15:00+0000",
        "lang": "vi",
        "statistics": {"reaction_count": 18, "comment_count": 4, "share_count": 2},
    },
]


def search_mock_posts(query: str) -> list[dict]:
    """Lọc thô theo từ khóa AND đơn giản trên dữ liệu giả."""
    tokens = [
        part.strip("()").lower()
        for part in query.replace("|", " ").replace("&", " ").replace("-", " ").split()
        if part.strip("()")
    ]
    # Với mock, yêu cầu mọi token xuất hiện — đủ để kiểm tra pipeline, không mô phỏng đầy đủ CL.
    required = [t for t in tokens if t]
    rows = []
    for post in MOCK_POSTS:
        text = str(post.get("text") or "").lower()
        if required and not all(token in text for token in required[:2]):
            # giữ kết quả nếu khớp ít nhất token đầu, để demo không bị rỗng khi query OR
            if required[0] not in text:
                continue
        rows.append(post)
    return rows
