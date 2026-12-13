"""Đóng gói bộ cài Windows lên máy chủ.

PC chỉ tải từ /v1/pc/tools, không ra mạng ngoài. File .bat vẫn là một file mở là chạy.
Chạy trên máy chủ: python -m control_plane.pc_pack
"""

from __future__ import annotations

import argparse
import io
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from control_plane.pc_reader import PC_TOOL_FILES, pc_tools_dir

PYTHON_EMBED_URL = "https://www.python.org/ftp/python/3.12.7/python-3.12.7-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
TESSERACT_SETUP_URL = (
    "https://github.com/UB-Mannheim/tesseract/releases/download/"
    "v5.4.0.20240606/tesseract-ocr-w64-setup-5.4.0.20240606.exe"
)
VCREDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"

WHEEL_PACKAGES = ("pip", "pillow", "numpy")
# Đủ để nạp torch + vietocr trên Windows, không kéo CUDA. pip cài --no-deps nên phải có hết.
RUNTIME_PACKAGES = (
    "torch",
    "torchvision",
    "vietocr",
    "einops",
    "pyyaml",
    "gdown",
    "typing_extensions",
    "sympy",
    "mpmath",
    "networkx",
    "jinja2",
    "markupsafe",
    "fsspec",
    "colorama",
    "filelock",
    "pillow",
    "numpy",
    "requests",
    "tqdm",
    "beautifulsoup4",
    "soupsieve",
    "urllib3",
    "charset-normalizer",
    "idna",
    "certifi",
    "setuptools",
)

_USER_AGENT = "GhiamPC-Pack/1"
_CRT_DLLS = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def tool_sources() -> dict[str, str]:
    """URL gốc của từng file trong PC_TOOL_FILES. runtime.zip và wheels.zip dựng từ pip."""
    return {
        "python.zip": PYTHON_EMBED_URL,
        "get-pip.py": GET_PIP_URL,
        "ffmpeg.zip": FFMPEG_URL,
        "tesseract.exe": TESSERACT_SETUP_URL,
        "crt.zip": VCREDIST_URL,
        "wheels.zip": "pip-download:pillow,numpy,pip",
        "tesseract.zip": TESSERACT_SETUP_URL,
        "runtime.zip": "pip-download:torch-cpu,vietocr",
    }


def _fetch(url: str, dest: Path, timeout: int = 600) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response, part.open("wb") as handle:
        shutil.copyfileobj(response, handle)
    if part.stat().st_size <= 0:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"Tải về rỗng: {url}")
    part.replace(dest)


def _ready(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def _seven_zip() -> str:
    for name in ("7z", "7za", "7zz"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("Cần p7zip-full (lệnh 7z) để tách Tesseract và thư viện Windows.")


def _extract_archive(archive: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    _seven_extract(archive, dest)


def _seven_extract(archive: Path, dest: Path, extra: list[str] | None = None) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    seven = _seven_zip()
    done = subprocess.run(
        [seven, "x", "-y", *(extra or []), f"-o{dest}", str(archive)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or done.stdout.strip() or "Chưa tách được gói Windows.")


def _seven_listing(archive: Path) -> str:
    seven = _seven_zip()
    done = subprocess.run(
        [seven, "l", str(archive)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return f"{done.stdout or ''}{done.stderr or ''}"


def _looks_like_nested_payload(listing: str) -> bool:
    text = listing.lower()
    if "type = cab" in text or "type = #" in text:
        return True
    return "dll_amd64" in text


def _find_file(folder: Path, name: str) -> Path | None:
    matches = sorted(folder.rglob(name), key=lambda path: len(path.parts))
    return matches[0] if matches else None


def _crt_aliases(name: str) -> tuple[str, ...]:
    lower = name.lower()
    stem = lower[:-4] if lower.endswith(".dll") else lower
    return (lower, f"{stem}.dll_amd64", f"{lower}_amd64")


def harvest_crt(folder: Path) -> dict[str, Path]:
    """Tìm DLL CRT, kể cả tên WiX `msvcp140.dll_amd64` trong vc_redist."""
    found: dict[str, Path] = {}
    wanted = {alias: name for name in _CRT_DLLS for alias in _crt_aliases(name)}
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        mapped = wanted.get(path.name.lower())
        if mapped is None or mapped in found:
            continue
        found[mapped] = path
    return found


def _unpack_vc_bundle(installer: Path, dest: Path) -> None:
    """vc_redist.x64.exe là gói Burn: 7z thường chỉ thấy PE. Tách -t# rồi cab lồng nhau."""
    dest.mkdir(parents=True, exist_ok=True)
    pe_dir = dest / "pe"
    try:
        _seven_extract(installer, pe_dir, extra=["-t#"])
    except RuntimeError:
        pe_dir.mkdir(parents=True, exist_ok=True)
    if not any(pe_dir.glob("*")):
        _extract_archive(installer, pe_dir)
    pending = [path for path in pe_dir.rglob("*") if path.is_file()]
    seen: set[Path] = set()
    index = 0
    while pending:
        path = pending.pop()
        key = path.resolve()
        if key in seen:
            continue
        seen.add(key)
        listing = _seven_listing(path)
        if not _looks_like_nested_payload(listing):
            continue
        index += 1
        inner = dest / f"n{index}"
        try:
            _seven_extract(path, inner)
        except RuntimeError:
            continue
        pending.extend(item for item in inner.rglob("*") if item.is_file())


def _zip_folder(folder: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            archive.write(path, path.relative_to(folder).as_posix())
    dest.write_bytes(buffer.getvalue())


def _wheel_dist(name: str) -> str:
    return name.split("-", 1)[0].lower()


def _unique_wheels(folder: Path) -> list[Path]:
    """Một bánh xe mỗi gói; pip download torch rồi vietocr có thể để hai bản."""
    chosen: dict[str, Path] = {}
    for path in sorted(folder.glob("*.whl")):
        dist = _wheel_dist(path.name)
        previous = chosen.get(dist)
        if previous is None or path.name > previous.name:
            chosen[dist] = path
    return [chosen[name] for name in sorted(chosen)]


def _zip_wheels(folder: Path, dest: Path) -> int:
    wheels = _unique_wheels(folder)
    if not wheels:
        raise RuntimeError(f"Chưa có file .whl trong {folder}.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in wheels:
            archive.write(path, path.name)
    return len(wheels)


def _pip_download(packages: tuple[str, ...], dest: Path, extra: list[str] | None = None) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--disable-pip-version-check",
        *(extra or []),
        "--python-version",
        "312",
        "--platform",
        "win_amd64",
        "--implementation",
        "cp",
        "--abi",
        "cp312",
        "--dest",
        str(dest),
        *packages,
    ]
    done = subprocess.run(command, capture_output=True, text=True, timeout=1800)
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip().splitlines()
        raise RuntimeError(detail[-1] if detail else "pip download thất bại.")


def pack_python(dest: Path, force: bool) -> Path:
    path = dest / PC_TOOL_FILES["python.zip"]
    if force or not _ready(path):
        print("Đang tải Python nhúng Windows.")
        _fetch(PYTHON_EMBED_URL, path)
    return path


def pack_get_pip(dest: Path, force: bool) -> Path:
    path = dest / PC_TOOL_FILES["get-pip.py"]
    if force or not _ready(path):
        print("Đang tải get-pip.")
        _fetch(GET_PIP_URL, path)
    return path


def pack_ffmpeg(dest: Path, force: bool) -> Path:
    path = dest / PC_TOOL_FILES["ffmpeg.zip"]
    if force or not _ready(path):
        print("Đang tải ffmpeg Windows.")
        _fetch(FFMPEG_URL, path)
    return path


def pack_wheels(dest: Path, force: bool) -> Path:
    path = dest / PC_TOOL_FILES["wheels.zip"]
    if not force and _ready(path):
        return path
    print("Đang tải bánh xe Pillow, NumPy, pip cho Windows.")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        _pip_download(WHEEL_PACKAGES, folder, extra=["--only-binary=:all:"])
        _zip_wheels(folder, path)
    return path


def pack_tesseract(dest: Path, force: bool) -> tuple[Path, Path]:
    setup = dest / PC_TOOL_FILES["tesseract.exe"]
    archive = dest / PC_TOOL_FILES["tesseract.zip"]
    if force or not _ready(setup):
        print("Đang tải bộ cài Tesseract.")
        _fetch(TESSERACT_SETUP_URL, setup)
    if force or not _ready(archive):
        print("Đang tách Tesseract thành gói zip.")
        with tempfile.TemporaryDirectory() as tmp:
            extracted = Path(tmp) / "raw"
            _extract_archive(setup, extracted)
            exe = _find_file(extracted, "tesseract.exe")
            if exe is None:
                raise RuntimeError("Gói Tesseract không có tesseract.exe.")
            _zip_folder(exe.parent, archive)
    return setup, archive


def _fill_crt_from_python(dest: Path, found: dict[str, Path], root: Path) -> dict[str, Path]:
    python_zip = dest / PC_TOOL_FILES["python.zip"]
    if not _ready(python_zip):
        return found
    try:
        archive = zipfile.ZipFile(python_zip)
    except zipfile.BadZipFile:
        return found
    with archive:
        names = {Path(item).name.lower(): item for item in archive.namelist()}
        py_dir = root / "py"
        py_dir.mkdir(parents=True, exist_ok=True)
        for dll in _CRT_DLLS:
            if dll in found:
                continue
            inner = names.get(dll)
            if inner is None:
                continue
            archive.extract(inner, py_dir)
            found[dll] = py_dir / inner
    return found


def pack_crt(dest: Path, force: bool) -> Path:
    path = dest / PC_TOOL_FILES["crt.zip"]
    if not force and _ready(path):
        return path
    print("Đang tải thư viện C++ Windows.")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        installer = root / "vc_redist.x64.exe"
        _fetch(VCREDIST_URL, installer)
        extracted = root / "raw"
        _extract_archive(installer, extracted)
        found = harvest_crt(extracted)
        if any(name not in found for name in _CRT_DLLS):
            exploded = root / "bundle"
            _unpack_vc_bundle(installer, exploded)
            found.update(harvest_crt(exploded))
        if any(name not in found for name in _CRT_DLLS):
            found = _fill_crt_from_python(dest, found, root)
        missing = [name for name in _CRT_DLLS if name not in found]
        if missing:
            raise RuntimeError("Thiếu DLL: " + ", ".join(missing))
        staged = root / "crt"
        staged.mkdir()
        for name in _CRT_DLLS:
            shutil.copy2(found[name], staged / name)
        _zip_folder(staged, path)
    return path


def pack_runtime(dest: Path, force: bool) -> Path:
    path = dest / PC_TOOL_FILES["runtime.zip"]
    if not force and _ready(path):
        return path
    print("Đang tải bộ thư viện đọc dấu Windows (torch CPU).")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        _pip_download(
            ("torch", "torchvision"),
            folder,
            extra=["--only-binary=:all:", "--index-url", TORCH_INDEX],
        )
        # vietocr ghim gdown/einops/pillow; pip --no-deps vì PC cũng cài --no-deps.
        rest = tuple(name for name in RUNTIME_PACKAGES if name not in {"torch", "torchvision"})
        _pip_download(rest, folder, extra=["--only-binary=:all:", "--no-deps"])
        _zip_wheels(folder, path)
    return path


def pack_tools(dest: Path | None = None, *, force: bool = False, skip_runtime: bool = False) -> dict[str, Path]:
    """Ghi đủ file PC_TOOL_FILES vào thư mục pc-tools của máy chủ."""
    folder = dest if dest is not None else pc_tools_dir()
    folder.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    written["python.zip"] = pack_python(folder, force)
    written["get-pip.py"] = pack_get_pip(folder, force)
    written["wheels.zip"] = pack_wheels(folder, force)
    written["ffmpeg.zip"] = pack_ffmpeg(folder, force)
    setup, tess_zip = pack_tesseract(folder, force)
    written["tesseract.exe"] = setup
    written["tesseract.zip"] = tess_zip
    written["crt.zip"] = pack_crt(folder, force)
    if skip_runtime:
        runtime = folder / PC_TOOL_FILES["runtime.zip"]
        if _ready(runtime):
            written["runtime.zip"] = runtime
    else:
        written["runtime.zip"] = pack_runtime(folder, force)
    expected = set(PC_TOOL_FILES)
    if skip_runtime:
        expected.discard("runtime.zip")
    missing = [name for name in expected if name not in written or not _ready(written[name])]
    if missing:
        raise RuntimeError("Chưa đóng gói xong: " + ", ".join(missing))
    return written


def tools_status(dest: Path | None = None) -> dict[str, bool]:
    folder = dest if dest is not None else pc_tools_dir()
    return {
        name: _ready(folder / filename)
        for name, filename in PC_TOOL_FILES.items()
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Đóng gói bộ cài PC Windows lên máy chủ.")
    parser.add_argument("--dir", dest="folder", default="", help="Thư mục pc-tools. Mặc định control_data/pc-tools.")
    parser.add_argument("--force", action="store_true", help="Tải lại dù file đã có.")
    parser.add_argument("--skip-runtime", action="store_true", help="Bỏ bộ torch/vietocr (PC sẽ không đọc dấu).")
    parser.add_argument("--status", action="store_true", help="Chỉ liệt kê file đã có.")
    args = parser.parse_args(argv)
    dest = Path(args.folder) if args.folder.strip() else pc_tools_dir()
    if args.status:
        present = tools_status(dest)
        for name, ok in present.items():
            mark = "có" if ok else "thiếu"
            print(f"{name}: {mark} ({PC_TOOL_FILES[name]})")
        missing = [name for name, ok in present.items() if not ok]
        if missing:
            print("Thiếu: " + ", ".join(missing))
            print(f"Chạy: {sys.executable} -m control_plane.pc_pack --dir {dest}")
            return 1
        print("Đủ bộ cài. PC tải ghiam-pc.bat là tự cài từ máy chủ.")
        return 0
    try:
        written = pack_tools(dest, force=args.force, skip_runtime=args.skip_runtime)
    except (OSError, RuntimeError, urllib.error.URLError) as exc:
        print(f"Chưa đóng gói được: {exc}")
        return 1
    for name, path in written.items():
        print(f"{name}: {path.name} ({path.stat().st_size} byte)")
    print(f"Đã ghi vào {dest}. Trang video: Tải bản kết nối PC → ghiam-pc.bat.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
