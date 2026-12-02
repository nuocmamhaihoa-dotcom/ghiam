# Công cụ tương tự trên thị trường → coderd

Coderd không copy UI hay khóa API. Lấy đúng việc các sản phẩm độc lập đang làm, rồi chạy trên máy này với kho lệnh local và kịch bản tiếng Việt.

| Việc | Trên thị trường | Trong coderd |
| --- | --- | --- |
| Bản đồ repo, git diff, test | Aider, OpenCode | `/map`, «xem những file đã đổi», `/test` |
| Recipe / lệnh gạch chéo | Goose, Continue, Cline | `/cong-cu`, `/tim`, `/grep`, `/diff` |
| Tìm lệnh theo việc | navi, tldr, cheat.sh, howdoi | `/tim git commit`, «làm sao để …» |
| Tìm chữ trong code | Cody, Continue | `/grep tên_hàm`, tool `search_text` |
| Nói rồi chạy lệnh an toàn | Open Interpreter, sgpt | kịch bản `scene.py`, chỉ `is_safe` |
| Chat UI kiểu ChatGPT | Open WebUI, ChatGPT | `app/static/index.html`, chip phía dưới |
| API OpenAI-compatible | Continue, Cline, Kilo | `POST /v1/chat/completions` (Bearer) |
| CLI một câu | sgpt, Aider, Codex CLI | `python -m worker.ask "…"` |

Không làm trên máy 1.9 GB RAM:

- Tabby / Fill-In-the-Middle GPU
- OpenHands / browser-agent nặng
- Fine-tune trọng số 0.5B

Danh sách đầy đủ: `learn/thi-truong.md`. Gõ `/thi-truong`. Đã gắn `/plan` `/lam` `/undo` `/tiep` `/giai` `/tom-tat` và nhân bản đoạn chat.

Cách dùng: nói tiếng Việt, hoặc gõ slash. Cline/Continue trỏ `base_url` về `http://máy:8090/v1` và token cookie/Bearer.
