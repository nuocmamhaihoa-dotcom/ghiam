# Phần mềm cùng kiểu trên thị trường → tính năng coderd có thể học

Không copy UI hay khóa API. Lấy đúng việc họ làm, rồi quyết theo máy 1.9 GB RAM, Qwen 0.5B, tiếng Việt, không thuê model.

Cột **coderd**: `có` đã làm · `học` làm được trên máy này · `không` (GPU / RAM / API trả phí / IDE nặng).

## 1. Chat web tự host (cùng kiểu ChatGPT)

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Open WebUI | Chat, lịch sử, RAG, Ollama, OpenAI-compatible | Ô chat dưới, đoạn chat, cookie, API `/v1` | có |
| LibreChat | Nhiều nhà cung cấp, agent, tìm file | Một endpoint OpenAI-compatible | có API; nhân bản đoạn |
| AnythingLLM | Workspace + tài liệu | Pin file nhỏ vào ngữ cảnh | có: `learn/` + `.coderd/memory.md` |
| LobeChat / NextChat | UI ChatGPT, nhân bản đoạn | Nhân bản / đổi tên đoạn | có `/fork` + nút menu |
| ChatGPT / Claude / Gemini / Grok | Chat đa lượt, dừng sinh | Dừng, bong bóng, chip gợi ý | có (dừng + chip) |

## 2. IDE / autocomplete

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Cursor | Tab đa dòng, Agent, cloud agent, rules | Rules dự án (`AGENTS.md`) | có file quy tắc; không Tab GPU |
| GitHub Copilot | Gợi ý inline, chat, agent, PR | Chat workspace + agent an toàn | có chat/agent nhẹ |
| Windsurf / Devin Desktop | Agent local + cloud | Kịch bản rồi mới sửa file | có Plan/Act nhẹ |
| Sourcegraph Cody | Tìm code toàn repo | `/grep`, chỉ số chữ | có `/grep` |
| Tabby | FIM GPU self-host | — | không |
| Amazon Q / Kiro | Chat AWS, transform Java | — | không (khóa mây) |
| Continue (ngừng maintain 2026) | Slash, recipe, local model | Recipe `/cong-cu` | có |
| JetBrains AI | Chat trong IDE | — | không (cần IDE) |

## 3. Agent terminal / CLI

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Aider | Repo map, commit mỗi lần sửa, `/undo`, lint+test | `/map`, git diff, `/test`, commit khi an toàn | có map/diff/test; có `/undo` |
| Cline | Plan (chỉ đọc) / Act, checkpoint git bóng | Kịch bản trước, chỉ `is_safe` | có `/plan` `/lam` + checkpoint |
| Goose | Recipe, MCP, `.goosehints` | Recipe slash, file gợi ý | có recipe + `.goosehints` |
| OpenCode | TUI, AGENTS.md, `/init`, nhiều model | `AGENTS.md`, resume phiên | có `AGENTS.md` + `/tiep` |
| Codex CLI | Sandbox, approval, `AGENTS.md`, MCP, worktree | Chế độ duyệt lệnh, sandbox | có duyệt `is_safe` + allow.txt |
| Claude Code | `/plan`, `/rewind`, CLAUDE.md, skill, subagent | `/plan`, nhớ dự án, rewind | có `/plan` `/undo` + CLAUDE.md |
| Gemini CLI / Qwen Code | Headless, skill, MCP | CLI không tương tác | có `python -m worker.ask` |
| Crush (Charm) | TUI, allow/deny, `--yolo` | Allowlist lệnh | có `.coderd/allow.txt` |
| Kilo / Pi / OMP | BYOK, skill, subagent | Skill file trong `learn/the/` | có skill file |
| Copilot CLI / Cursor CLI / Amp / Factory Droid | Đóng, thuê model | — | không copy khóa |
| OpenHands Agent Canvas | Browser-agent, Docker | — | không (RAM) |

## 4. Nói → lệnh (terminal)

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Open Interpreter | Nói, sửa file, sandbox, duyệt | Tiếng Việt → lệnh an toàn | có |
| sgpt (shell-gpt) | Một câu CLI | `python -m worker.ask` | có |
| Warp / Fig | Gợi ý lệnh, block output, sửa typo | Chip «Tìm lệnh», giải thích cờ | có `/giai` |
| navi | Cheatsheet tương tác, điền tham số | `/tim`, placeholder | có tìm + điền `{{file}}` |
| tldr / cheat / cheat.sh | Ví dụ ngắn theo lệnh | Kho `learn/lenh/` | có (local, không curl cheat.sh mỗi lần) |
| howdoi | Câu «làm sao để» | «làm sao để …» | có |
| explainshell | Tách cờ lệnh | Giải thích từng cờ từ kho local | có `/giai` |

## 5. Chạy model local

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| llamafile / llama.cpp | Một file, HTTP OpenAI | Qwen 0.5B trên 127.0.0.1:11434 | có |
| Ollama / LM Studio / LocalAI | Kéo model, `/v1` | Tương thích `/v1/chat/completions` | có endpoint; không kéo model lớn |
| vLLM | GPU serving | — | không |

## 6. Chuẩn dùng chung (học được, không copy sản phẩm)

| Chuẩn | Việc | coderd |
| --- | --- | --- |
| OpenAI Chat Completions | `POST /v1/chat/completions` | có |
| AGENTS.md / CLAUDE.md | Chỉ dẫn dự án | có |
| Agent Skills | File kỹ năng ngắn | có `learn/the/` |
| MCP | Công cụ ngoài | không (RAM + 0.5B không gọi MCP nặng) |
| ACP | Editor gắn agent | không |

## 7. Đã làm trên máy này

1. **Plan rồi mới Act** — `/plan` in kịch bản, chưa chạy; `/lam` hoặc «làm» chạy bước an toàn.
2. **Undo / checkpoint** — snapshot shadow git trước khi ghi file, `/undo` hoàn tác.
3. **File quy tắc dự án** — đọc `AGENTS.md`, `CLAUDE.md`, `.goosehints`, `.coderd/memory.md`.
4. **Resume phiên** — `/tiep` chạy lại việc trước.
5. **Giải thích cờ lệnh** — `/giai git status --short`.
6. **Điền tham số navi** — thay `{{file}}` bằng file workspace.
7. **Allowlist lệnh** — `.coderd/allow.txt` + deny mặc định (curl, rm -rf, sudo, …).
8. **Nhân bản đoạn chat** — nút menu hoặc `POST /v1/sessions/{id}/fork`.
9. **Tóm tắt ngữ cảnh** — `/tom-tat` ghi `.coderd/memory.md`; lịch sử dài được rút trước khi gọi 0.5B.

## 8. Không làm trên VPS này

- Tab / FIM GPU (Tabby, Copilot inline, Cursor Tab)
- Browser-agent (OpenHands, Devin cloud)
- Fine-tune trọng số 0.5B
- MCP đầy đủ, subagent song song, worktree nhiều agent
- Khóa API trả phí, đăng nhập ChatGPT/Claude

Gõ `/thi-truong` hoặc «liệt kê tính năng thị trường» trên chat.
