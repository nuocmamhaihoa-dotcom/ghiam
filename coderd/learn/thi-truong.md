# Phần mềm cùng kiểu trên thị trường → tính năng coderd có thể học

Không copy UI hay khóa API. Lấy đúng việc họ làm, rồi quyết theo máy 1.9 GB RAM, Qwen 0.5B, tiếng Việt, không thuê model.

Cột **coderd**: `có` đã làm · `học` làm được trên máy này · `không` (GPU / RAM / API trả phí / IDE nặng).

## 1. Chat web tự host (cùng kiểu ChatGPT)

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Open WebUI | Chat, lịch sử, RAG, Ollama, OpenAI-compatible | Ô chat dưới, đoạn chat, cookie, API `/v1` | có |
| LibreChat | Nhiều nhà cung cấp, agent, tìm file | Một endpoint OpenAI-compatible, fork đoạn | có API + `/fork` |
| AnythingLLM | Workspace + tài liệu | Pin file nhỏ vào ngữ cảnh | có: `learn/` + `.coderd/memory.md` |
| LobeChat / NextChat | UI ChatGPT, nhân bản đoạn | Nhân bản / đổi tên đoạn | có `/fork` + nút menu |
| Jan.ai | Chat local, nhiều model | Chọn model nhẹ trên máy | có 0.5B; không đổi model nặng |
| HuggingChat / ChatUI | Mã nguồn mở chat | Layout chat + lịch sử | có layout tương tự |
| ChatGPT / Claude / Gemini / Grok | Chat đa lượt, dừng sinh | Dừng, bong bóng, chip gợi ý | có (dừng + chip) |

## 2. IDE / autocomplete

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Cursor | Tab đa dòng, Agent, cloud agent, rules | Rules dự án (`AGENTS.md`) | có file quy tắc; không Tab GPU |
| GitHub Copilot | Gợi ý inline, chat, agent, PR | Chat workspace + agent an toàn | có chat/agent nhẹ |
| Windsurf / Devin Desktop | Agent local + cloud | Kịch bản rồi mới sửa file | có Plan/Act nhẹ |
| Codeium / Qodo / Mutable | Inline + chat trong IDE | Tìm code, giải thích diff | có `/grep` + diff |
| Sourcegraph Cody | Tìm code toàn repo | `/grep`, chỉ số chữ | có `/grep` |
| Zed + AI | Chat gọn trong editor | Lệnh slash nhẹ | có slash recipe |
| Supermaven / Tabby | FIM GPU self-host | — | không |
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
| Sweep / PR-Agent | Sửa repo qua PR, lint | Chạy test trước merge | có `/test`; không mở PR tự động |
| Smol developer / GPT Engineer | Scaffold app từ prompt | — | không (khác mục tiêu) |
| Copilot CLI / Cursor CLI / Amp / Factory Droid | Đóng, thuê model | — | không copy khóa |
| Devin / Jules / cloud Codex | Agent cloud, browser | — | không (thuê + browser) |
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
| Phind / Perplexity shell | Tìm lệnh trên mạng | — | không (ưu tiên kho local) |

## 5. Chạy model local

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| llamafile / llama.cpp | Một file, HTTP OpenAI | Qwen 0.5B trên 127.0.0.1:11434 | có |
| Ollama / LM Studio / LocalAI | Kéo model, `/v1` | Tương thích `/v1/chat/completions` | có endpoint; không kéo model nặng |
| vLLM / TGI | GPU serving | — | không |

## 6. Workflow / RAG (cùng kiểu «agent + tài liệu»)

| Phần mềm | Việc họ làm | Học gì | coderd |
| --- | --- | --- | --- |
| Dify / Flowise / Langflow | Kéo thả workflow, RAG | Kịch bản bước có sẵn (recipe) | có recipe tiếng Việt |
| RAGFlow / FastGPT | Ingest PDF, hỏi tài liệu | Tìm trong `learn/` thay vì embed nặng | có search lệnh + file |
| Mem0 / Zep | Nhớ dài hạn user | `.coderd/memory.md` + `/tom-tat` | có nhẹ |
| CrewAI / LangGraph | Nhiều agent song song | — | không (RAM + 0.5B) |

## 7. Chuẩn dùng chung (học được, không copy sản phẩm)

| Chuẩn | Việc | coderd |
| --- | --- | --- |
| OpenAI Chat Completions | `POST /v1/chat/completions` | có |
| AGENTS.md / CLAUDE.md | Chỉ dẫn dự án | có |
| Agent Skills | File kỹ năng ngắn | có `learn/the/` |
| MCP | Công cụ ngoài | không (RAM + 0.5B không gọi MCP nặng) |
| ACP | Editor gắn agent | không |

## 8. Đã làm trên máy này

1. **Plan rồi mới Act** — `/plan` in kịch bản, chưa chạy; `/lam` hoặc «làm» chạy bước an toàn.
2. **Undo / checkpoint** — snapshot shadow git trước khi ghi file, `/undo` hoàn tác.
3. **File quy tắc dự án** — đọc `AGENTS.md`, `CLAUDE.md`, `.goosehints`, `.coderd/memory.md`.
4. **Resume phiên** — `/tiep` chạy lại việc trước.
5. **Giải thích cờ lệnh** — `/giai git status --short`.
6. **Điền tham số navi** — thay `{{file}}` bằng file workspace.
7. **Allowlist lệnh** — `.coderd/allow.txt` + deny mặc định (curl, rm -rf, sudo, …).
8. **Nhân bản đoạn chat** — nút menu hoặc `POST /v1/sessions/{id}/fork`.
9. **Tóm tắt ngữ cảnh** — `/tom-tat` ghi `.coderd/memory.md`; lịch sử dài được rút trước khi gọi 0.5B.
10. **UI mobile** — menu một dòng, nút X, không «PC online».
11. **Commit git thật** — `/commit` hoặc «ghi commit git» (không tự commit khi ghi file).
12. **Lint sau khi ghi** — ruff/py_compile/eslint (nếu có) trong `write_file`.
13. **Đổi tên đoạn** — nút ✎ + `PATCH /v1/sessions/{id}`.
14. **Ghim chip** — `/ghim`, `.coderd/pins.json`, chip trên UI.
15. **Xuất JSON** — «Xuất đoạn» + `GET …/export`.
16. **Chọn model** — `/model`, `.coderd/model.json` (7B chỉ khi đủ RAM).
17. **Tìm tài liệu** — `/doc`, RAG nhẹ trên `learn/*.md` (không PDF nặng).

## 9. Có thể học tiếp (hợp RAM, chưa làm)

| Tính năng | Tham khảo | Ghi chú |
| --- | --- | --- |
| Subagent song song | Cursor, Devin | không trên 2 vCPU / 1.9 GB |
| RAG upload PDF | AnythingLLM | Chỉ index `learn/*.md` đã có; PDF chưa làm |
| Lint tự động trong mọi kịch bản «ghi file» | Cline | Hiện chỉ khi tool `write_file` |

## 10. Không làm trên VPS này

- Tab / FIM GPU (Tabby, Copilot inline, Cursor Tab, Supermaven)
- Browser-agent (OpenHands, Devin cloud, computer use)
- Fine-tune trọng số 0.5B
- MCP đầy đủ, subagent song song, worktree nhiều agent
- Khóa API trả phí bắt buộc (ChatGPT, Claude, Gemini cloud)
- Scaffold full-stack từ một câu (Bolt, Lovable, v0) — khác mục tiêu «lệnh + kịch bản»

---

**Trên chat:** gõ `/thi-truong` (bảng đầy đủ) hoặc `/cong-cu` (tóm tắt). **Trong repo:** file này + `learn/cong-cu.md`.