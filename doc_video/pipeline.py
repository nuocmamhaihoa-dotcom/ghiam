"""Điểm vào duy nhất để đọc một video.

Máy chủ và PC cùng gọi read_video. Đổi cách đọc thì sửa ở đây: PC tải file
này về và đọc giống máy chủ, không cần cài lại chương trình trên PC.
"""

from __future__ import annotations

from pathlib import Path

from doc_video.frame import FrameRead
from doc_video.join import Result, build
from doc_video.video import read_inputs

# Một khung đọc mất vài giây. Chờ một khung quá lâu là nhóm tiến trình đọc đã hỏng.
FRAME_TIMEOUT_SECONDS = 900


def read_video(
    paths: list[Path],
    submit=None,
    work_dir: Path | None = None,
    progress=None,
    make_room=None,
    phase: float = 0.0,
    also_phase: float = 0.0,
    clocks: dict[str, float] | None = None,
    hold=None,
) -> tuple[Result, list[FrameRead]]:
    """Đọc video hoặc ảnh và ghép bảng số, tên, id. progress chỉ để hiện tiến độ, không đổi kết quả.

    make_room được gọi khi đĩa chặt lúc tách khung. PC không truyền thì vẫn đọc như trước.
    phase chỉ dùng cho hướng 2 và hướng 3. Mặc định 0 là đúng các khung hướng 1 đang đọc.
    also_phase đọc thêm một lỗ giây trong cùng lần giải mã. clocks gắn giây cho ảnh đã tách.
    hold được gọi trước phần đọc thêm, để nhường video mới.
    """
    frames = read_inputs(
        paths,
        submit=submit,
        work_dir=work_dir,
        task_timeout=FRAME_TIMEOUT_SECONDS,
        progress=progress,
        make_room=make_room,
        phase=phase,
        also_phase=also_phase,
        clocks=clocks,
        hold=hold,
    )
    return build(frames), frames
