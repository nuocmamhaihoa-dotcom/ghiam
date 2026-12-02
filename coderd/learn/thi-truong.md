# Phần mềm cùng kiểu trên thị trường → tính năng coderd có thể học

Không copy UI hay khóa API. Lấy đúng việc họ làm, rồi quyết theo máy 1.9 GB RAM, Qwen 0.5B, tiếng Việt, không thuê model.

Cột **coderd**: `có` đã làm · `học` làm được trên máy này · `không` (GPU / RAM / API trả phí / IDE nặng).

## 1. Chat web tự host (cùng kiểu ChatGPT)

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Open WebUI | Chat, lịch sử, RAG, Ollama, OpenAI-compatible | Ô chat dưới, đoạn chat, cookie, API `/v1` | có |
| LibreChat | Nhiều nhà cung cấp, agent, tìm file | Một endpoint OpenAI-compatible | có API; không nhiều nhà mây |
| AnythingLLM | Workspace + tài liệu | Pin file nhỏ vào ngữ cảnh | học: đọc `learn/` đúng file |
| LobeChat / NextChat | UI ChatGPT, nhân bản đoạn | Nhân bản / đổi tên đoạn | học |
| ChatGPT / Claude / Gemini / Grok | Chat đa lượt, dừng sinh | Dừng, bong bóng, chip gợi ý | có (dừng + chip) |

## 2. IDE / autocomplete

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Cursor | Tab đa dòng, Agent, cloud agent, rules | Rules dự án (`AGENTS.md`) | học file quy tắc; không Tab GPU |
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
| Aider | Repo map, commit mỗi lần sửa, `/undo`, lint+test | `/map`, git diff, `/test`, commit khi an toàn | có map/diff/test; học `/undo` |
| Cline | Plan (chỉ đọc) / Act, checkpoint git bóng | Kịch bản trước, chỉ `is_safe` | có kịch bản; học checkpoint |
| Goose | Recipe, MCP, `.goosehints` | Recipe slash, file gợi ý | có recipe; học gợi ý dự án |
| OpenCode | TUI, AGENTS.md, `/init`, nhiều model | `AGENTS.md`, resume phiên | học |
| Codex CLI | Sandbox, approval, `AGENTS.md`, MCP, worktree | Chế độ duyệt lệnh, sandbox | học duyệt; sandbox nhẹ |
| Claude Code | `/plan`, `/rewind`, CLAUDE.md, skill, subagent | `/plan`, nhớ dự án, rewind | học plan + nhớ file |
| Gemini CLI / Qwen Code | Headless, skill, MCP | CLI không tương tác | có `python -m worker.ask` |
| Crush (Charm) | TUI, allow/deny, `--yolo` | Allowlist lệnh | học (đã có is_safe) |
| Kilo / Pi / OMP | BYOK, skill, subagent | Skill file trong `learn/the/` | có skill file |
| Copilot CLI / Cursor CLI / Amp / Factory Droid | Đóng, thuê model | — | không copy khóa |
| OpenHands Agent Canvas | Browser-agent, Docker | — | không (RAM) |

## 4. Nói → lệnh (terminal)

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Open Interpreter | Nói, sửa file, sandbox, duyệt | Tiếng Việt → lệnh an toàn | có |
| sgpt (shell-gpt) | Một câu CLI | `python -m worker.ask` | có |
| Warp / Fig | Gợi ý lệnh, block output, sửa typo | Chip «Tìm lệnh», giải thích cờ | học giải thích cờ |
| navi | Cheatsheet tương tác, điền tham số | `/tim`, placeholder | có tìm; học điền `{{}}` |
| tldr / cheat / cheat.sh | Ví dụ ngắn theo lệnh | Kho `learn/lenh/` | có (local, không curl cheat.sh mỗi lần) |
| howdoi | Câu «làm sao để» | «làm sao để …» | có |
| explainshell | Tách cờ lệnh | Giải thích từng cờ từ kho local | học |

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
| AGENTS.md / CLAUDE.md | Chỉ dẫn dự án | học |
| Agent Skills | File kỹ năng ngắn | có `learn/the/` |
| MCP | Công cụ ngoài | không (RAM + 0.5B không gọi MCP nặng) |
| ACP | Editor gắn agent | không |

## 7. Tính năng nên học tiếp (vừa máy này)

1. **Plan rồi mới Act** — in kịch bản, chưa chạy; «làm» mới chạy bước an toàn (Cline / Claude `/plan`).
2. **Undo / checkpoint** — `git commit` trước khi sửa, `/undo` hoàn tác (Aider / Cline shadow git).
3. **File quy tắc dự án** — đọc `.coderd/memory.md` + `AGENTS.md` nếu có (Goose hints, Claude.md).
4. **Resume phiên** — `/tiep` lấy đoạn chat đang mở (Codex / OpenCode `--continue`).
5. **Giải thích cờ lệnh** — từ man/tldr local, không gọi mạng (explainshell).
6. **Điền tham số navi** — thay `{{file}}` bằng tên file workspace.
7. **Allowlist lệnh** — mở rộng `is_safe` kiểu Crush deny/allow.
8. **Nhân bản đoạn chat** — LibreChat / ChatGPT.
9. **Tóm tắt ngữ cảnh** — khi lịch sử dài, không nhét 0.5B quá 2048 token (Claude `/compact`).

## 8. Không làm trên VPS này

- Tab / FIM GPU (Tabby, Copilot inline, Cursor Tab)
- Browser-agent (OpenHands, Devin cloud)
- Fine-tune trọng số 0.5B
- MCP đầy đủ, subagent song song, worktree nhiều agent
- Khóa API trả phí, đăng nhập ChatGPT/Claude

Gõ `/thi-truong` hoặc «liệt kê tính năng thị trường» trên chat.
