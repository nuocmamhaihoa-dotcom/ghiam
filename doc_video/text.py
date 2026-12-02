"""Chuẩn hoá số điện thoại, @id, tên; ghép các lần đọc của cùng một dòng chữ."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

# Đầu số di động Việt Nam đang cấp.
MOBILE_PREFIXES = frozenset(
    "032 033 034 035 036 037 038 039 052 055 056 058 059 070 076 077 078 079 "
    "081 082 083 084 085 086 087 088 089 090 091 092 093 094 096 097 098 099".split()
)
# Chữ cái mà bộ đọc hay nhầm với chữ số khi đứng trong một dãy số.
DIGIT_LOOKALIKE = str.maketrans({"ó": "6", "ò": "6", "Ó": "6", "O": "0", "o": "0", "l": "1", "I": "1", "|": "1", "S": "5"})
HANDLE_RE = re.compile(r"@([A-Za-z0-9._]{2,24})")
SCREEN_WORDS = {"follow", "follower", "thich", "tin nhan", "da follow", "danh ba", "thong bao he thong"}
# Phần chữ của tên và @id mặc định TikTok đặt sẵn. Giống nhau ở phần này không phải bằng chứng cùng người.
GENERIC_NAMES = frozenset({"user", "tiktok", "tiktoker"})
# Ký tự đặc biệt giữ lại trong tên. "|" bị bỏ vì bộ đọc hay thấy nó ở mép ảnh đại diện.
NAME_SYMBOLS = "._-&()'+#!/"


def fold(text: str) -> str:
    """Bỏ dấu tiếng Việt, giữ nguyên số ký tự."""
    decomposed = unicodedata.normalize("NFD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return plain.replace("đ", "d").replace("Đ", "D")


def name_key(name: str) -> str:
    """Khoá so tên: không phân biệt hoa thường, dấu, khoảng trắng, ký tự lạ."""
    return "".join(ch for ch in fold(name).casefold() if ch.isalnum())


def clean_name(text: str) -> str:
    text = unicodedata.normalize("NFC", str(text or ""))
    kept = "".join(ch if ch.isalnum() or ch in NAME_SYMBOLS else " " for ch in text)
    return " ".join(kept.split())


def is_name(text: str) -> bool:
    folded = " ".join(fold(text).casefold().split())
    if folded in SCREEN_WORDS:
        return False
    return sum(ch.isalpha() for ch in folded) >= 2


def digits_of(text: str) -> str:
    return "".join(ch for ch in str(text or "").translate(DIGIT_LOOKALIKE) if ch.isdigit())


def looks_like_phone(text: str) -> bool:
    """Dòng gần như toàn chữ số, 9 đến 11 số: dòng số điện thoại trên màn hình danh bạ."""
    compact = "".join(str(text or "").split())
    digits = digits_of(compact)
    return 9 <= len(digits) <= 11 and len(digits) >= 0.8 * len(compact)


def normalize_phone(text: str) -> str:
    """Số di động Việt Nam 10 chữ số. Số bàn và số lạ trả về rỗng.

    Thiếu số 0 đầu, hoặc có 84 / 0084 phía trước, vẫn nhận nếu phần còn lại là đầu số di động.
    """
    digits = digits_of(text)
    if digits.startswith("0084"):
        digits = "0" + digits[4:]
    elif len(digits) == 11 and digits.startswith("84"):
        digits = "0" + digits[2:]
    elif len(digits) == 9 and digits[:1] in "35789":
        digits = "0" + digits
    if len(digits) == 10 and digits[:3] in MOBILE_PREFIXES:
        return digits
    return ""


def handle_matches_name(handle: str, name: str) -> bool:
    """@id sinh từ tên danh bạ thì là cùng một người, dù tên hiển thị trên hồ sơ khác.

    Khớp khi phần chữ của @id trùng tên, hoặc hai chuỗi gần như chứa nhau.
    Tên ngắn nằm trong tên dài hơn (Linh trong Kim Linh) không tính.
    """
    folded = name_key(name)
    compact = "".join(ch for ch in str(handle or "").lstrip("@").casefold() if ch.isalnum())
    if len(folded) < 3 or len(compact) < 3:
        return False
    if _same_text(folded, compact):
        return True
    letters = "".join(ch for ch in folded if ch.isalpha())
    if letters in GENERIC_NAMES or "".join(ch for ch in compact if ch.isalpha()) in GENERIC_NAMES:
        # Tên mặc định của TikTok (user + dãy số): chỉ phần chữ "user" giống nhau thì chưa nói lên gì.
        return False
    prefix: list[str] = []
    for ch in compact:
        if not ch.isalpha():
            break
        prefix.append(ch)
    prefix_text = "".join(prefix)
    if len(prefix_text) >= 3 and prefix_text == letters:
        return True
    handle_letters = "".join(ch for ch in compact if ch.isalpha())
    if len(letters) >= 3 and letters == handle_letters:
        return True
    if len(letters) >= 8 and len(handle_letters) >= 8:
        return SequenceMatcher(None, letters, handle_letters).ratio() >= 0.9
    return False


def _same_text(left: str, right: str) -> bool:
    if left == right:
        return True
    short, long = (left, right) if len(left) <= len(right) else (right, left)
    if short not in long:
        return False
    return len(short) >= 6 or len(short) >= 0.72 * len(long)


def find_handle(text: str) -> str:
    """@id TikTok chỉ có chữ thường, số, dấu chấm, gạch dưới, không kết thúc bằng dấu chấm."""
    match = HANDLE_RE.search("".join(str(text or "").split()))
    if not match:
        return ""
    handle = match.group(1).rstrip(".").lower()
    if len(handle) < 2 or handle.startswith("."):
        return ""
    # @id toàn chữ số có thật (@31776814785). Chuỗi số ngắn sau @ thường là giờ hoặc rác (@0749).
    if not any(ch.isalpha() for ch in handle) and len(handle) < 6:
        return ""
    return "@" + handle


# Bộ đọc tiếng Việt đọc số 6 thành ó trong @id (@thanhson190ó). @id chỉ có chữ không dấu.
_HANDLE_LOOKALIKE = str.maketrans({"ó": "6", "ò": "6", "Ó": "6", "Ò": "6"})


def handle_from_read(text: str) -> str:
    """@id từ một lần đọc riêng dòng @id. Bộ đọc hay bỏ mất dấu @ ở đầu."""
    text = str(text or "").strip().translate(_HANDLE_LOOKALIKE)
    return find_handle(text if "@" in text else "@" + text)


def handle_from_viet(text: str) -> str:
    """VietOCR đọc dấu @ thành @ cộng thêm một chữ O, Q hoặc 0. Bỏ chữ thừa đó."""
    body = "".join(str(text or "").split()).lstrip("@")
    if len(body) > 1 and body[0] in "OQ0o":
        body = body[1:]
    return find_handle("@" + body)


# Các ký tự bộ đọc hay nhầm với nhau trong @id.
_LOOKALIKE = [set("l1i"), set("o0"), set("qg9"), set("s5"), set("b6"), set("d4"), set("z2"), set("b8")]


def lookalike_handles(left: str, right: str) -> bool:
    """Hai @id chỉ khác nhau ở một chỗ, và chỗ đó là cặp ký tự hay đọc nhầm (l với i, q với g, _ với __)."""
    if left == right:
        return False
    if left.replace("__", "_") == right.replace("__", "_"):
        return True
    if len(left) != len(right):
        return False
    diffs = [(a, b) for a, b in zip(left, right) if a != b]
    return len(diffs) == 1 and any(diffs[0][0] in group and diffs[0][1] in group for group in _LOOKALIKE)


def handle_aliases(handle: str) -> set[str]:
    """Chính @id này và các dạng lookalike_handles lệch tối đa một ký tự.

    Dùng để hỏi chỉ mục, thay vì đọc mọi @id cùng độ dài rồi so trong Python.
    """
    found = {handle}
    chars = list(handle)
    candidates: list[str] = []
    for index, char in enumerate(chars):
        for group in _LOOKALIKE:
            if char not in group:
                continue
            for alt in group:
                if alt == char:
                    continue
                trial = chars.copy()
                trial[index] = alt
                candidates.append("".join(trial))
    collapsed = handle.replace("__", "_")
    if abs(len(collapsed) - len(handle)) == 1:
        candidates.append(collapsed)
    for index, char in enumerate(handle):
        if char == "_":
            candidates.append(handle[:index] + "_" + handle[index:])
    for candidate in candidates:
        if candidate != handle and abs(len(candidate) - len(handle)) <= 1 and lookalike_handles(handle, candidate):
            found.add(candidate)
    return found


def fix_underscores(handle: str, strokes: list[tuple[float, float]]) -> str:
    """Sửa số gạch dưới của @id theo các nét ngang đo trên ảnh (xem frame._underscore_strokes).

    strokes: (vị trí bắt đầu, chiều dài) tính bằng bề rộng một ký tự, ký tự 0 là @.
    Một gạch dưới dài khoảng 0,7 đến 1 ký tự, hai gạch liền nhau khoảng 1,5.
    Chỉ sửa hai lỗi bộ đọc hay mắc: hai gạch đọc thành một, và mất gạch ngay sau @.
    """
    if not handle.startswith("@") or not strokes:
        return handle
    out = handle
    groups = [(match.start(), match.end() - match.start()) for match in re.finditer("_+", handle)]
    for start, size in reversed(groups):
        near = [length for begin, length in strokes if start - 1.0 <= begin <= start + 1.2]
        if size == 1 and near and max(near) >= 1.3:
            out = out[:start] + "__" + out[start + 1 :]
    first = out[1:2]
    if first != "_" and first not in "gjpqy" and len(out) > 2:
        if any(1.0 <= begin <= 2.2 and length >= 0.75 for begin, length in strokes):
            out = "@_" + out[1:]
    return out


def vote_chars(reads: list[tuple[str, float]] | list[tuple[str, float, float]], loose: bool = True) -> str:
    """Bỏ phiếu theo từng ký tự giữa nhiều lần đọc cùng một dòng chữ, mỗi lần đọc có trọng số.

    Lấy lần đọc giống các lần khác nhất làm gốc, xếp thẳng hàng từng lần đọc
    với gốc, rồi ở mỗi vị trí chọn ký tự (hoặc việc bỏ ký tự) được nhiều trọng
    số nhất. Đoạn chữ chèn thêm chỉ được giữ khi quá nửa tổng trọng số có nó.
    loose: xếp hàng bỏ qua dấu và hoa thường, để "Hải" và "Hài" vẫn thẳng hàng
    và chỉ bỏ phiếu cho dấu.
    Phần tử thứ ba, nếu có, là trọng số dùng ở vị trí mà mọi lần đọc đều thấy
    một chữ số: bộ tiếng Việt hay đọc 3 thành 5, nên ở chỗ chọn giữa hai chữ số
    nó được tin ít hơn. Chỗ chọn giữa 1 và l vẫn dùng trọng số thường.
    """
    text, _tied = vote_is_tied(reads, loose)
    return text


def vote_is_tied(reads: list[tuple[str, float]] | list[tuple[str, float, float]], loose: bool = True) -> tuple[str, bool]:
    """Cùng kết quả với vote_chars, và True khi có một vị trí hai ký tự cùng trọng số cao nhất.

    Hoà kể cả việc giữ hay bỏ ký tự. Hai lần đọc lệch nhau mà một bên nhiều hơn
    (2 với 1) thì không phải hoà. Chuỗi trả về vẫn nghiêng về lần đọc làm gốc
    khi trọng số bằng nhau, để các chỗ gọi cũ không đổi chữ.
    """
    present = [
        (str(item[0]), float(item[1]), float(item[2]) if len(item) > 2 else float(item[1]))
        for item in reads
        if item[0] and item[1] > 0
    ]
    if not present:
        return "", False
    if len(present) == 1:
        return present[0][0], False

    def key(text: str) -> str:
        return fold(text).casefold() if loose else text

    keys = [key(text) for text, _, _ in present]
    pivot_index = max(
        range(len(present)),
        key=lambda i: (
            sum(
                weight * SequenceMatcher(None, keys[i], keys[j], autojunk=False).ratio()
                for j, (_, weight, _) in enumerate(present)
                if j != i
            ),
            present[i][1],
        ),
    )
    pivot = present[pivot_index][0]
    total = sum(weight for _, weight, _ in present)
    slots: list[Counter] = [Counter() for _ in pivot]
    digit_slots: list[Counter] = [Counter() for _ in pivot]
    gaps: list[Counter] = [Counter() for _ in range(len(pivot) + 1)]
    for (text, weight, digit_weight), text_key in zip(present, keys):
        inserted: dict[int, str] = {}
        matcher = SequenceMatcher(None, keys[pivot_index], text_key, autojunk=False)
        for op, a0, a1, b0, b1 in matcher.get_opcodes():
            if op in ("equal", "replace"):
                shared = min(a1 - a0, b1 - b0)
                for offset in range(shared):
                    char = text[b0 + offset]
                    slots[a0 + offset][char] += weight
                    digit_slots[a0 + offset][char] += digit_weight
                for index in range(a0 + shared, a1):
                    slots[index][""] += weight
                if b1 - b0 > shared:
                    inserted[a0 + shared] = inserted.get(a0 + shared, "") + text[b0 + shared : b1]
            elif op == "delete":
                for index in range(a0, a1):
                    slots[index][""] += weight
            else:
                inserted[a0] = inserted.get(a0, "") + text[b0:b1]
        for position, piece in inserted.items():
            gaps[position][piece] += weight
    out: list[str] = []
    tied = False
    for index in range(len(pivot) + 1):
        if gaps[index]:
            piece, support = max(gaps[index].items(), key=lambda item: item[1])
            if support > total / 2:
                out.append(piece)
        if index < len(pivot):
            counts = slots[index]
            if all(char.isdigit() for char in counts):
                counts = digit_slots[index]
            choice, _weight = max(counts.items(), key=lambda item: (item[1], item[0] == pivot[index]))
            top = max(counts.values())
            if sum(1 for weight in counts.values() if weight == top) > 1:
                tied = True
            out.append(choice)
    return "".join(out), tied


def prefer_plain_digits_and_case(voted: str, plain: str) -> str:
    """Bộ chỉ chữ không dấu đọc chữ số và hoa thường đúng hơn bộ tiếng Việt.

    Chỗ cả hai cùng là chữ số mà khác nhau thì lấy chữ số của bộ không dấu
    (Thoa 6756… thành Thoa 6736…). Chữ hoa lạc giữa từ mà bộ không dấu đọc là
    chữ thường thì hạ xuống (TrUc thành Truc). Không nâng chữ thường lên hoa,
    để tên viết liền như YếnMến giữ nguyên.
    """
    if not voted or not plain:
        return voted
    out = list(voted)
    matcher = SequenceMatcher(None, fold(voted).casefold(), plain.casefold(), autojunk=False)
    for op, a0, a1, b0, b1 in matcher.get_opcodes():
        if op == "replace" and a1 - a0 == b1 - b0:
            for offset in range(a1 - a0):
                if voted[a0 + offset].isdigit() and plain[b0 + offset].isdigit():
                    out[a0 + offset] = plain[b0 + offset]
        elif op == "equal":
            for offset in range(a1 - a0):
                index = a0 + offset
                if (
                    index > 0
                    and out[index].isupper()
                    and out[index - 1].islower()
                    and plain[b0 + offset].islower()
                ):
                    out[index] = out[index].lower()
    return "".join(out)


def vote(reads: list[str]) -> str:
    """Giá trị được nhiều lần đọc nhất; hoà thì lấy lần đọc đứng trước (đáng tin hơn)."""
    present = [item for item in reads if item]
    if not present:
        return ""
    counts = Counter(present)
    top = max(counts.values())
    return next(item for item in present if counts[item] == top)


def vote_digits(reads: list[str]) -> str:
    """Ghép số điện thoại theo từng chữ số khi mỗi lần đọc sai một chỗ khác nhau.

    Chỉ nhận khi mọi vị trí có đúng một chữ số thắng hẳn và số ghép là số di động
    hợp lệ. Chỗ nào hoà, hoặc các lần đọc không cùng độ dài, thì quay về phiếu cả
    chuỗi để không bịa một số mà không lần đọc nào ra.
    """
    present = [item for item in reads if item]
    if not present:
        return ""
    whole = vote(present)
    if len(present) == 1 or len({len(item) for item in present}) != 1:
        return whole
    built: list[str] = []
    width = len(present[0])
    for index in range(width):
        counts = Counter(item[index] for item in present)
        top = max(counts.values())
        winners = [digit for digit, count in counts.items() if count == top]
        if len(winners) != 1:
            return whole
        built.append(winners[0])
    return normalize_phone("".join(built)) or whole
