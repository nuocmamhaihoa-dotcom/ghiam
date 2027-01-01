from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EligibilityAnswer:
    academic_or_nonprofit: bool
    public_interest_research: bool
    can_use_sre: bool
    will_not_export_raw: bool
    sanctioned_jurisdiction: bool


def evaluate(answer: EligibilityAnswer) -> dict[str, object]:
    blockers: list[str] = []
    if not answer.academic_or_nonprofit:
        blockers.append(
            "Content Library yêu cầu tổ chức học thuật hoặc phi lợi nhuận. Doanh nghiệp thương mại thường không đủ điều kiện."
        )
    if not answer.public_interest_research:
        blockers.append("Mục đích phải là nghiên cứu khoa học hoặc lợi ích công.")
    if not answer.can_use_sre:
        blockers.append("Phân tích phải chạy trong Meta Secure Research Environment hoặc cleanroom được duyệt.")
    if not answer.will_not_export_raw:
        blockers.append("Điều khoản cấm tải dữ liệu Facebook/Instagram raw ra khỏi cleanroom.")
    if answer.sanctioned_jurisdiction:
        blockers.append("Ứng viên hoặc tổ chức thuộc khu vực bị hạn chế theo điều kiện của Meta.")

    return {
        "eligible_to_apply": not blockers,
        "blockers": blockers,
        "next_step": (
            "Nộp đơn tại Research Tools Manager: https://transparency.meta.com/researchtools/meta-content-library/"
            if not blockers
            else "Dùng Hướng 2 (Graph API + PPCA) cho danh sách Page công khai. Không dùng Content Library."
        ),
        "apply_url": "https://transparency.meta.com/researchtools/meta-content-library/",
    }
