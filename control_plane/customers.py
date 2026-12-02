"""Kho khách: chuẩn hoá, nhận diện trùng theo số điện thoại, bổ sung ô trống.

Cùng số điện thoại là một khách. Ô trống được điền. Thông tin khác thì giữ
dòng cũ và thêm dòng mới bên dưới trong cùng ô. Trùng thì không thêm lại.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import parse_qs, urlparse

from control_plane import db
from control_plane.vietnam_places import (
    address_content_rank,
    address_header_rank,
    address_piece_key,
    cell_is_short_admin_only,
    fold_vietnamese,
    has_address_keyword,
    has_vietnam_place,
    iter_address_pieces,
    strip_admin_or_short_address,
    strip_province_only_address,
)

FIELDS = (
    "name",
    "phone",
    "address",
    "adminAddress",
    "orderContent",
    "codAmount",
    "facebookUid",
    "tiktokId",
)
LINE_FIELDS = ("address", "adminAddress", "orderContent")
_COD_THOUSAND = re.compile(r"(?i)(\d+(?:[.,]\d+)?)\s*k\b")
_COD_MILLION = re.compile(r"(?i)(\d+(?:[.,]\d+)?)\s*tr(?:ieu)?\b")

_SCI = re.compile(r"^([+-]?)(\d+)(?:\.(\d+))?[eE]([+-]?\d+)$")
_INT_DOT_ZERO = re.compile(r"[+-]?\d+\.0+")
_DIGITS = re.compile(r"^\d{5,20}$")
_PHONE_BREAK = set(" -().\t")
_NUMBER_RUN = re.compile(r"\(?\+?\(?\d[\d \t.\-()]*\d")
_DIGIT_GROUP = re.compile(r"\d+")
_VN_PHONE = re.compile(r"0(?:[2-9]\d{8}|[12]\d{9})")


def collapse(value: Any) -> str:
    if not value:
        return ""
    return " ".join(str(value).split())


def expand_scientific(value: str) -> str:
    """Giữ nguyên chữ số UID/SĐT trong dạng 1.00e+15, không đi qua float."""
    text = collapse(value)
    if not text or text.isdigit():
        return text
    head = text[0]
    if not (head.isdigit() or head in "+-"):
        return text
    if _INT_DOT_ZERO.fullmatch(text):
        return text.lstrip("+").split(".", 1)[0]
    match = _SCI.fullmatch(text)
    if not match:
        return text
    sign, whole, frac, exp_text = match.groups()
    digits = whole + (frac or "")
    if not digits:
        return text
    shift = int(exp_text) - len(frac or "")
    if shift < 0:
        return text
    body = (digits + ("0" * shift)).lstrip("0") or "0"
    if len(body) > 20:
        return text
    return ("-" if sign == "-" else "") + body


def clean_name(value: Any) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    if "\n" not in text:
        collapsed = collapse(text)
        return collapsed if len(collapsed) <= 120 else collapsed[:120].rstrip()
    lines: list[str] = []
    seen: set[str] = set()
    for raw in text.split("\n"):
        line = collapse(raw)
        if not line:
            continue
        if len(line) > 120:
            line = line[:120].rstrip()
        key = line.casefold()
        if key in seen:
            continue
        seen.add(key)
        lines.append(line)
        if len(lines) >= 24:
            break
    return "\n".join(lines)


def name_key(value: str) -> str:
    return clean_name(value).casefold()


def clean_phone(value: Any) -> str:
    text = collapse(value)
    if not text:
        return ""
    leading_plus = False
    if text.isdigit():
        digits = text
    else:
        if text[:4].lower() == "tel:":
            text = text[4:].strip()
            if not text:
                return ""
        digits = ""
        started = False
        for character in text:
            if not started and character == "+":
                leading_plus = True
                started = True
                continue
            started = True
            if character.isdigit():
                digits += character
                continue
            if character in _PHONE_BREAK:
                continue
            break
    if not (8 <= len(digits) <= 15):
        return ""
    if digits.startswith("0084") and len(digits) >= 13:
        rest = digits[4:]
        return rest if rest.startswith("0") else "0" + rest
    if digits.startswith("084") and len(digits) >= 12:
        rest = digits[3:]
        return rest if rest.startswith("0") else "0" + rest
    if digits.startswith("84") and len(digits) >= 11:
        rest = digits[2:]
        return rest if rest.startswith("0") else "0" + rest
    if leading_plus and digits.startswith("84") and len(digits) >= 10:
        return "0" + digits[2:]
    if digits.startswith("00") and not digits.startswith("0084"):
        trimmed = digits.lstrip("0")
        if len(trimmed) == 9 and trimmed[:1] in "35789":
            return "0" + trimmed
    if len(digits) == 9 and digits[:1] in "35789":
        return "0" + digits
    return ("+" + digits) if leading_plus and not digits.startswith("84") else digits


def is_facebook_id_digits(value: Any) -> bool:
    """UID Facebook 13–20 số, không phải SĐT 0xx/84xx."""
    text = expand_scientific(collapse(value))
    return (
        13 <= len(text) <= 20
        and text.isdecimal()
        and not text.startswith("0")
        and not text.startswith("84")
    )


def is_vn_phone(value: str) -> bool:
    """Số Việt Nam dạng chuẩn 0xx: di động 10 số, cố định / đầu 01x cũ 11 số."""
    return bool(value) and _VN_PHONE.fullmatch(value) is not None


_EXACT_10_PHONE = re.compile(r"0[2-9]\d{8}")
MAX_PHONE_CHARS = 12


def _only_digits(value: str) -> str:
    return "".join(character for character in value if character.isdigit())


def _exact_country_phone(digits: str) -> str:
    """0084, 084 hoặc 84 cộng đúng phần còn lại, không dư chữ số subscriber."""
    for prefix in ("0084", "084", "84"):
        if not digits.startswith(prefix):
            continue
        rest = digits[len(prefix) :]
        if not rest or rest[0] in "16":
            return ""
        phone = rest if rest.startswith("0") else "0" + rest
        if len(phone) == 10 and _EXACT_10_PHONE.fullmatch(phone):
            return phone
        if is_vn_phone(phone) and phone.startswith("0") and len(phone) <= MAX_PHONE_CHARS:
            return phone
        return ""
    return ""


def keep_stored_phone(value: str) -> str:
    """Giữ số bắt đầu bằng 0 hoặc 84, không quá 12 chữ số.

    Số đúng 10 ký tự bắt đầu bằng 0 được giữ nguyên, không cắt và không xóa.
    Dãy bắt đầu bằng 1 hoặc 6 bị bỏ. Dãy dài hơn 12 chữ số chỉ còn lại khi
    đó đúng là mã 84 bọc một số 10 ký tự, không phải một dãy dài bị cắt cụt.
    """
    digits = value if value.isdigit() else _only_digits(value)
    if not digits or digits[0] in "16":
        return ""
    if len(digits) == 10 and digits.startswith("0") and _EXACT_10_PHONE.fullmatch(digits):
        return digits
    if len(digits) > MAX_PHONE_CHARS:
        return _exact_country_phone(digits)
    if digits.startswith("84"):
        return _exact_country_phone(digits)
    if not digits.startswith("0"):
        phone = clean_phone(digits)
        if (
            len(phone) == 10
            and phone.startswith("0")
            and _EXACT_10_PHONE.fullmatch(phone)
            and digits == phone[1:]
        ):
            return phone
        return ""
    if is_vn_phone(digits) and len(digits) <= MAX_PHONE_CHARS:
        return digits
    return ""


def _national_len(rest: str) -> int | None:
    head = rest[:1]
    if head in ("3", "4", "5", "6", "7", "8", "9"):
        return 9
    if head in ("1", "2"):
        return 10
    return None


def _target_len(digits: str) -> int | None:
    """Một số đủ dài bao nhiêu chữ số, đoán từ đầu số: 09x 10 số, 02x 11 số, 84… thêm 2."""
    for prefix in ("0084", "084", "84"):
        if digits.startswith(prefix) and len(digits) > len(prefix):
            rest = digits[len(prefix) :]
            extra = 0
            if rest.startswith("0"):
                rest = rest[1:]
                extra = 1
            size = _national_len(rest)
            return None if size is None else len(prefix) + extra + size
    if digits.startswith("00"):
        return None
    if digits.startswith("0"):
        if len(digits) == 1:
            return None
        size = _national_len(digits[1:])
        return None if size is None else 1 + size
    return _national_len(digits)


def _phones_in_run(run: str) -> list[str]:
    groups = _DIGIT_GROUP.findall(run)
    digits = "".join(groups)
    if not digits or is_facebook_id_digits(digits):
        return []
    whole = clean_phone(run)
    if is_vn_phone(whole):
        return [whole]
    if len(groups) < 2:
        return []
    phones: list[str] = []
    pending = ""
    for group in groups:
        candidate = pending + group
        target = _target_len(candidate)
        if target is not None and len(candidate) > target:
            candidate = group
            target = _target_len(candidate)
            if target is not None and len(candidate) > target:
                pending = ""
                continue
        if target is not None and len(candidate) == target:
            phone = clean_phone(candidate)
            if is_vn_phone(phone):
                phones.append(phone)
            pending = ""
        else:
            pending = candidate
    if pending:
        phone = clean_phone(pending)
        if is_vn_phone(phone):
            phones.append(phone)
    return phones


def phones_in_text(value: Any) -> list[str]:
    """Mọi số Việt Nam trong chữ, theo thứ tự: "0901222333 - 0912345678" là hai số. Không cắt UID Facebook."""
    text = collapse(value)
    if not text:
        return []
    found: list[str] = []
    for match in _NUMBER_RUN.finditer(text):
        for phone in _phones_in_run(match.group(0)):
            if phone not in found:
                found.append(phone)
    return found


def extract_phone(value: Any) -> str:
    """Lấy số điện thoại Việt Nam từ ô. Không lấy UID Facebook, số nước ngoài hay số ngắn."""
    text = expand_scientific(collapse(value))
    if not text or is_facebook_id_digits(text):
        return ""
    phone = clean_phone(text)
    if is_vn_phone(phone):
        return phone
    found = phones_in_text(text)
    return found[0] if found else ""


def keep_vn_phones(value: Any) -> str:
    """Giữ số bắt đầu bằng 0 hoặc 84, dài không quá 12 ký tự.

    Số đúng 10 ký tự bắt đầu bằng 0 giữ nguyên. Dãy bắt đầu bằng 1 hoặc 6,
    và dãy dài hơn 12 chữ số, không được nạp. Một ô nhiều dòng thì mỗi dòng
    còn lại một số hợp lệ.
    """
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return ""
    kept: list[str] = []
    seen: set[str] = set()

    def add(phone: str) -> None:
        kept_phone = keep_stored_phone(phone)
        if not kept_phone or kept_phone in seen:
            return
        seen.add(kept_phone)
        kept.append(kept_phone)

    for raw in text.split("\n"):
        stripped = raw.strip()
        if not stripped:
            continue
        found = phones_in_text(stripped)
        if found:
            for phone in found:
                add(phone)
            continue
        add(clean_phone(stripped))
    return "\n".join(kept)


_UID_SPLIT = re.compile(r"[\s,;|]+")
_UID_DIGIT_RUN = re.compile(r"(?<!\d)[1-9]\d{4,19}(?!\d)")
_SCI_TOKEN = re.compile(r"(?<![\w.])\d+\.\d+[eE][+\-]?\d+")
_UID_SKIP = frozenset(
    {
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
        "web.facebook.com",
        "fb.com",
        "www.fb.com",
        "fb.me",
        "www.fb.me",
        "profile.php",
        "people",
        "home",
        "watch",
        "reel",
        "reels",
        "photo",
        "photos",
        "login",
        "share",
        "sharer",
        "groups",
        "pages",
        "stories",
    }
)


def _is_vn_phone_value(value: str) -> bool:
    return bool(value) and is_vn_phone(clean_phone(value))


def extract_facebook_uid(value: Any) -> str:
    """Lấy một UID Facebook từ ô: số, dạng khoa học, hoặc link facebook.com. Không lấy SĐT Việt Nam."""
    text = collapse(value)
    if not text:
        return ""
    expanded = expand_scientific(text)
    if _is_vn_phone_value(expanded) and not is_facebook_id_digits(expanded):
        return ""
    cleaned = _clean_one_facebook_uid(text)
    if not cleaned:
        return ""
    if cleaned.isdigit():
        if _is_vn_phone_value(cleaned) and not is_facebook_id_digits(cleaned):
            return ""
        if 5 <= len(cleaned) <= 20 and not cleaned.startswith("0"):
            return cleaned
        return ""
    lowered = text.casefold()
    if "facebook.com" not in lowered and "fb.com" not in lowered and "fb.me" not in lowered:
        return ""
    if cleaned.casefold() in _UID_SKIP or cleaned.casefold().endswith((".com", ".me")):
        return ""
    return cleaned


_TIKTOK_HANDLE = re.compile(r"^[\w.]{2,80}$", re.UNICODE)
_TIKTOK_SKIP = frozenset(
    {"www", "m", "t", "video", "tag", "music", "discover", "foryou", "following", "live"}
)


def _accept_tiktok_handle(handle: str) -> str:
    text = collapse(handle).strip(".,/")
    if not text or len(text) < 2 or len(text) > 80 or text.casefold() in _TIKTOK_SKIP:
        return ""
    if _is_vn_phone_value(text):
        return ""
    if text.isdigit():
        if text.startswith("0") or (text.startswith("84") and len(text) >= 10):
            return ""
        return text if 5 <= len(text) <= 32 else ""
    if not _TIKTOK_HANDLE.fullmatch(text):
        return ""
    return text


def extract_tiktok_id(value: Any) -> str:
    """Lấy một ID TikTok từ ô. Nạp và tra dùng cùng hàm này.

    Nhận @tên, tên thuần, link có @tên, link /t/mã và link rút gọn vm.tiktok.com.
    ID số dài vẫn nhận khi không phải số điện thoại Việt Nam.
    """
    text = collapse(value)
    if not text or text.startswith("#"):
        return ""
    lowered = text.casefold()
    if "tiktok.com" in lowered:
        parsed = urlparse(text if "://" in text else "https://" + text)
        parts = [part for part in parsed.path.split("/") if part and part not in (".", "..")]
        host = (parsed.netloc or "").casefold().split(":", 1)[0]
        chosen = ""
        for part in parts:
            if part.startswith("@"):
                chosen = part[1:]
                break
        if not chosen and parts:
            head = parts[0].casefold()
            if head in {"t", "video"} and len(parts) > 1:
                chosen = parts[1]
            elif host.startswith("vm.") or host.startswith("vt."):
                chosen = parts[-1]
            elif head not in _TIKTOK_SKIP:
                chosen = parts[0].lstrip("@")
        return _accept_tiktok_handle(chosen)
    token = text.lstrip("@").split()[0] if text else ""
    return _accept_tiktok_handle(token)


def tiktok_ids_in_text(value: Any) -> list[str]:
    """Mọi ID TikTok trong chữ, theo thứ tự. Không lấy số điện thoại Việt Nam."""
    text = collapse(value)
    if not text:
        return []
    found: list[str] = []

    def add(item: str) -> None:
        if item and item not in found:
            found.append(item)

    add(extract_tiktok_id(text))
    for token in re.split(r"[\s,;|]+", text):
        add(extract_tiktok_id(token))
    return found


def facebook_uids_in_text(value: Any) -> list[str]:
    """Mọi UID Facebook trong chữ, theo thứ tự. Không lấy số điện thoại Việt Nam."""
    text = collapse(value)
    if not text:
        return []
    found: list[str] = []

    def add(uid: str) -> None:
        if uid and uid not in found:
            found.append(uid)

    add(extract_facebook_uid(text))
    for token in _UID_SPLIT.split(text):
        add(extract_facebook_uid(token))
    for match in _SCI_TOKEN.finditer(text):
        add(extract_facebook_uid(match.group(0)))
    for match in _UID_DIGIT_RUN.finditer(text):
        add(extract_facebook_uid(match.group(0)))
    return found


def phone_lookup_keys(value: Any) -> list[str]:
    """Các dạng cùng một số Việt Nam: 0xx, 84xx, thiếu số 0."""
    phone = clean_phone(value)
    if not phone:
        return []
    keys = [phone]
    if phone.startswith("0") and len(phone) >= 10:
        rest = phone[1:]
        keys.extend([rest, "84" + rest, "+84" + rest, "084" + rest, "0084" + rest])
    elif len(phone) == 9 and phone[:1] in "35789":
        keys.extend(["0" + phone, "84" + phone, "+84" + phone])
    seen: set[str] = set()
    unique: list[str] = []
    for key in keys:
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(key)
    return unique


def split_address_lines(value: Any) -> list[str]:
    if not value:
        return []
    text = str(value)
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    seen: set[str] = set()
    for raw in text.split("\n"):
        line = " ".join(raw.split())
        if not line:
            continue
        if len(line) > 400:
            line = line[:400].rstrip()
        key = line.casefold() if line.isascii() else unicodedata.normalize("NFC", line).casefold()
        if key in seen:
            continue
        seen.add(key)
        lines.append(line)
        if len(lines) >= 24:
            break
    return lines


def join_address_lines(*parts: Any) -> str:
    return "\n".join(split_address_lines("\n".join(str(part or "") for part in parts)))


_LINE_CAP = 24


def _line_key(line: str) -> str:
    if line.isascii():
        return line.casefold()
    return unicodedata.normalize("NFC", line).casefold()


def _plain_lines(value: Any) -> list[str]:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    seen: set[str] = set()
    for raw in text.split("\n"):
        line = " ".join(raw.split())
        if not line:
            continue
        key = _line_key(line)
        if key in seen:
            continue
        seen.add(key)
        lines.append(line)
    return lines


def append_distinct_lines(current: str, new: str, limit: int = _LINE_CAP) -> str:
    """Giữ nguyên dòng cũ. Dòng mới khác thì thêm bên dưới trong cùng ô. Trùng thì bỏ."""
    if not str(new or "").strip():
        return current
    lines = _plain_lines(current)
    seen = {_line_key(line) for line in lines}
    added = False
    for line in _plain_lines(new):
        key = _line_key(line)
        if key in seen:
            continue
        if len(lines) >= limit:
            break
        seen.add(key)
        lines.append(line)
        added = True
    if not added:
        return current
    return "\n".join(lines)


_REPEAT_SEPARATORS = ("", "\n", " ", ", ", ",", " | ", "|", " / ", "/")


def _has_letter(text: str) -> bool:
    return any(char.isalpha() for char in text)


def _copies_match(text: str, unit: str, sep: str, copies: int) -> bool:
    unit_len = len(unit)
    sep_len = len(sep)
    step = unit_len + sep_len
    if copies < 2 or len(text) != copies * unit_len + (copies - 1) * sep_len:
        return False
    if text[:unit_len] != unit:
        return False
    for index in range(1, copies):
        start = index * step
        if sep_len and text[start - sep_len : start] != sep:
            return False
        if text[start : start + unit_len] != unit:
            return False
    return True


def exact_repeat_unit(text: str) -> str | None:
    """Khối dài nhất lặp y hệt thành cả chuỗi. Khác một ký tự thì không tính.

    Khối phải từ 8 ký tự và có ít nhất một chữ. Các bản có thể dính liền,
    hoặc cách nhau bởi xuống dòng, dấu cách, phẩy, gạch đứng hay gạch chéo.
    """
    size = len(text)
    if size < 16 or not _has_letter(text):
        return None
    best: str | None = None
    for sep in _REPEAT_SEPARATORS:
        sep_len = len(sep)
        total = size + sep_len
        max_copies = total // (8 + sep_len)
        if max_copies < 2:
            continue
        copies = 2
        while copies <= max_copies:
            if total % copies == 0:
                unit_len = total // copies - sep_len
                unit = text[:unit_len]
                if (
                    unit_len >= 8
                    and (best is None or unit_len > len(best))
                    and _has_letter(unit)
                    and _copies_match(text, unit, sep, copies)
                ):
                    best = unit
                    if sep_len == 0 and copies == 2:
                        return unit
            copies += 1
    return best


def _collapse_address_block(value: str) -> str:
    text = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    return "\n".join(" ".join(line.split()) for line in text.split("\n")).strip("\n")


def _peel_exact_repeats(text: str) -> str:
    current = text
    for _ in range(8):
        unit = exact_repeat_unit(current)
        if not unit or unit == current:
            return current
        current = unit
    return current


def dedupe_exact_address(value: Any) -> str:
    """Xóa mọi bản lặp y hệt trong ô địa chỉ, chỉ giữ một bản.

    So khớp nguyên khối, phân biệt hoa thường. Một từ lặp trong câu địa chỉ
    vẫn giữ nguyên. Chuỗi không đổi thì trả về đúng bản gốc.
    """
    raw = "" if value is None else str(value)
    if not raw.strip():
        return raw
    collapsed = _collapse_address_block(raw)
    peeled = _peel_exact_repeats(collapsed)
    seen: set[str] = set()
    lines: list[str] = []
    dropped = False
    for line in peeled.split("\n"):
        item = _peel_exact_repeats(line) if line else ""
        if item:
            if item in seen:
                dropped = True
                continue
            seen.add(item)
        lines.append(item)
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    result = "\n".join(lines)
    if not dropped and result == collapsed:
        return raw
    return result


MIN_STORED_ADDRESS_CHARS = 30


def is_long_address(value: Any) -> bool:
    """Ô địa chỉ chỉ dùng khi còn từ 30 ký tự sau khi gộp khoảng trắng."""
    return len(collapse(value)) >= MIN_STORED_ADDRESS_CHARS


def address_length_bound(value: Any) -> int:
    """Chặn trên độ dài sau khi xếp: mỗi khoảng trắng thêm tối đa một dấu phẩy."""
    collapsed = collapse(value)
    return len(collapsed) + collapsed.count(" ")


def keep_long_address(value: Any) -> str:
    """Giữ nguyên địa chỉ nếu từ 30 ký tự; dưới 30 thì để trống, không nạp."""
    text = str(value or "")
    return text if is_long_address(text) else ""


def clean_address(value: Any) -> str:
    """Một dòng địa chỉ giữ đến 400 ký tự. Nhiều dòng thì tối đa 24 dòng, mỗi dòng 400 ký tự."""
    if not value:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    if "\n" not in text:
        return dedupe_exact_address(" ".join(text.split())[:400].rstrip())
    return dedupe_exact_address(join_address_lines(text))


def _address_richness(text: str) -> tuple[int, int]:
    folded = fold_vietnamese(text)
    words = set(folded.split())
    full = len(words & {"tinh", "thanh", "phuong", "quan", "huyen", "xa", "thon", "xom", "thi"})
    return full, len(text)


def compose_address(parts: list[tuple[int, str, str]]) -> str:
    """Gộp các ô thành một dòng: số nhà, thôn, xã, huyện, tỉnh.

    Trong một ô, máy tách dấu phẩy và từ khóa hành chính rồi xếp lại.
    «12 Đường Phú Thọ» giữ nguyên vì Phú Thọ nằm trong tên đường.
    """
    found: dict[str, tuple[int, int, int, str, tuple[int, int]]] = {}
    for index, header, raw in parts:
        forced = address_header_rank(header)
        for seg_index, piece in enumerate(iter_address_pieces(raw)):
            rank = address_content_rank(piece)
            if rank == 0 and forced is not None:
                rank = forced
            key = address_piece_key(piece, rank, header)
            if not key:
                continue
            richness = _address_richness(piece)
            current = found.get(key)
            if current is None:
                found[key] = (rank, index, seg_index, piece, richness)
                continue
            _rank, index_c, seg_c, text_c, rich_c = current
            if (index, seg_index) < (index_c, seg_c):
                place = (index, seg_index)
            else:
                place = (index_c, seg_c)
            if richness > rich_c:
                text, rich = piece, richness
            else:
                text, rich = text_c, rich_c
            found[key] = (rank, place[0], place[1], text, rich)
    if not found:
        return ""
    ordered = sorted(found.values(), key=lambda item: (item[0], item[1], item[2]))
    return ", ".join(item[3] for item in ordered)


def arranged_address(value: str) -> str:
    """Xếp một địa chỉ từ số nhà đến tỉnh. Rỗng nếu không còn mảnh dùng được."""
    text = str(value or "").strip()
    if not text:
        return ""
    return compose_address([(0, "", text)])


def address_key(value: str) -> str:
    return " | ".join(line.casefold() for line in split_address_lines(value))


def clean_admin_address(value: Any) -> str:
    if not value:
        return ""
    return join_address_lines(value)


def clean_order_content(value: Any) -> str:
    if not value:
        return ""
    return join_address_lines(value)


def _cod_number(text: str) -> str:
    try:
        return str(int(round(float(text.replace(",", ".")))))
    except ValueError:
        return ""


def _clean_each_line(value: Any, cleaner: Any) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    if "\n" not in text:
        return cleaner(value)
    lines: list[str] = []
    seen: set[str] = set()
    for raw in text.split("\n"):
        line = cleaner(raw)
        if not line:
            continue
        key = line.casefold()
        if key in seen:
            continue
        seen.add(key)
        lines.append(line)
        if len(lines) >= 24:
            break
    return "\n".join(lines)


def _clean_one_cod_amount(value: Any) -> str:
    text = collapse(value)
    if not text:
        return ""
    thousand = _COD_THOUSAND.search(text)
    if thousand:
        base = _cod_number(thousand.group(1))
        return str(int(base) * 1000) if base else ""
    million = _COD_MILLION.search(text)
    if million:
        amount = million.group(1).replace(",", ".")
        try:
            return str(int(round(float(amount) * 1_000_000)))
        except ValueError:
            return ""
    digits = "".join(character for character in text if character.isdigit())
    if not digits:
        return ""
    if digits.startswith("0") and 9 <= len(digits) <= 15:
        return ""
    if len(digits) > 12:
        return ""
    return str(int(digits))


def clean_cod_amount(value: Any) -> str:
    return _clean_each_line(value, _clean_one_cod_amount)


def _clean_one_facebook_uid(value: Any) -> str:
    text = expand_scientific(collapse(value))
    if not text:
        return ""
    lowered = text.casefold()
    if "facebook.com" in lowered or "fb.com" in lowered or lowered.startswith("http"):
        parsed = urlparse(text if "://" in text else "https://" + text)
        query_id = parse_qs(parsed.query).get("id", [""])[0]
        if _DIGITS.fullmatch(query_id):
            return query_id
        path = parsed.path.rstrip("/").split("/")[-1]
        if _DIGITS.fullmatch(path):
            return path
    if _DIGITS.fullmatch(text):
        return text
    return text[:80]


def clean_facebook_uid(value: Any) -> str:
    return _clean_each_line(value, _clean_one_facebook_uid)


def facebook_key(value: str) -> str:
    return clean_facebook_uid(value).casefold()


def _clean_one_tiktok_id(value: Any) -> str:
    return extract_tiktok_id(value)


def clean_tiktok_id(value: Any) -> str:
    return _clean_each_line(value, _clean_one_tiktok_id)


def tiktok_key(value: str) -> str:
    return clean_tiktok_id(value).casefold()


def tiktok_storage_keys(value: Any) -> list[str]:
    """Mỗi ID trong ô, đã hạ chữ, để đối chiếu không phân biệt hoa thường."""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    keys: list[str] = []
    seen: set[str] = set()
    for raw in text.split("\n"):
        item = extract_tiktok_id(raw)
        if not item:
            continue
        key = item.casefold()
        if key in seen:
            continue
        seen.add(key)
        keys.append(key)
    return keys


def clean_phone_field(value: Any) -> str:
    """Ô SĐT chỉ giữ số điện thoại Việt Nam. UID, số nước ngoài và số ngắn bị bỏ."""
    return keep_vn_phones(value)


_CLEANERS = {
    "name": clean_name,
    "phone": clean_phone_field,
    "address": clean_address,
    "adminAddress": clean_admin_address,
    "orderContent": clean_order_content,
    "codAmount": clean_cod_amount,
    "facebookUid": clean_facebook_uid,
    "tiktokId": clean_tiktok_id,
}

_KEYS = {
    "name": name_key,
    "phone": clean_phone,
    "address": address_key,
    "adminAddress": address_key,
    "orderContent": address_key,
    "codAmount": clean_cod_amount,
    "facebookUid": facebook_key,
    "tiktokId": tiktok_key,
}


def _same_phone_and_uid(phone: str, facebook_uid: str) -> bool:
    left = collapse(phone)
    right = collapse(facebook_uid)
    if not left or not right:
        return False
    if left == right:
        return True
    left_digits = _only_digits(left)
    right_digits = _only_digits(right)
    return bool(left_digits) and left_digits == right_digits and left_digits == left and right_digits == right


def phones_without_matching_uids(phone: str, facebook_uid: str) -> str:
    """Bỏ khỏi cột SĐT những dòng giống UID Facebook. Không đụng số khác."""
    text = str(facebook_uid or "").replace("\r\n", "\n").replace("\r", "\n")
    uids = [collapse(line) for line in text.split("\n")]
    uids = [line for line in uids if line]
    if not uids:
        return str(phone or "")
    kept: list[str] = []
    for raw in str(phone or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if any(_same_phone_and_uid(line, uid) for uid in uids):
            continue
        kept.append(line)
    return "\n".join(kept)


def clean_row(raw: dict[str, Any] | None) -> dict[str, str]:
    source = raw or {}
    cleaned = {field: _CLEANERS[field](source.get(field) or "") for field in FIELDS}
    cleaned["phone"] = phones_without_matching_uids(cleaned["phone"], cleaned["facebookUid"])
    return cleaned


def has_data(row: dict[str, str]) -> bool:
    return any(row.get(field) for field in FIELDS)


def has_phone(row: dict[str, str]) -> bool:
    return bool(keep_vn_phones(row.get("phone") or ""))


def identity_keys(row: dict[str, str]) -> list[tuple[str, str]]:
    """Chỉ gộp khi trùng số điện thoại. 0xx / 84xx / thiếu 0 là cùng một khách."""
    phone = extract_phone(row.get("phone") or "")
    if not phone:
        return []
    return [("phone", key) for key in (phone_lookup_keys(phone) or [phone])]


def _new_id() -> str:
    return uuid.uuid4().hex


def _as_customer(raw: dict[str, Any], existing: bool) -> dict[str, Any]:
    cleaned = clean_row(raw)
    if not existing:
        cleaned["address"] = keep_long_address(cleaned.get("address") or "")
    return {
        "id": str(raw.get("id") or "") or _new_id(),
        "existing": existing,
        "createdAt": str(raw.get("createdAt") or ""),
        "updatedAt": str(raw.get("updatedAt") or ""),
        **cleaned,
    }


class _UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.rank = [0] * size

    def find(self, item: int) -> int:
        parent = self.parent
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(self, left: int, right: int) -> None:
        root_left = self.find(left)
        root_right = self.find(right)
        if root_left == root_right:
            return
        if self.rank[root_left] < self.rank[root_right]:
            self.parent[root_left] = root_right
            return
        if self.rank[root_left] > self.rank[root_right]:
            self.parent[root_right] = root_left
            return
        self.parent[root_right] = root_left
        self.rank[root_left] += 1


def _line_ranks(line: str) -> set[int]:
    ranks: set[int] = set()
    for piece in iter_address_pieces(line):
        rank = address_content_rank(piece)
        if address_piece_key(piece, rank):
            ranks.add(rank)
    if not ranks:
        ranks.add(address_content_rank(line))
    return ranks


def _incoming_address_line(value: str) -> str:
    """Xếp từng địa chỉ. Mảnh của một địa chỉ gộp lại. Hai địa chỉ khác thì giữ hai dòng."""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    if address_length_bound(text) < MIN_STORED_ADDRESS_CHARS:
        return ""
    raw_lines = [" ".join(raw.split()) for raw in text.split("\n")]
    raw_lines = [line for line in raw_lines if line]
    if not raw_lines:
        return ""
    if len(raw_lines) == 1:
        return keep_long_address(arranged_address(raw_lines[0]) or raw_lines[0])
    groups: list[list[str]] = []
    current: list[str] = []
    seen: set[int] = set()
    for line in raw_lines:
        ranks = _line_ranks(line)
        if current and (ranks & seen):
            groups.append(current)
            current = []
            seen = set()
        current.append(line)
        seen.update(ranks)
    if current:
        groups.append(current)
    lines: list[str] = []
    used: set[str] = set()
    for group in groups:
        arranged = arranged_address("\n".join(group)) or ", ".join(group)
        key = _line_key(arranged)
        if key in used:
            continue
        used.add(key)
        lines.append(arranged)
    return keep_long_address("\n".join(lines))


def _pick(members: list[dict[str, Any]], field: str) -> str:
    ordered = [row for row in members if row["existing"]] + [row for row in members if not row["existing"]]
    if field == "phone":
        for row in ordered:
            if row.get(field):
                return str(row[field])
        return ""
    value = ""
    for row in ordered:
        piece = str(row.get(field) or "")
        if field == "address" and piece and not row["existing"]:
            piece = _incoming_address_line(piece)
        value = append_distinct_lines(value, piece)
    return value


def _merge_group(members: list[dict[str, Any]], now: str) -> dict[str, Any]:
    existing = [row for row in members if row["existing"]]
    incoming = [row for row in members if not row["existing"]]
    seed = existing[0] if existing else incoming[0]
    merged = {
        "id": seed["id"] if existing else _new_id(),
        "createdAt": seed.get("createdAt") or now,
        "updatedAt": now,
        "existing": bool(existing),
    }
    for field in FIELDS:
        merged[field] = _pick(members, field)
    changed = False
    if existing:
        before = {field: existing[0].get(field) or "" for field in FIELDS}
        if any(merged[field] != before[field] for field in FIELDS):
            changed = True
        if len(existing) > 1:
            changed = True
    else:
        changed = True
    merged["changed"] = changed
    merged["absorbed"] = max(0, len(existing) - 1)
    return merged


def fold_customers(
    stored: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
    now: str,
) -> tuple[list[dict[str, Any]], dict[str, int], list[str]]:
    """Ghép khách mới vào kho khi trùng số điện thoại.

    Một số điện thoại là một hàng. Ô trống được điền. Thông tin khác mà khác
    nhau thì giữ dòng cũ và thêm dòng mới bên dưới trong cùng ô. Trùng thì
    không thêm. Không có số điện thoại thì bỏ qua, không lưu.
    """
    kept_incoming: list[dict[str, Any]] = []
    skipped = 0
    for raw in incoming:
        row = clean_row(raw)
        if not has_phone(row):
            skipped += 1
            continue
        kept_incoming.append(_as_customer(row, False))
    records = [_as_customer(row, True) for row in stored] + kept_incoming
    union = _UnionFind(len(records))
    buckets: dict[tuple[str, str], int] = {}
    for index, row in enumerate(records):
        for key in identity_keys(row):
            seen = buckets.get(key)
            if seen is None:
                buckets[key] = index
            else:
                union.union(seen, index)
    groups: dict[int, list[dict[str, Any]]] = {}
    for index, row in enumerate(records):
        groups.setdefault(union.find(index), []).append(row)
    folded: list[dict[str, Any]] = []
    created = 0
    updated = 0
    unchanged = 0
    absorbed = 0
    for members in groups.values():
        merged = _merge_group(members, now)
        absorbed += int(merged.pop("absorbed"))
        changed = bool(merged.pop("changed"))
        existing = bool(merged.pop("existing"))
        had_incoming = any(not row["existing"] for row in members)
        existing_updated = next((row.get("updatedAt") or "" for row in members if row["existing"]), "")
        if existing and changed:
            updated += 1
            merged["write"] = True
        elif existing and had_incoming:
            unchanged += 1
            merged["updatedAt"] = existing_updated or now
            merged["write"] = False
        elif existing:
            merged["updatedAt"] = existing_updated or now
            merged["write"] = False
        else:
            created += 1
            merged["write"] = True
        folded.append(merged)
    folded.sort(key=lambda row: (row.get("updatedAt") or "", row.get("createdAt") or ""), reverse=True)
    removed_ids = sorted(
        {row["id"] for row in records if row["existing"]} - {row["id"] for row in folded if row.get("id")}
    )
    return (
        folded,
        {
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "skipped": skipped,
            "absorbed": absorbed,
            "incoming": len(incoming),
            "kept": len(kept_incoming),
            "total": len(folded),
            "removed": len(removed_ids),
        },
        removed_ids,
    )


def _merge_one(
    current: dict[str, Any],
    incoming: dict[str, str],
    now: str,
    address_ready: bool = False,
) -> tuple[dict[str, Any], list[str], str]:
    """Một khách sẵn có + một dòng đã làm sạch.

    Số điện thoại giữ nguyên. Ô trống được điền. Tên, địa chỉ và thông tin
    khác nếu khác thì thêm một dòng bên dưới trong cùng ô.
    """
    merged: dict[str, Any] = {
        "id": str(current.get("id") or "") or _new_id(),
        "createdAt": str(current.get("createdAt") or "") or now,
        "updatedAt": str(current.get("updatedAt") or "") or now,
    }
    changed = False
    for field in FIELDS:
        value = str(current.get(field) or "")
        new = incoming.get(field) or ""
        if field == "phone":
            merged[field] = value or new
            continue
        if field == "address" and new and not address_ready:
            new = _incoming_address_line(new)
        merged_value = append_distinct_lines(value, new)
        if merged_value != value:
            value = merged_value
            changed = True
        merged[field] = value
    merged["write"] = changed
    if changed:
        merged["updatedAt"] = now
        return merged, [], "updated"
    return merged, [], "unchanged"


def merge_existing_with_incoming(
    existing: list[dict[str, Any]],
    incoming: dict[str, Any],
    now: str,
    incoming_clean: bool = False,
) -> tuple[dict[str, Any], list[str], str]:
    """Ghép một dòng file vào các khách cùng SĐT.

    Ô trống điền thêm. Thông tin khác thì thêm dòng trong cùng ô. SĐT không đổi.
    """
    cleaned = incoming if incoming_clean else clean_row(incoming)
    cleaned = dict(cleaned)
    cleaned["address"] = keep_long_address(cleaned.get("address") or "")
    address_ready = bool(incoming_clean)
    if len(existing) == 1:
        return _merge_one(existing[0], cleaned, now, address_ready=address_ready)
    if not existing:
        created = {"id": _new_id(), "createdAt": now, "updatedAt": now}
        for field in FIELDS:
            created[field] = cleaned.get(field) or ""
        if not address_ready:
            created["address"] = keep_long_address(
                _incoming_address_line(created["address"]) or created["address"]
            )
        created["write"] = True
        return created, [], "created"
    incoming_row = _as_customer(cleaned, False)
    members = [_as_customer(row, True) for row in existing] + [incoming_row]
    merged = _merge_group(members, now)
    extra_ids = [str(row.get("id") or "") for row in existing if str(row.get("id") or "") != merged["id"]]
    extra_ids = [item for item in extra_ids if item]
    changed = bool(merged.pop("changed"))
    merged.pop("existing", None)
    merged.pop("absorbed", None)
    if changed:
        merged["write"] = True
        return merged, extra_ids, "updated"
    merged["write"] = False
    if extra_ids:
        merged["write"] = True
        return merged, extra_ids, "updated"
    return merged, extra_ids, "unchanged"


def ingest_customers(
    db_path: Any,
    incoming: Iterator[dict[str, Any]],
    now: str,
    flush_every: int = 400,
    cleaned: bool = False,
    progress: Callable[[dict[str, int]], None] | None = None,
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Nạp từng dòng vào SQLite. Không tải cả kho vào RAM. Ghi từng lô để không mất dở.

    cleaned=True: dòng đã qua clean_row và có SĐT chuẩn (từ đọc Excel), không làm sạch lại.
    """
    created = 0
    updated = 0
    unchanged = 0
    skipped = 0
    absorbed = 0
    incoming_count = 0
    kept = 0
    pending: dict[str, dict[str, Any]] = {}
    pending_key: dict[str, str] = {}
    pending_deletes: list[str] = []
    deleted: set[str] = set()
    preview: list[dict[str, Any]] = []
    work: list[dict[str, Any]] = []
    flush_every = max(50, int(flush_every))

    def flush(conn: Any) -> None:
        if not pending and not pending_deletes:
            return
        db.write_customers(conn, list(pending.values()), pending_deletes)
        conn.commit()
        pending.clear()
        pending_key.clear()
        pending_deletes.clear()
        deleted.clear()

    def apply_row(existing: list[dict[str, Any]], row: dict[str, Any], key: str) -> None:
        nonlocal created, updated, unchanged, absorbed
        phone = str(row.get("phone") or "")
        merged, extra_ids, kind = merge_existing_with_incoming(existing, row, now, incoming_clean=True)
        for extra_id in extra_ids:
            pending.pop(extra_id, None)
            pending_deletes.append(extra_id)
            deleted.add(extra_id)
            absorbed += 1
        if kind != "unchanged" or merged["id"] not in pending:
            pending[merged["id"]] = merged
        pending_key[key] = merged["id"]
        merged_phone = str(merged.get("phone") or "")
        if merged_phone and merged_phone != phone:
            pending_key[db.phone_key(merged_phone) or merged_phone] = merged["id"]
        if kind == "created":
            created += 1
        elif kind == "updated":
            updated += 1
        else:
            unchanged += 1
        if merged.get("write") and len(preview) < 200:
            preview.append(merged)

    def report() -> None:
        if progress is not None:
            progress(
                {
                    "incoming": incoming_count,
                    "created": created,
                    "updated": updated,
                    "unchanged": unchanged,
                    "skipped": skipped,
                }
            )

    def process_work(conn: Any) -> None:
        if not work:
            return
        loaded = db.customers_matching_phones(conn, [str(row.get("phone") or "") for row in work])
        for row in work:
            phone = str(row.get("phone") or "")
            key = db.phone_key(phone) or phone
            pending_id = pending_key.get(key) or ""
            if pending_id and pending_id in pending:
                existing = [pending[pending_id]]
            else:
                existing = [
                    pending.get(str(item.get("id") or ""), item)
                    for item in (loaded.get(phone) or [])
                    if str(item.get("id") or "") not in deleted
                ]
            apply_row(existing, row, key)
        work.clear()
        flush(conn)
        report()

    db.init_db(db_path)
    conn = db.connect(db_path)
    try:
        db.apply_heavy_pragmas(conn)
        for raw in incoming:
            incoming_count += 1
            if cleaned:
                row = raw
                if not row.get("phone"):
                    skipped += 1
                    continue
            else:
                row = clean_row(raw)
                if not has_phone(row):
                    skipped += 1
                    continue
            repaired, changed = repair_customer_row(row)
            if changed:
                row = clean_row(repaired)
                if not has_phone(row):
                    skipped += 1
                    continue
            if changed or not cleaned:
                phone = extract_phone(row.get("phone") or "") or clean_phone(row.get("phone") or "")
                if not phone or is_facebook_id_digits(phone):
                    skipped += 1
                    continue
                row["phone"] = phone
            kept += 1
            work.append(row)
            if len(work) >= flush_every:
                process_work(conn)
        process_work(conn)
        report()
        total = int(conn.execute("SELECT COUNT(*) AS n FROM customers").fetchone()["n"])
    finally:
        conn.close()
    return (
        {
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "skipped": skipped,
            "absorbed": absorbed,
            "incoming": incoming_count,
            "kept": kept,
            "total": total,
            "removed": absorbed,
        },
        preview,
    )


def public_customer(row: dict[str, Any]) -> dict[str, str]:
    return {
        "id": str(row.get("id") or ""),
        "name": str(row.get("name") or ""),
        "phone": str(row.get("phone") or ""),
        "address": str(row.get("address") or ""),
        "adminAddress": str(row.get("adminAddress") or ""),
        "orderContent": str(row.get("orderContent") or ""),
        "codAmount": str(row.get("codAmount") or ""),
        "facebookUid": str(row.get("facebookUid") or ""),
        "tiktokId": str(row.get("tiktokId") or ""),
        "createdAt": str(row.get("createdAt") or ""),
        "updatedAt": str(row.get("updatedAt") or ""),
    }


MAX_LOOKUP = 1_000_000
LOOKUP_BATCH = 20_000


def _phones_on_lookup_line(line: str) -> list[str]:
    """Mọi số trên một dòng danh sách, giữ thứ tự. «0901… - 0912…» là hai số của một khách."""
    stripped = collapse(line)
    if not stripped or stripped.startswith("#"):
        return []
    found: list[str] = []
    whole = extract_phone(stripped)
    if whole:
        found.append(whole)
    if not stripped.isdigit():
        for phone in phones_in_text(stripped):
            if phone not in found:
                found.append(phone)
    return found


LOOKUP_LINE_MARK = "\x00"


def is_lookup_line_mark(phone: str) -> bool:
    return phone.startswith(LOOKUP_LINE_MARK)


def real_lookup_phones(group: list[str]) -> list[str]:
    """Số thật trong một dòng. Dòng trống hoặc không phải số chỉ mang nhãn, không đem đi tra."""
    return [phone for phone in group if phone and not is_lookup_line_mark(phone)]


def phone_groups_from_text(text: str, limit: int = MAX_LOOKUP) -> tuple[list[list[str]], dict[str, int]]:
    """Mỗi dòng ô dán là một dòng kết quả, kể cả dòng trống và dòng không phải số.

    Dòng có hai số thì hai số nằm cùng một nhóm. Số lặp lại ở dòng sau vẫn giữ dòng đó.
    """
    groups: list[list[str]] = []
    seen: set[str] = set()
    raw = 0
    invalid = 0
    duplicate = 0
    truncated = False
    kept = 0
    for line in str(text or "").replace("\ufeff", "").splitlines():
        if len(groups) >= limit:
            truncated = True
            break
        raw += 1
        stripped = collapse(line)
        found = _phones_on_lookup_line(line) if stripped and not stripped.startswith("#") else []
        if not found:
            invalid += 1
            groups.append([LOOKUP_LINE_MARK + stripped])
            continue
        group: list[str] = []
        for phone in found:
            key = db.phone_key(phone) or phone
            if key in seen:
                duplicate += 1
            else:
                seen.add(key)
            group.append(phone)
            kept += 1
        groups.append(group)
    return groups, {
        "raw": raw,
        "unique": kept,
        "invalid": invalid,
        "duplicate": duplicate,
        "truncated": int(truncated),
    }


def phones_from_text(text: str, limit: int = MAX_LOOKUP) -> tuple[list[str], dict[str, int]]:
    """Lấy số điện thoại theo thứ tự từng dòng. Dòng không có số không thêm số."""
    groups, parsed = phone_groups_from_text(text, limit)
    return [phone for group in groups for phone in real_lookup_phones(group)], parsed


def _uids_on_lookup_line(line: str) -> list[str]:
    """Mọi UID trên một dòng danh sách, giữ thứ tự. Hai UID trên một dòng là một khách."""
    stripped = collapse(line)
    if not stripped or stripped.startswith("#"):
        return []
    found: list[str] = []
    whole = extract_facebook_uid(stripped)
    if whole:
        found.append(whole)
    if not stripped.isdigit() and not expand_scientific(stripped).isdigit():
        for uid in facebook_uids_in_text(stripped):
            if uid not in found:
                found.append(uid)
    return found


def uid_groups_from_text(text: str, limit: int = MAX_LOOKUP) -> tuple[list[list[str]], dict[str, int]]:
    """Mỗi dòng ô dán là một dòng kết quả UID, kể cả dòng trống và dòng không phải UID."""
    groups: list[list[str]] = []
    seen: set[str] = set()
    raw = 0
    invalid = 0
    duplicate = 0
    truncated = False
    kept = 0
    for line in str(text or "").replace("\ufeff", "").splitlines():
        if len(groups) >= limit:
            truncated = True
            break
        raw += 1
        stripped = collapse(line)
        found = _uids_on_lookup_line(line) if stripped and not stripped.startswith("#") else []
        if not found:
            invalid += 1
            groups.append([LOOKUP_LINE_MARK + stripped])
            continue
        group: list[str] = []
        for uid in found:
            key = facebook_key(uid) or uid
            if key in seen:
                duplicate += 1
            else:
                seen.add(key)
            group.append(uid)
            kept += 1
        groups.append(group)
    return groups, {
        "raw": raw,
        "unique": kept,
        "invalid": invalid,
        "duplicate": duplicate,
        "truncated": int(truncated),
    }


def _tiktoks_on_lookup_line(line: str) -> list[str]:
    """Mọi ID TikTok trên một dòng danh sách. Hai ID trên một dòng là một khách."""
    stripped = collapse(line)
    if not stripped or stripped.startswith("#"):
        return []
    return tiktok_ids_in_text(stripped)


def tiktok_groups_from_text(text: str, limit: int = MAX_LOOKUP) -> tuple[list[list[str]], dict[str, int]]:
    """Mỗi dòng ô dán là một dòng kết quả ID TikTok, kể cả dòng trống và dòng không phải ID."""
    groups: list[list[str]] = []
    seen: set[str] = set()
    raw = 0
    invalid = 0
    duplicate = 0
    truncated = False
    kept = 0
    for line in str(text or "").replace("\ufeff", "").splitlines():
        if len(groups) >= limit:
            truncated = True
            break
        raw += 1
        stripped = collapse(line)
        found = _tiktoks_on_lookup_line(line) if stripped and not stripped.startswith("#") else []
        if not found:
            invalid += 1
            groups.append([LOOKUP_LINE_MARK + stripped])
            continue
        group: list[str] = []
        for tiktok_id in found:
            key = tiktok_key(tiktok_id) or tiktok_id.casefold()
            if key in seen:
                duplicate += 1
            else:
                seen.add(key)
            group.append(tiktok_id)
            kept += 1
        groups.append(group)
    return groups, {
        "raw": raw,
        "unique": kept,
        "invalid": invalid,
        "duplicate": duplicate,
        "truncated": int(truncated),
    }


def has_lookup_address(customer: dict[str, Any] | None) -> bool:
    """Có kết quả khi còn địa chỉ hoặc địa chỉ hành chính đã lưu."""
    if not customer:
        return False
    return bool(str(customer.get("address") or "").strip() or str(customer.get("adminAddress") or "").strip())


def lookup_by_phones(
    stored: list[dict[str, Any]],
    phones: list[str],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Đối chiếu list số với kho. Giữ đúng thứ tự số người dùng đưa vào."""
    index: dict[str, list[dict[str, str]]] = {}
    for row in stored:
        public = public_customer(row)
        keys = phone_lookup_keys(row.get("phone") or "")
        if not keys:
            continue
        for key in keys:
            bucket = index.setdefault(key, [])
            if any(item.get("id") == public["id"] for item in bucket):
                continue
            bucket.append(public)
    items: list[dict[str, Any]] = []
    found = 0
    missing = 0
    for phone in phones:
        matches: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for key in phone_lookup_keys(phone) or [phone]:
            for customer in index.get(key) or []:
                customer_id = str(customer.get("id") or "")
                if customer_id in seen_ids:
                    continue
                seen_ids.add(customer_id)
                matches.append(customer)
        ready = [customer for customer in matches if has_lookup_address(customer)]
        if not ready:
            missing += 1
            continue
        found += 1
        for customer in ready:
            items.append({"query": phone, "found": True, "customer": customer})
    return items, {
        "queried": len(phones),
        "found": found,
        "missing": missing,
        "hits": found,
    }


def _lookup_batches(
    db_path: Any,
    phones: list[str],
    batch: int,
    by: str = "phone",
) -> Iterator[tuple[list[dict[str, Any]], dict[str, int]]]:
    with db.lookup_connection(db_path) as conn:
        for start in range(0, len(phones), batch):
            chunk = phones[start : start + batch]
            if by == "facebookUid":
                found = db.customers_matching_uids(conn, chunk)
                conn.commit()
                yield lookup_by_uid_map(found, chunk)
                continue
            if by == "tiktokId":
                found = db.customers_matching_tiktoks(conn, chunk)
                conn.commit()
                yield lookup_by_uid_map(found, chunk)
                continue
            found = db.customers_matching_phones(conn, chunk)
            conn.commit()
            yield lookup_by_phone_map(found, chunk)


def lookup_phones(
    db_path: Any,
    phones: list[str],
    keep: int = 2000,
    batch: int = LOOKUP_BATCH,
    progress: Callable[[dict[str, int]], None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Tra cứu theo lô: không giữ cả triệu dòng kết quả trong RAM, chỉ giữ `keep` dòng đầu để hiện."""
    shown: list[dict[str, Any]] = []
    found = 0
    missing = 0
    done = 0
    rows = 0
    for items, stats in _lookup_batches(db_path, phones, batch):
        found += stats["found"]
        missing += stats["missing"]
        done += stats["queried"]
        rows += len(items)
        if len(shown) < keep:
            shown.extend(items[: keep - len(shown)])
        if progress is not None:
            progress({"matched": done, "total": len(phones), "found": found})
    return shown, {"queried": len(phones), "found": found, "missing": missing, "hits": found, "rows": rows}


def iter_lookup_items(db_path: Any, phones: list[str], batch: int = LOOKUP_BATCH) -> Iterator[dict[str, Any]]:
    """Từng dòng kết quả tra cứu theo đúng thứ tự số, đọc kho theo lô — dùng để ghi Excel."""
    for items, _stats in _lookup_batches(db_path, phones, batch):
        yield from items


def lookup_contact_text(customer: dict[str, Any]) -> str:
    """Địa chỉ rồi địa chỉ hành chính, mỗi phần cách nhau bởi dấu gạch."""
    chunks: list[str] = []
    for field in ("address", "adminAddress"):
        raw = str(customer.get(field) or "").replace("\r\n", "\n").replace("\r", "\n")
        for part in raw.split("\n"):
            piece = " ".join(part.split()).replace("\t", " ")
            if piece and piece not in chunks:
                chunks.append(piece)
    return " | ".join(chunks)


def _lookup_field_lines(customer: dict[str, Any], field: str) -> str:
    raw = str(customer.get(field) or "").replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for part in raw.split("\n"):
        piece = " ".join(part.split()).replace("\t", " ")
        if piece and piece not in lines:
            lines.append(piece)
    return "\n".join(lines)


def _unique_lookup_texts(parts: list[str]) -> list[str]:
    seen: list[str] = []
    for part in parts:
        if part and part not in seen:
            seen.append(part)
    return seen


def _phones_on_one_line(parts: list[str]) -> str:
    phones = _unique_lookup_texts(parts)
    if len(phones) <= 1:
        return phones[0] if phones else ""
    return " - ".join(phones)


def _stack_choice_lines(parts: list[str]) -> str:
    if not parts:
        return ""
    if len(parts) == 1:
        return parts[0]
    if not any(part.strip() for part in parts):
        return ""
    return "\n".join(parts)


def _one_choice_line(text: str) -> str:
    """Một số một dòng. Địa chỉ nhiều dòng của cùng một số gộp bằng gạch đứng để các số còn thẳng hàng."""
    parts = [part.strip() for part in str(text or "").split("\n")]
    kept = [part for part in parts if part]
    if not kept:
        return ""
    if len(kept) == 1:
        return kept[0]
    return " | ".join(kept)


def _lookup_slots(phones: list[str], by_phone: dict[str, list[dict[str, Any]]]) -> list[dict[str, str]]:
    """Mỗi khách khớp một số là một lựa chọn. Số không có địa chỉ vẫn có một lựa chọn dấu chấm."""
    slots: list[dict[str, str]] = []
    for phone in phones:
        ready = [
            item
            for item in by_phone.get(phone) or []
            if item.get("found") and has_lookup_address(item.get("customer") or {})
        ]
        if not ready:
            slots.append(
                {
                    "query": phone,
                    "phone": phone,
                    "street": ".",
                    "admin": "",
                    "contact": ".",
                    "name": "",
                    "order": "",
                    "cod": "",
                    "facebook": "",
                    "tiktok": "",
                    "id": "",
                    "created": "",
                    "updated": "",
                }
            )
            continue
        seen: set[tuple[str, ...]] = set()
        for item in ready:
            customer = item.get("customer") or {}
            street = _lookup_field_lines(customer, "address")
            admin = _lookup_field_lines(customer, "adminAddress")
            contact = lookup_contact_text(customer) or "."
            name = _lookup_field_lines(customer, "name")
            order = _lookup_field_lines(customer, "orderContent")
            cod = _lookup_field_lines(customer, "codAmount")
            facebook = _lookup_field_lines(customer, "facebookUid")
            tiktok = _lookup_field_lines(customer, "tiktokId")
            stored = _lookup_field_lines(customer, "phone") or phone
            identity = (street, admin, contact, name, order, cod, facebook, tiktok, stored)
            if identity in seen:
                continue
            seen.add(identity)
            slots.append(
                {
                    "query": phone,
                    "phone": stored,
                    "street": street,
                    "admin": admin,
                    "contact": contact,
                    "name": name,
                    "order": order,
                    "cod": cod,
                    "facebook": facebook,
                    "tiktok": tiktok,
                    "id": str(customer.get("id") or ""),
                    "created": str(customer.get("createdAt") or ""),
                    "updated": str(customer.get("updatedAt") or ""),
                }
            )
    return slots


def _dot_lookup_row(query: str) -> dict[str, Any]:
    return {
        "query": query,
        "found": False,
        "resultAddress": ".",
        "customer": {
            "id": "",
            "name": "",
            "phone": query,
            "address": ".",
            "adminAddress": "",
            "orderContent": "",
            "codAmount": "",
            "facebookUid": "",
            "tiktokId": "",
            "createdAt": "",
            "updatedAt": "",
        },
    }


def combine_phone_group(phones: list[str], by_phone: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Một dòng danh sách ra một dòng kết quả.

    Cả dòng không có địa chỉ thì ô địa chỉ là một dấu chấm. Hai số đều có
    địa chỉ thì cùng một ô, mỗi địa chỉ một dòng, kể cả khi chữ giống nhau.
    Một số không có địa chỉ thì chỉ giữ địa chỉ của số còn lại.
    """
    labels = [phone[1:] for phone in phones if is_lookup_line_mark(phone)]
    real = real_lookup_phones(phones)
    if not real:
        return _dot_lookup_row(labels[0] if labels else "")
    slots = _lookup_slots(real, by_phone)
    chosen = [slot for slot in slots if slot["contact"] != "."]
    if not chosen:
        return _dot_lookup_row(_phones_on_one_line(real))
    several = len(chosen) > 1

    def line(text: str) -> str:
        return _one_choice_line(text) if several else text

    def down(field: str) -> str:
        return _stack_choice_lines([line(slot[field]) for slot in chosen])

    query = down("query")
    stored_phone = down("phone")
    address = _stack_choice_lines([line(slot["street"] or slot["admin"]) for slot in chosen])
    first = chosen[0]
    customer = {
        "id": first["id"],
        "name": down("name"),
        "phone": stored_phone or query,
        "address": address,
        "adminAddress": down("admin"),
        "orderContent": down("order"),
        "codAmount": down("cod"),
        "facebookUid": down("facebook"),
        "tiktokId": down("tiktok"),
        "createdAt": first["created"],
        "updatedAt": first["updated"],
    }
    return {
        "query": query,
        "found": True,
        "resultAddress": down("contact") or ".",
        "customer": customer,
    }


def _index_lookup_items(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_phone: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_phone.setdefault(str(item.get("query") or ""), []).append(item)
    return by_phone


def _grouped_from_batches(
    db_path: Any,
    groups: list[list[str]],
    batch: int,
    by: str = "phone",
) -> Iterator[tuple[list[dict[str, Any]], dict[str, int]]]:
    """Đọc kho theo lô nhóm. Mỗi lần trả các dòng kết quả của lô đó."""
    group_batch = max(1, batch)
    for start in range(0, len(groups), group_batch):
        chunk = groups[start : start + group_batch]
        flat = [phone for group in chunk for phone in real_lookup_phones(group)]
        by_phone: dict[str, list[dict[str, Any]]] = {}
        found = 0
        missing = 0
        for items, stats in _lookup_batches(db_path, flat, batch, by=by):
            found += stats["found"]
            missing += stats["missing"]
            for query, bucket in _index_lookup_items(items).items():
                by_phone.setdefault(query, []).extend(bucket)
        if by == "facebookUid":
            combine = combine_uid_group
        elif by == "tiktokId":
            combine = combine_tiktok_group
        else:
            combine = combine_phone_group
        rows = [combine(group, by_phone) for group in chunk]
        yield rows, {"found": found, "missing": missing, "queried": len(flat)}


def lookup_phone_groups(
    db_path: Any,
    groups: list[list[str]],
    keep: int = 2000,
    batch: int = LOOKUP_BATCH,
    progress: Callable[[dict[str, int]], None] | None = None,
    by: str = "phone",
    offset: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Tra cứu theo dòng danh sách. Số không có địa chỉ vẫn có một dòng, ô địa chỉ là dấu chấm."""
    shown: list[dict[str, Any]] = []
    found = 0
    missing = 0
    queried = 0
    rows = 0
    pending_skip = max(0, int(offset))
    flat_total = sum(len(real_lookup_phones(group)) for group in groups)
    for chunk_rows, stats in _grouped_from_batches(db_path, groups, batch, by=by):
        found += stats["found"]
        missing += stats["missing"]
        queried += stats["queried"]
        rows += len(chunk_rows)
        if pending_skip:
            if pending_skip >= len(chunk_rows):
                pending_skip -= len(chunk_rows)
                continue
            chunk_rows = chunk_rows[pending_skip:]
            pending_skip = 0
        if len(shown) < keep:
            shown.extend(chunk_rows[: keep - len(shown)])
        if progress is not None:
            progress({"matched": queried, "total": flat_total, "found": found})
    return shown, {
        "queried": queried,
        "found": found,
        "missing": missing,
        "hits": found,
        "rows": rows,
    }


def uid_copy_cells(group: list[str], by_uid: dict[str, list[dict[str, Any]]]) -> tuple[str, str, str]:
    """Một dòng UID ra một dòng: số điện thoại, UID Facebook, địa chỉ. Ô thiếu là dấu chấm."""
    labels = [item[1:] for item in group if is_lookup_line_mark(item)]
    real = real_lookup_phones(group)
    query = "\n".join(real) if real else (labels[0] if labels else "")
    if not real:
        return ".", query or ".", "."
    phones: list[str] = []
    addresses: list[str] = []
    for uid in real:
        for row in by_uid.get(uid) or []:
            public = public_customer(row)
            phone = phones_without_matching_uids(
                str(public.get("phone") or ""),
                str(public.get("facebookUid") or ""),
            )
            phone = phones_without_matching_uids(phone, uid)
            if phone and phone not in phones:
                phones.append(phone)
            contact = lookup_contact_text(public)
            if contact and contact not in addresses:
                addresses.append(contact)
    return (
        "\n".join(phones) if phones else ".",
        query or ".",
        "\n".join(addresses) if addresses else ".",
    )


def combine_uid_group(group: list[str], by_uid: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Một dòng UID ra một dòng kết quả. Không có số hoặc địa chỉ thì ô đó là dấu chấm."""
    bag: dict[str, list[dict[str, Any]]] = {}
    first: dict[str, Any] | None = None
    for uid in real_lookup_phones(group):
        for item in by_uid.get(uid) or []:
            customer = item.get("customer") or item
            if not isinstance(customer, dict):
                continue
            bag.setdefault(uid, []).append(customer)
            if first is None:
                first = customer
    phone, uid_cell, address = uid_copy_cells(group, bag)
    base = first or {}
    found = address != "."
    return {
        "query": uid_cell,
        "found": found,
        "resultAddress": address,
        "customer": {
            "id": str(base.get("id") or ""),
            "name": str(base.get("name") or ""),
            "phone": phone,
            "address": address,
            "adminAddress": str(base.get("adminAddress") or "") if found else "",
            "orderContent": str(base.get("orderContent") or "") if found else "",
            "codAmount": str(base.get("codAmount") or "") if found else "",
            "facebookUid": uid_cell,
            "tiktokId": str(base.get("tiktokId") or "") if found else "",
            "createdAt": str(base.get("createdAt") or ""),
            "updatedAt": str(base.get("updatedAt") or ""),
        },
    }


def tiktok_copy_cells(group: list[str], by_tiktok: dict[str, list[dict[str, Any]]]) -> tuple[str, str, str]:
    """Một dòng ID TikTok ra một dòng: số điện thoại, ID TikTok, địa chỉ. Ô thiếu là dấu chấm."""
    labels = [item[1:] for item in group if is_lookup_line_mark(item)]
    real = real_lookup_phones(group)
    query = "\n".join(real) if real else (labels[0] if labels else "")
    if not real:
        return ".", query or ".", "."
    phones: list[str] = []
    addresses: list[str] = []
    for tiktok_id in real:
        for row in by_tiktok.get(tiktok_id) or []:
            public = public_customer(row)
            phone = phones_without_matching_uids(
                str(public.get("phone") or ""),
                str(public.get("facebookUid") or ""),
            )
            phone = phones_without_matching_uids(phone, tiktok_id)
            if phone and phone not in phones:
                phones.append(phone)
            contact = lookup_contact_text(public)
            if contact and contact not in addresses:
                addresses.append(contact)
    return (
        "\n".join(phones) if phones else ".",
        query or ".",
        "\n".join(addresses) if addresses else ".",
    )


def combine_tiktok_group(group: list[str], by_tiktok: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Một dòng ID TikTok ra một dòng kết quả. Không có số hoặc địa chỉ thì ô đó là dấu chấm."""
    bag: dict[str, list[dict[str, Any]]] = {}
    first: dict[str, Any] | None = None
    for tiktok_id in real_lookup_phones(group):
        for item in by_tiktok.get(tiktok_id) or []:
            customer = item.get("customer") or item
            if not isinstance(customer, dict):
                continue
            bag.setdefault(tiktok_id, []).append(customer)
            if first is None:
                first = customer
    phone, tiktok_cell, address = tiktok_copy_cells(group, bag)
    base = first or {}
    found = address != "."
    return {
        "query": tiktok_cell,
        "found": found,
        "resultAddress": address,
        "customer": {
            "id": str(base.get("id") or ""),
            "name": str(base.get("name") or ""),
            "phone": phone,
            "address": address,
            "adminAddress": str(base.get("adminAddress") or "") if found else "",
            "orderContent": str(base.get("orderContent") or "") if found else "",
            "codAmount": str(base.get("codAmount") or "") if found else "",
            "facebookUid": str(base.get("facebookUid") or "") if found else "",
            "tiktokId": tiktok_cell,
            "createdAt": str(base.get("createdAt") or ""),
            "updatedAt": str(base.get("updatedAt") or ""),
        },
    }


def iter_tiktok_copy_rows(
    db_path: Any,
    groups: list[list[str]],
    batch: int = LOOKUP_BATCH,
) -> Iterator[tuple[str, str, str]]:
    """Đủ một dòng kết quả cho mỗi dòng ID TikTok, kể cả dòng không có số hoặc địa chỉ."""
    group_batch = max(1, batch)
    for start in range(0, len(groups), group_batch):
        chunk = groups[start : start + group_batch]
        flat = [tiktok_id for group in chunk for tiktok_id in real_lookup_phones(group)]
        by_tiktok: dict[str, list[dict[str, Any]]] = {}
        if flat:
            with db.lookup_connection(db_path) as conn:
                by_tiktok = db.customers_matching_tiktoks(conn, flat)
                conn.commit()
        for group in chunk:
            yield tiktok_copy_cells(group, by_tiktok)


def iter_uid_copy_rows(
    db_path: Any,
    groups: list[list[str]],
    batch: int = LOOKUP_BATCH,
) -> Iterator[tuple[str, str, str]]:
    """Đủ một dòng kết quả cho mỗi dòng UID, kể cả dòng không có số hoặc địa chỉ."""
    group_batch = max(1, batch)
    for start in range(0, len(groups), group_batch):
        chunk = groups[start : start + group_batch]
        flat = [uid for group in chunk for uid in real_lookup_phones(group)]
        by_uid: dict[str, list[dict[str, Any]]] = {}
        if flat:
            with db.lookup_connection(db_path) as conn:
                by_uid = db.customers_matching_uids(conn, flat)
                conn.commit()
        for group in chunk:
            yield uid_copy_cells(group, by_uid)


def iter_lookup_groups(
    db_path: Any,
    groups: list[list[str]],
    batch: int = LOOKUP_BATCH,
    by: str = "phone",
) -> Iterator[dict[str, Any]]:
    """Từng dòng kết quả theo đúng thứ tự dòng danh sách, kể cả số không có địa chỉ."""
    for chunk_rows, _stats in _grouped_from_batches(db_path, groups, batch, by=by):
        yield from chunk_rows


def lookup_by_phone_map(
    by_phone: dict[str, list[dict[str, Any]]],
    phones: list[str],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Ghép kết quả tra cứu đã lấy từ SQLite, không lập chỉ mục lại."""
    items: list[dict[str, Any]] = []
    found = 0
    missing = 0
    for phone in phones:
        matches = by_phone.get(phone) or []
        seen_ids: set[str] = set()
        ready: list[dict[str, str]] = []
        for row in matches:
            public = public_customer(row)
            customer_id = str(public.get("id") or "")
            if customer_id and customer_id in seen_ids:
                continue
            if customer_id:
                seen_ids.add(customer_id)
            if has_lookup_address(public):
                ready.append(public)
        if not ready:
            missing += 1
            continue
        found += 1
        for public in ready:
            items.append({"query": phone, "found": True, "customer": public})
    return items, {
        "queried": len(phones),
        "found": found,
        "missing": missing,
        "hits": found,
    }


def lookup_by_uid_map(
    by_uid: dict[str, list[dict[str, Any]]],
    uids: list[str],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Ghép kết quả tra cứu UID đã lấy từ SQLite, không lập chỉ mục lại."""
    items: list[dict[str, Any]] = []
    found = 0
    missing = 0
    for uid in uids:
        matches = by_uid.get(uid) or []
        seen_ids: set[str] = set()
        ready: list[dict[str, str]] = []
        without_address: list[dict[str, str]] = []
        for row in matches:
            public = public_customer(row)
            customer_id = str(public.get("id") or "")
            if customer_id and customer_id in seen_ids:
                continue
            if customer_id:
                seen_ids.add(customer_id)
            if has_lookup_address(public):
                ready.append(public)
            else:
                without_address.append(public)
        if ready:
            found += 1
            for public in ready:
                items.append({"query": uid, "found": True, "customer": public})
        else:
            missing += 1
        for public in without_address:
            items.append({"query": uid, "found": False, "customer": public})
    return items, {
        "queried": len(uids),
        "found": found,
        "missing": missing,
        "hits": found,
    }


_GENDER_KEYS = frozenset(
    {
        "female",
        "male",
        "femelelle",
        "femelele",
        "femelle",
        "femele",
        "gioi tinh",
        "nu",
    }
)
_DATE_LINE = re.compile(r"^\d{1,2}[/.\-]\d{1,2}(?:[/.\-]\d{2,4})?$")
_FB_HOST = re.compile(r"(?i)(?:facebook\.com|fb\.com|fb\.me)")
_MAYBE_DUMP = re.compile(
    r"(?i)facebook\.com|fb\.com|fb\.me|male|f.{1,2}mel|n[uúùủũụưứừửữự]|gi.{1,3}i[\W_]*t.{1,3}nh"
)
_LETTER_OR_MARK = re.compile(r"[^\W\d_]", re.UNICODE)


def is_gender_value(value: str) -> bool:
    return fold_vietnamese(value) in _GENDER_KEYS


def _is_date_line(value: str) -> bool:
    return bool(_DATE_LINE.fullmatch(collapse(value)))


def _is_uid_digits(value: str) -> bool:
    return is_facebook_id_digits(value)


def _is_name_line(value: str) -> bool:
    text = collapse(value)
    if not text or is_gender_value(text) or _is_date_line(text) or _FB_HOST.search(text):
        return False
    if clean_phone(text) or _is_uid_digits(text) or any(character.isdigit() for character in text):
        return False
    if has_vietnam_place(text) or has_address_keyword(text):
        return False
    words = fold_vietnamese(text).split()
    return bool(1 <= len(words) <= 7 and _LETTER_OR_MARK.search(text))


def _is_address_line(value: str) -> bool:
    text = collapse(value)
    if not text or is_gender_value(text) or _is_date_line(text) or _FB_HOST.search(text):
        return False
    if clean_phone(text) or _is_uid_digits(text):
        return False
    return has_vietnam_place(text) or has_address_keyword(text)


def _is_facebook_dump(name: str, lines: list[str]) -> bool:
    if is_gender_value(name):
        return True
    return any(is_gender_value(line) or _FB_HOST.search(line) for line in lines)


_DUMP_URL = re.compile(r"https?://\S+|(?:facebook\.com|fb\.com|fb\.me)/\S*", re.I)
_DUMP_GENDER = re.compile(
    r"(?i)\b(?:female|male|femelelle|femelele|femelle|femele)\b"
)
_DUMP_DATE = re.compile(r"\b\d{1,2}[/.\-]\d{1,2}(?:[/.\-]\d{2,4})?\b")
_DUMP_DIGITS = re.compile(r"\b\d{5,20}\b")


def _dump_lines(address: str) -> list[str]:
    text = str(address or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _DUMP_URL.sub(lambda match: f"\n{match.group(0)}\n", text)
    text = _DUMP_GENDER.sub(lambda match: f"\n{match.group(0)}\n", text)
    text = _DUMP_DATE.sub(lambda match: f"\n{match.group(0)}\n", text)
    text = _DUMP_DIGITS.sub(lambda match: f"\n{match.group(0)}\n", text)
    return split_address_lines(text)


def _may_be_facebook_dump(name: str, address: str) -> bool:
    """Điều kiện cần để là dữ liệu dán từ Facebook; sai thì bỏ qua bước tách dòng tốn thời gian."""
    if len(name) <= 12 and is_gender_value(name):
        return True
    return bool(address) and _MAYBE_DUMP.search(address) is not None


def repair_customer_row(row: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Đưa tên, SĐT, UID Facebook ra đúng cột; bỏ giới tính/ngày/link khỏi địa chỉ."""
    if not _may_be_facebook_dump(str(row.get("name") or ""), str(row.get("address") or "")):
        return row, False
    current = {field: str(row.get(field) or "") for field in FIELDS}
    lines = _dump_lines(current["address"])
    if not _is_facebook_dump(current["name"], lines):
        return row, False
    found_name = ""
    found_phone = extract_phone(current["phone"]) or clean_phone(current["phone"])
    if is_facebook_id_digits(found_phone):
        found_phone = ""
    found_uid = clean_facebook_uid(current["facebookUid"])
    kept_address: list[str] = []
    past_gender = False
    for line in lines:
        if is_gender_value(line):
            past_gender = True
            continue
        if _is_date_line(line):
            continue
        if _FB_HOST.search(line):
            uid = clean_facebook_uid(line)
            if uid and not found_uid:
                found_uid = uid
            continue
        phone = extract_phone(line) or clean_phone(line)
        if phone and not is_facebook_id_digits(phone) and not is_facebook_id_digits(line):
            if not found_phone:
                found_phone = phone
            continue
        if _is_uid_digits(line):
            if not found_uid:
                found_uid = line
            continue
        if not past_gender and _is_name_line(line):
            if not found_name:
                found_name = clean_name(line)
            continue
        if _is_address_line(line) or past_gender:
            kept_address.append(line)
            continue
        if _is_name_line(line):
            continue
        kept_address.append(line)
    name = current["name"]
    if is_gender_value(name) or not collapse(name):
        name = found_name
    if is_gender_value(name):
        name = ""
    fixed = dict(row)
    fixed.update(current)
    fixed["name"] = name
    fixed["phone"] = found_phone
    fixed["address"] = join_address_lines(*kept_address)
    fixed["facebookUid"] = found_uid
    changed = any(str(fixed.get(field) or "") != current[field] for field in FIELDS)
    return fixed, changed


def repair_customer_rows(rows: list[dict[str, Any]]) -> int:
    fixed_count = 0
    for index, row in enumerate(rows):
        fixed, changed = repair_customer_row(row)
        if not changed:
            continue
        fixed["write"] = True
        rows[index] = fixed
        fixed_count += 1
    return fixed_count


def repair_stored_customers(db_path: Any) -> int:
    from control_plane import db

    rows = db.list_customers(db_path)
    fixed_count = repair_customer_rows(rows)
    dirty = [row for row in rows if row.get("write")]
    if dirty:
        db.replace_customers(db_path, dirty, [])
    return fixed_count


def clear_province_only_addresses(db_path: Any, batch: int = 20000) -> dict[str, int]:
    """Xóa địa chỉ chỉ còn tỉnh hoặc thành phố trong cột địa chỉ.

    Không xóa khách. Không đụng địa chỉ hành chính, tên, số điện thoại.
    Dòng có số nhà, đường, thôn, xã hoặc huyện được giữ. Một ô nhiều dòng
    thì chỉ bỏ dòng tỉnh/thành, các dòng kia còn nguyên.
    """
    conn = db.connect(db_path)
    seen = 0
    changed = 0
    cleared = 0
    trimmed = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        top = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM customers").fetchone()[0] or 0)
        start = 0
        size = max(1000, int(batch))
        while start < top:
            rows = conn.execute(
                "SELECT id, address FROM customers WHERE rowid > ? AND rowid <= ? AND address != ''",
                (start, start + size),
            ).fetchall()
            updates: list[tuple[str, str, str]] = []
            for row in rows:
                seen += 1
                current = str(row["address"] or "")
                stripped = strip_province_only_address(current)
                if stripped == current:
                    continue
                updates.append((stripped, str(row["id"]), current))
                if stripped:
                    trimmed += 1
                else:
                    cleared += 1
            if updates:
                before = conn.total_changes
                conn.executemany(
                    "UPDATE customers SET address=? WHERE id=? AND address=?",
                    updates,
                )
                changed += conn.total_changes - before
                db.note_address_rewrites(conn, updates)
            conn.commit()
            start += size
    finally:
        conn.close()
    return {"seen": seen, "changed": changed, "cleared": cleared, "trimmed": trimmed}


def clear_admin_or_short_addresses(
    db_path: Any,
    batch: int = 20000,
    start_rowid: int = 0,
    progress: Callable[[dict[str, int]], None] | None = None,
) -> dict[str, int]:
    """Xóa nội dung cột địa chỉ khi dòng chỉ là địa chỉ hành chính hoặc dưới 20 ký tự.

    Không xóa khách. Không đụng địa chỉ hành chính, tên, số điện thoại, hàng mua,
    COD hay thời điểm cập nhật. Số nhà, đường, ngõ, hẻm, thôn và ấp được giữ.
    """
    conn = db.connect(Path(db_path))
    seen = 0
    changed = 0
    cleared = 0
    trimmed = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        top = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM customers").fetchone()[0] or 0)
        start = max(0, int(start_rowid))
        size = max(1000, int(batch))
        while start < top:
            rows = conn.execute(
                "SELECT id, address FROM customers WHERE rowid > ? AND rowid <= ? AND address != ''",
                (start, start + size),
            ).fetchall()
            updates: list[tuple[str, str, str]] = []
            for row in rows:
                seen += 1
                current = str(row["address"] or "")
                stripped = strip_admin_or_short_address(current)
                if stripped == current:
                    continue
                updates.append((stripped, str(row["id"]), current))
                if stripped:
                    trimmed += 1
                else:
                    cleared += 1
            if updates:
                before = conn.total_changes
                conn.executemany(
                    "UPDATE customers SET address=? WHERE id=? AND address=?",
                    updates,
                )
                changed += conn.total_changes - before
                db.note_address_rewrites(conn, updates)
            conn.commit()
            start += size
            if progress is not None:
                progress(
                    {
                        "rowid": start,
                        "top": top,
                        "seen": seen,
                        "changed": changed,
                        "cleared": cleared,
                        "trimmed": trimmed,
                    }
                )
    finally:
        conn.close()
    return {"seen": seen, "changed": changed, "cleared": cleared, "trimmed": trimmed}


_VN_PHONES_READY = "vn_phones_ready"
_VN_PHONES_ROWID = "vn_phones_rowid"
_PHONE_PREFIX_READY = "phone_prefix_len_ready"
_PHONE_UID_READY = "phone_same_uid_ready"
_KEPT_PHONE_SQL = (
    "phone GLOB '0[2-9]????????' OR phone GLOB '0[12]?????????'"
)
_SHORT_ADDRESSES_READY = "addresses_min_30_ready"
_SHORT_ADDRESSES_ROWID = "short_addresses_rowid"


def clear_non_vn_phones(
    db_path: Any,
    batch: int = 20000,
    start_rowid: int = 0,
    pause: float = 0.0,
    progress: Callable[[dict[str, int]], None] | None = None,
) -> dict[str, int]:
    """Xóa khỏi cột SĐT mọi số không phải điện thoại Việt Nam.

    Không xóa khách. Số Việt Nam (di động 10 số, cố định / đầu 01x cũ 11 số)
    được giữ và chuẩn hoá. UID Facebook, số nước ngoài và số ngắn bị bỏ.
    Một ô còn nhiều số Việt Nam thì các số đó vẫn nằm cùng ô, mỗi số một dòng.
    """
    import time

    conn = db.connect(Path(db_path))
    seen = 0
    changed = 0
    cleared = 0
    trimmed = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        top = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM customers").fetchone()[0] or 0)
        start = max(0, int(start_rowid))
        if start <= 0:
            row = conn.execute("SELECT value FROM kv_meta WHERE key=?", (_VN_PHONES_ROWID,)).fetchone()
            if row is not None:
                try:
                    start = max(0, int(row["value"]))
                except (TypeError, ValueError):
                    start = 0
        size = max(1000, int(batch))
        while start < top:
            rows = conn.execute(
                "SELECT id, phone, phone_key, address FROM customers "
                "WHERE rowid > ? AND rowid <= ? AND phone != ''",
                (start, start + size),
            ).fetchall()
            updates: list[tuple[str, str, str]] = []
            old_rows: dict[str, dict[str, str]] = {}
            new_rows: dict[str, dict[str, str]] = {}
            for row in rows:
                seen += 1
                current = str(row["phone"] or "")
                kept = keep_vn_phones(current)
                key = db.phone_key(kept) if kept else ""
                old_key = str(row["phone_key"] or "")
                if kept == current and key == old_key:
                    continue
                customer_id = str(row["id"])
                updates.append((kept, key, customer_id, current))
                old_rows[customer_id] = {
                    "id": customer_id,
                    "phone": current,
                    "phone_key": old_key or db.phone_key(current),
                    "address": str(row["address"] or ""),
                }
                new_rows[customer_id] = {
                    "id": customer_id,
                    "phone": kept,
                    "phone_key": key,
                    "address": str(row["address"] or ""),
                }
                if kept:
                    trimmed += 1
                else:
                    cleared += 1
            if updates:
                before = conn.total_changes
                conn.executemany(
                    "UPDATE customers SET phone=?, phone_key=? WHERE id=? AND phone=?",
                    updates,
                )
                changed += conn.total_changes - before
                db.note_phone_rewrites(conn, old_rows, new_rows)
            start += size
            conn.execute(
                "INSERT INTO kv_meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_VN_PHONES_ROWID, str(start)),
            )
            conn.commit()
            if progress is not None:
                progress(
                    {
                        "rowid": start,
                        "top": top,
                        "seen": seen,
                        "changed": changed,
                        "cleared": cleared,
                        "trimmed": trimmed,
                    }
                )
            if pause > 0:
                time.sleep(pause)
        conn.execute(
            "INSERT INTO kv_meta(key, value) VALUES(?, '1') "
            "ON CONFLICT(key) DO UPDATE SET value='1'",
            (_VN_PHONES_READY,),
        )
        conn.execute("DELETE FROM kv_meta WHERE key=?", (_VN_PHONES_ROWID,))
        conn.commit()
    finally:
        conn.close()
    return {"seen": seen, "changed": changed, "cleared": cleared, "trimmed": trimmed}


def vn_phones_ready(db_path: Any) -> bool:
    conn = db.connect(Path(db_path))
    try:
        row = conn.execute("SELECT value FROM kv_meta WHERE key=?", (_VN_PHONES_READY,)).fetchone()
        return bool(row) and str(row["value"]) == "1"
    except Exception:
        return False
    finally:
        conn.close()


def phone_prefix_len_ready(db_path: Any) -> bool:
    conn = db.connect(Path(db_path))
    try:
        row = conn.execute("SELECT value FROM kv_meta WHERE key=?", (_PHONE_PREFIX_READY,)).fetchone()
        return bool(row) and str(row["value"]) == "1"
    except Exception:
        return False
    finally:
        conn.close()


def clear_disallowed_phones(db_path: Any) -> dict[str, int]:
    """Xóa số dài hơn 12 ký tự và số bắt đầu bằng 1 hoặc 6.

    Không xóa khách. Số đúng 10 ký tự bắt đầu bằng 0, và số 11 ký tự đầu 0,
    được giữ nguyên. Số 84 hợp lệ được đổi về dạng 10 ký tự đầu 0.
    """
    conn = db.connect(Path(db_path))
    seen = 0
    changed = 0
    cleared = 0
    trimmed = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        rows = conn.execute(
            "SELECT id, phone, phone_key, address FROM customers "
            f"WHERE phone != '' AND NOT ({_KEPT_PHONE_SQL})"
        ).fetchall()
        updates: list[tuple[str, str, str, str]] = []
        old_rows: dict[str, dict[str, str]] = {}
        new_rows: dict[str, dict[str, str]] = {}
        for row in rows:
            seen += 1
            current = str(row["phone"] or "")
            kept = keep_vn_phones(current)
            key = db.phone_key(kept) if kept else ""
            old_key = str(row["phone_key"] or "")
            if kept == current and key == old_key:
                continue
            customer_id = str(row["id"])
            updates.append((kept, key, customer_id, current))
            old_rows[customer_id] = {
                "id": customer_id,
                "phone": current,
                "phone_key": old_key or db.phone_key(current),
                "address": str(row["address"] or ""),
            }
            new_rows[customer_id] = {
                "id": customer_id,
                "phone": kept,
                "phone_key": key,
                "address": str(row["address"] or ""),
            }
            if kept:
                trimmed += 1
            else:
                cleared += 1
        if updates:
            before = conn.total_changes
            conn.executemany(
                "UPDATE customers SET phone=?, phone_key=? WHERE id=? AND phone=?",
                updates,
            )
            changed += conn.total_changes - before
            db.note_phone_rewrites(conn, old_rows, new_rows)
        conn.execute(
            "INSERT INTO kv_meta(key, value) VALUES(?, '1') "
            "ON CONFLICT(key) DO UPDATE SET value='1'",
            (_PHONE_PREFIX_READY,),
        )
        conn.commit()
    finally:
        conn.close()
    return {"seen": seen, "changed": changed, "cleared": cleared, "trimmed": trimmed}


def phone_same_uid_ready(db_path: Any) -> bool:
    conn = db.connect(Path(db_path))
    try:
        row = conn.execute("SELECT value FROM kv_meta WHERE key=?", (_PHONE_UID_READY,)).fetchone()
        return bool(row) and str(row["value"]) == "1"
    except Exception:
        return False
    finally:
        conn.close()


def clear_phones_matching_uids(db_path: Any, batch: int = 20000) -> dict[str, int]:
    """Xóa số điện thoại trùng UID Facebook trên cùng một khách. Không xóa khách."""
    conn = db.connect(Path(db_path))
    seen = 0
    changed = 0
    cleared = 0
    trimmed = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        top = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM customers").fetchone()[0] or 0)
        start = 0
        size = max(1000, int(batch))
        while start < top:
            rows = conn.execute(
                """
                SELECT id, phone, facebook_uid, phone_key, address
                FROM customers
                WHERE rowid > ? AND rowid <= ?
                  AND phone != '' AND facebook_uid != ''
                  AND (
                    trim(phone) = trim(facebook_uid)
                    OR instr(phone, char(10)) > 0
                    OR instr(facebook_uid, char(10)) > 0
                  )
                """,
                (start, start + size),
            ).fetchall()
            updates: list[tuple[str, str, str, str]] = []
            old_rows: dict[str, dict[str, str]] = {}
            new_rows: dict[str, dict[str, str]] = {}
            for row in rows:
                seen += 1
                current = str(row["phone"] or "")
                kept = phones_without_matching_uids(current, str(row["facebook_uid"] or ""))
                if kept == current:
                    continue
                key = db.phone_key(kept) if kept else ""
                old_key = str(row["phone_key"] or "")
                customer_id = str(row["id"])
                updates.append((kept, key, customer_id, current))
                old_rows[customer_id] = {
                    "id": customer_id,
                    "phone": current,
                    "phone_key": old_key or db.phone_key(current),
                    "address": str(row["address"] or ""),
                }
                new_rows[customer_id] = {
                    "id": customer_id,
                    "phone": kept,
                    "phone_key": key,
                    "address": str(row["address"] or ""),
                }
                if kept:
                    trimmed += 1
                else:
                    cleared += 1
            if updates:
                before = conn.total_changes
                conn.executemany(
                    "UPDATE customers SET phone=?, phone_key=? WHERE id=? AND phone=?",
                    updates,
                )
                changed += conn.total_changes - before
                db.note_phone_rewrites(conn, old_rows, new_rows)
            conn.commit()
            start += size
        conn.execute(
            "INSERT INTO kv_meta(key, value) VALUES(?, '1') "
            "ON CONFLICT(key) DO UPDATE SET value='1'",
            (_PHONE_UID_READY,),
        )
        conn.commit()
    finally:
        conn.close()
    return {"seen": seen, "changed": changed, "cleared": cleared, "trimmed": trimmed}


def clear_short_addresses(
    db_path: Any,
    batch: int = 20000,
    start_rowid: int = 0,
    pause: float = 0.0,
    progress: Callable[[dict[str, int]], None] | None = None,
) -> dict[str, int]:
    """Xóa nội dung cột địa chỉ khi cả ô dưới 30 ký tự.

    Không xóa khách. Không đụng tên, số điện thoại, địa chỉ hành chính,
    hàng mua hay COD. Địa chỉ từ 30 ký tự giữ nguyên. Chỉ số khách đủ liên hệ
    được ghi lại theo địa chỉ còn lại.
    """
    del batch, start_rowid, pause
    conn = db.connect(Path(db_path))
    seen = 0
    changed = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        before = conn.total_changes
        conn.execute(
            "UPDATE customers SET address='' WHERE address != '' AND length(address) < ?",
            (MIN_STORED_ADDRESS_CHARS,),
        )
        changed += conn.total_changes - before
        conn.commit()
        rows = conn.execute(
            """
            SELECT id, address FROM customers
            WHERE address != ''
              AND length(address) >= ?
              AND length(
                replace(replace(replace(replace(address, char(10), ''), char(13), ''), char(9), ''), ' ', '')
              ) < ?
            """,
            (MIN_STORED_ADDRESS_CHARS, MIN_STORED_ADDRESS_CHARS),
        ).fetchall()
        updates: list[tuple[str, str, str]] = []
        for row in rows:
            seen += 1
            current = str(row["address"] or "")
            if is_long_address(current):
                continue
            updates.append(("", str(row["id"]), current))
        if updates:
            before = conn.total_changes
            conn.executemany(
                "UPDATE customers SET address=? WHERE id=? AND address=?",
                updates,
            )
            changed += conn.total_changes - before
        db.recount_complete_contacts(conn)
        conn.execute(
            "INSERT INTO kv_meta(key, value) VALUES(?, '1') "
            "ON CONFLICT(key) DO UPDATE SET value='1'",
            (_SHORT_ADDRESSES_READY,),
        )
        conn.execute("DELETE FROM kv_meta WHERE key=?", (_SHORT_ADDRESSES_ROWID,))
        conn.commit()
        if progress is not None:
            progress({"seen": seen, "changed": changed})
    finally:
        conn.close()
    return {"seen": seen, "changed": changed, "cleared": changed}


def short_addresses_ready(db_path: Any) -> bool:
    conn = db.connect(Path(db_path))
    try:
        row = conn.execute("SELECT value FROM kv_meta WHERE key=?", (_SHORT_ADDRESSES_READY,)).fetchone()
        return bool(row) and str(row["value"]) == "1"
    except Exception:
        return False
    finally:
        conn.close()


def _fold_tokens(value: str) -> list[str]:
    folded = fold_vietnamese(" ".join(str(value or "").split()))
    return [token for token in folded.split() if token]


def address_is_remainder(current: str, incoming: str) -> bool:
    """Ô hiện tại chỉ còn phần đã cắt của địa chỉ gốc.

    Khớp dòng cũ theo chữ (không phân biệt hoa thường). Nếu dấu, dấu câu
    hoặc thứ tự từ lệch thì còn khớp khi mọi token đã gộp của ô hiện tại
    đều nằm trong bản gốc và bản gốc không ngắn hơn.
    """
    source = " ".join(str(incoming or "").split())
    if not source:
        return False
    leftover = split_address_lines(current)
    if not leftover:
        return True
    current_text = " ".join(str(current or "").split())
    if len(source) < len(current_text):
        return False
    folded = _line_key(source)
    if all(_line_key(line) in folded for line in leftover):
        return True
    incoming_tokens = set(_fold_tokens(source))
    current_tokens = _fold_tokens(current_text)
    if not incoming_tokens:
        return False
    if not current_tokens:
        return True
    return all(token in incoming_tokens for token in current_tokens)


def should_restore_address(current: str, incoming: str) -> bool:
    """Chỉ ghi lại địa chỉ khi bản gốc dài hơn và chứa phần còn lại, hoặc ô đang trống."""
    incoming_text = str(incoming or "")
    current_text = str(current or "")
    if not incoming_text.strip() or incoming_text == current_text:
        return False
    if not is_long_address(incoming_text) or cell_is_short_admin_only(incoming_text):
        return False
    if not current_text.strip():
        return True
    return address_is_remainder(current_text, incoming_text)


def prefer_import_address(old: str, new: str) -> str:
    """Giữ địa chỉ đầy đủ hơn từ file nạp. Bản ngắn hành chính hoặc dưới 20 ký tự thì bỏ."""
    if not new or new == old:
        return old
    if not is_long_address(new) or cell_is_short_admin_only(new):
        return old
    if not old or not is_long_address(old) or cell_is_short_admin_only(old):
        return new
    if address_is_remainder(old, new):
        return new
    if address_is_remainder(new, old):
        return old
    return append_distinct_lines(old, new)


def clear_short_admin_only_addresses(
    db_path: Any,
    batch: int = 20000,
    start_rowid: int = 0,
    progress: Callable[[dict[str, int]], None] | None = None,
) -> dict[str, int]:
    """Chỉ xóa ô địa chỉ dưới 20 ký tự và toàn ô là địa chỉ hành chính.

    Ô từ 20 ký tự trở lên giữ nguyên. Số nhà, đường, thôn, ấp ngắn vẫn giữ.
    Không đụng tên, số điện thoại, cột địa chỉ hành chính, hàng mua, COD.
    """
    conn = db.connect(Path(db_path))
    seen = 0
    changed = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        top = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM customers").fetchone()[0] or 0)
        start = max(0, int(start_rowid))
        size = max(1000, int(batch))
        while start < top:
            rows = conn.execute(
                "SELECT id, address FROM customers WHERE rowid > ? AND rowid <= ? AND address != ''",
                (start, start + size),
            ).fetchall()
            updates: list[tuple[str, str, str]] = []
            for row in rows:
                seen += 1
                current = str(row["address"] or "")
                if not cell_is_short_admin_only(current):
                    continue
                updates.append(("", str(row["id"]), current))
            if updates:
                before = conn.total_changes
                conn.executemany(
                    "UPDATE customers SET address=? WHERE id=? AND address=?",
                    updates,
                )
                changed += conn.total_changes - before
                db.note_address_rewrites(conn, updates)
            conn.commit()
            start += size
            if progress is not None:
                progress({"rowid": start, "top": top, "seen": seen, "changed": changed})
    finally:
        conn.close()
    return {"seen": seen, "changed": changed, "cleared": changed}


def restore_stored_addresses(
    db_path: Any,
    sources: Any,
    batch: int = 20000,
    start_rowid: int = 0,
    progress: Callable[[dict[str, int]], None] | None = None,
    key_field: str = "phone_key",
) -> dict[str, int]:
    """Ghi lại cột địa chỉ từ bản gốc theo khóa số điện thoại hoặc id hàng.

    sources.get(key) trả địa chỉ gốc. Không đụng tên, số điện thoại,
    địa chỉ hành chính, hàng mua, COD, thời điểm cập nhật.
    """
    if key_field not in ("phone_key", "id"):
        raise ValueError("key_field phải là phone_key hoặc id")
    lookup = sources.get if hasattr(sources, "get") else None
    if lookup is None:
        raise TypeError("sources phải có get(key)")
    conn = db.connect(Path(db_path))
    seen = 0
    changed = 0
    filled = 0
    expanded = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        top = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM customers").fetchone()[0] or 0)
        start = max(0, int(start_rowid))
        size = max(1000, int(batch))
        select = (
            "SELECT id, phone_key, address FROM customers WHERE rowid > ? AND rowid <= ?"
            if key_field == "phone_key"
            else "SELECT id, address FROM customers WHERE rowid > ? AND rowid <= ?"
        )
        while start < top:
            rows = conn.execute(select, (start, start + size)).fetchall()
            if key_field == "phone_key":
                keys = [str(row["phone_key"] or "") for row in rows if row["phone_key"]]
            else:
                keys = [str(row["id"] or "") for row in rows if row["id"]]
            found: dict[str, str] = {}
            fetch_many = getattr(sources, "get_many", None)
            if fetch_many is not None:
                found = fetch_many(keys)
            else:
                for key in keys:
                    incoming = lookup(key) or ""
                    if incoming:
                        found[key] = incoming
            updates: list[tuple[str, str, str]] = []
            for row in rows:
                seen += 1
                key = str(row[key_field] or "") if key_field == "phone_key" else str(row["id"] or "")
                incoming = found.get(key) or ""
                if not incoming:
                    continue
                current = str(row["address"] or "")
                if not should_restore_address(current, incoming):
                    continue
                updates.append((incoming, str(row["id"]), current))
                if current.strip():
                    expanded += 1
                else:
                    filled += 1
            if updates:
                before = conn.total_changes
                conn.executemany(
                    "UPDATE customers SET address=? WHERE id=? AND address=?",
                    updates,
                )
                changed += conn.total_changes - before
                db.note_address_rewrites(conn, updates)
            conn.commit()
            start += size
            if progress is not None:
                progress(
                    {
                        "rowid": start,
                        "top": top,
                        "seen": seen,
                        "changed": changed,
                        "filled": filled,
                        "expanded": expanded,
                    }
                )
    finally:
        conn.close()
    return {"seen": seen, "changed": changed, "filled": filled, "expanded": expanded}


def restore_stored_addresses_paired(
    db_path: Any,
    phone_sources: Any,
    id_sources: Any,
    batch: int = 20000,
    start_rowid: int = 0,
    progress: Callable[[dict[str, int]], None] | None = None,
) -> dict[str, int]:
    """Khôi phục một lần: lấy bản gốc theo id hàng rồi theo số điện thoại.

    Không đụng tên, số điện thoại, địa chỉ hành chính, hàng mua, COD,
    thời điểm cập nhật.
    """
    phone_get = getattr(phone_sources, "get", None)
    id_get = getattr(id_sources, "get", None)
    if phone_get is None or id_get is None:
        raise TypeError("sources phải có get(key)")
    phone_many = getattr(phone_sources, "get_many", None)
    id_many = getattr(id_sources, "get_many", None)
    conn = db.connect(Path(db_path))
    seen = 0
    changed = 0
    filled = 0
    expanded = 0
    from_id = 0
    from_phone = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        top = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM customers").fetchone()[0] or 0)
        start = max(0, int(start_rowid))
        size = max(1000, int(batch))
        while start < top:
            rows = conn.execute(
                "SELECT id, phone_key, address FROM customers WHERE rowid > ? AND rowid <= ?",
                (start, start + size),
            ).fetchall()
            ids = [str(row["id"] or "") for row in rows if row["id"]]
            keys = [str(row["phone_key"] or "") for row in rows if row["phone_key"]]
            found_ids = id_many(ids) if id_many is not None else {key: id_get(key) or "" for key in ids}
            found_phones = (
                phone_many(keys) if phone_many is not None else {key: phone_get(key) or "" for key in keys}
            )
            updates: list[tuple[str, str, str]] = []
            for row in rows:
                seen += 1
                current = str(row["address"] or "")
                incoming_id = found_ids.get(str(row["id"] or "")) or ""
                incoming_phone = found_phones.get(str(row["phone_key"] or "")) or ""
                chosen = current
                used_id = False
                used_phone = False
                if should_restore_address(current, incoming_id):
                    chosen = prefer_import_address(chosen, incoming_id)
                    used_id = chosen != current
                if should_restore_address(current, incoming_phone) or should_restore_address(
                    chosen, incoming_phone
                ):
                    before = chosen
                    chosen = prefer_import_address(chosen, incoming_phone)
                    used_phone = chosen != before
                if chosen == current or not should_restore_address(current, chosen):
                    continue
                updates.append((chosen, str(row["id"]), current))
                if current.strip():
                    expanded += 1
                else:
                    filled += 1
                if used_id:
                    from_id += 1
                if used_phone:
                    from_phone += 1
            if updates:
                before = conn.total_changes
                conn.executemany(
                    "UPDATE customers SET address=? WHERE id=? AND address=?",
                    updates,
                )
                changed += conn.total_changes - before
                db.note_address_rewrites(conn, updates)
            conn.commit()
            start += size
            if progress is not None:
                progress(
                    {
                        "rowid": start,
                        "top": top,
                        "seen": seen,
                        "changed": changed,
                        "filled": filled,
                        "expanded": expanded,
                        "from_id": from_id,
                        "from_phone": from_phone,
                    }
                )
    finally:
        conn.close()
    return {
        "seen": seen,
        "changed": changed,
        "filled": filled,
        "expanded": expanded,
        "from_id": from_id,
        "from_phone": from_phone,
    }


def dedupe_exact_addresses(db_path: Any, batch: int = 50000) -> dict[str, int]:
    """Trong cột địa chỉ, nội dung lặp y hệt chỉ giữ một bản.

    Không xóa khách. Không đụng địa chỉ hành chính, tên, số điện thoại,
    và không đổi thời điểm cập nhật.
    """
    conn = db.connect(Path(db_path))
    seen = 0
    changed = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        top = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM customers").fetchone()[0] or 0)
        start = 0
        size = max(1000, int(batch))
        while start < top:
            rows = conn.execute(
                "SELECT id, address FROM customers WHERE rowid > ? AND rowid <= ? AND address != ''",
                (start, start + size),
            ).fetchall()
            updates: list[tuple[str, str, str]] = []
            for row in rows:
                seen += 1
                current = str(row["address"] or "")
                deduped = dedupe_exact_address(current)
                if deduped == current:
                    continue
                updates.append((deduped, str(row["id"]), current))
            if updates:
                before = conn.total_changes
                conn.executemany(
                    "UPDATE customers SET address=? WHERE id=? AND address=?",
                    updates,
                )
                changed += conn.total_changes - before
                db.note_address_rewrites(conn, updates)
            conn.commit()
            start += size
    finally:
        conn.close()
    return {"seen": seen, "changed": changed}


def rewrite_stored_addresses(db_path: Any, now: str, batch: int = 2000) -> dict[str, int]:
    """Xếp lại địa chỉ đang lưu: số nhà, thôn, xã, huyện, tỉnh.

    Chỉ cập nhật ô địa chỉ khi chữ thay đổi. Không xóa khách, không đổi SĐT,
    tên, địa chỉ hành chính, hàng mua hay COD.
    """
    conn = db.connect(db_path)
    seen = 0
    changed = 0
    try:
        conn.execute("PRAGMA busy_timeout=60000;")
        top = int(conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM customers").fetchone()[0] or 0)
        start = 0
        size = max(200, int(batch))
        while start < top:
            rows = conn.execute(
                "SELECT id, address FROM customers WHERE rowid > ? AND rowid <= ?",
                (start, start + size),
            ).fetchall()
            updates: list[tuple[str, str, str, str]] = []
            for row in rows:
                seen += 1
                current = str(row["address"] or "")
                arranged = arranged_address(current)
                if arranged and arranged != current:
                    updates.append((arranged, now, str(row["id"]), current))
            if updates:
                before = conn.total_changes
                conn.executemany(
                    "UPDATE customers SET address=?, updated_at=? WHERE id=? AND address=?",
                    updates,
                )
                changed += conn.total_changes - before
                db.note_address_rewrites(conn, [(item[0], item[2], item[3]) for item in updates])
            conn.commit()
            start += size
    finally:
        conn.close()
    return {"seen": seen, "changed": changed, "unchanged": seen - changed}


def matches_query(row: dict[str, Any], query: str) -> bool:
    needle = collapse(query).casefold()
    if not needle:
        return True
    haystacks = [
        row.get("name") or "",
        row.get("phone") or "",
        row.get("address") or "",
        row.get("adminAddress") or "",
        row.get("orderContent") or "",
        row.get("codAmount") or "",
        row.get("facebookUid") or "",
        row.get("tiktokId") or "",
    ]
    return any(needle in collapse(item).casefold() for item in haystacks)
