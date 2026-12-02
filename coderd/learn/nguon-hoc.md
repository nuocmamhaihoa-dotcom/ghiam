# Nguồn học

VPS này có 1.9 GB RAM. Đọc tài liệu ngắn được. Huấn luyện model thì chưa.

## Học hết nguồn lệnh một lần

Chạy trên VPS (không cần API model). Lần lượt tải OPEN_SOURCES và catalog, ghi vào `var/workspace/learn/`:

```bash
cd /opt/coderd
export WORKSPACE_ROOT=/opt/coderd/var/workspace
.venv/bin/python -m worker.study --ingest-all --refresh
# chỉ tải nguồn chưa có (gồm tldr osx/windows, cheat, navi, rstacruz, postgres, mysql, systemd, ansible, caddy, bash, coreutils, openssh):
.venv/bin/python -m worker.study --ingest-more
```

Kho huấn luyện `the-stack-v2`, `smollm-corpus`, `starcoderdata` không tải: đó là mã nguồn để train model, cần GPU, không phải sổ lệnh.

## Đang có trong workspace

- learn/muc-luc.md
- learn/nguon-api.md
- learn/python.md
- learn/shell.md
- learn/git.md
- .coderd/memory.md khi người dùng muốn nhớ một việc

## Model mở, tải về máy khác khi có RAM

- Qwen/Qwen2.5-Coder-1.5B-Instruct, 7B, 14B trên huggingface.co
- Qwen/Qwen2.5-0.5B-Instruct
- HuggingFaceTB/SmolLM2-1.7B-Instruct
- google/gemma-2-2b-it
- meta-llama/Llama-3.2-1B-Instruct và 3B

Giấy phép từng model đọc trên trang Hugging Face trước khi dùng.

## Kho chữ để huấn luyện sau

- bigcode/the-stack-v2: mã nguồn mở, rất lớn
- HuggingFaceTB/smollm-corpus: chữ cho model nhỏ
- bigcode/starcoderdata: mã nguồn, theo giấy phép BigCode
- Salesforce/codegen-16B-mono chỉ là model, không phải kho học

Công cụ huấn luyện khi có GPU: LLaMA-Factory, Unsloth, Axolotl.

## Đang học mỗi vòng, lưu đoạn ngắn kèm URL

Vòng học tải các file thô, giữ đoạn trong `learn/da-hoc.md`, `learn/sach/` và bản gốc trong `learn/cache/`. Bản đã học được đóng trong `learn/kho.tar.gz`. Khi Coderd khởi động, kho này được giải vào workspace (một lần cho mỗi bản), nên lệnh và kỹ năng còn sau khi khởi động lại.

Vòng học sâu chạy liên tục đủ số giờ đã hẹn. Nếu tiến trình dừng sớm, `study-until.sh` chạy lại ngay, và `coderd-learn-watch.timer` kiểm tra mỗi 2 phút. Lệnh tìm được xếp vào `learn/lenh/` theo nhóm, `learn/lenh/tieng-viet.md` đổi câu tiếng Việt thành lệnh. Hết một lượt tài liệu thì đọc lại từ đầu cho đến khi đủ giờ.

- Tutorial Python 3.12: introduction, controlflow, datastructures, modules, inputoutput, errors, classes, stdlib, venv
- Thư viện chuẩn: json, pathlib, sqlite3, urllib.request, subprocess, argparse, unittest
- Lệnh git: init, clone, status, add, commit, diff, log, show, branch, restore, merge, fetch, pull, push, remote

## Tài liệu chỉ để đọc thêm, không tải cả site

- docs.python.org
- git-scm.com/docs
- developer.mozilla.org
- huggingface.co/docs
