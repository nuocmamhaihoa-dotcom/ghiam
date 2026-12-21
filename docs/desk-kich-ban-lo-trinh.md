# Lộ trình xây kịch bản gọi chốt đơn (bảng + ghi âm Zoiper)

Tài liệu này mô tả cơ chế hiện tại trong hub **bàn gọi** (`/ban`) và lộ trình phát triển chuyên sâu, bám các sản phẩm telesale / conversation intelligence trên thị trường.

## Mục tiêu sản phẩm

1. **Kịch bản NV/AI gọi** — từng bước (mở đầu, xác nhận đúng người, chào bán, xử lý từ chối, chốt).
2. **Bảng khách trả lời** — mẫu câu khách (intent / từ khóa) gắn nhánh xử lý.
3. **Học từ ghi âm Zoiper** — upload file, nghe lại, tách lời thoại thành dòng bảng, chỉnh và kích hoạt.
4. **Chạy thật trên chiến dịch** — kịch bản đang bật dùng cho `Bắt đầu gọi điện` (AI voice / operator / luyện tập).

## Đã có (Pha 0 — nền tảng)

| Thành phần | Mô tả |
|-----------|--------|
| Bảng `desk_scripts`, `desk_script_rows` | Lưu kịch bản và từng dòng (phase, lời AI, mẫu khách, nhánh). |
| API `/v1/desk/scripts*` | Tạo, sửa bảng, kích hoạt, mẫu thị trường, tách từ ghi âm. |
| UI **Xây kịch bản gọi** trên `/ban` | Chọn kịch bản, sửa bảng, nghe ghi âm, tách kịch bản. |
| `GET /v1/calls/recordings/{id}/audio` | Tải/nghe file ghi âm đã upload (Zoiper export). |
| Kịch bản đang bật | `activeScriptId` trong cài đặt bàn gọi; **mở đầu** cuộc `close_order` lấy dòng `opening`. |
| Playbook | Dòng kịch bản đổ vào gợi ý AI (`playbook`) khi gọi và mô phỏng. |
| Mẫu thị trường | `tpl-chot-don-co-ban`, `tpl-goi-lai` (branching disposition kiểu dialer). |

### Luồng ghi âm Zoiper (hôm nay)

1. Trên máy Windows: Zoiper ghi âm cuộc gọi → export **.mp3** (và nếu có, file **.txt / .vtt** lời thoại).
2. Trên `/ban` → **Cửa hàng và dữ liệu phụ** hoặc panel kịch bản: upload file.
3. Nếu chỉ có audio: dán lời thoại vào ô trên bàn gọi, hoặc `POST /v1/calls/recordings/{id}/transcript`.
4. Bấm **Phân tích kho ghi âm**. Hệ thống chấm độ đủ lời thoại, tách bài học, và cắt đoạn giọng nhân viên. File chưa rõ vai thì duyệt trước khi dùng.
5. **Tách kịch bản** → hệ thống phân vai NV/Khách (`parse_turns`) → bảng chỉnh sửa → **Lưu bảng** → **Dùng kịch bản này**.
6. Cuộc gọi sau dùng bài học đã sẵn sàng cho câu giữ giá, câu chốt, và phát lại đoạn giọng nhân viên khi câu nói khớp. Giọng khách không được cắt vào kho giọng.

Placeholder trong lời AI: `{shop}`, `{name}`, `{product}`, `{price}`, `{phone}`.

## Tham chiếu thị trường (áp dụng dần)

| Nguồn / loại | Ý tưởng áp dụng |
|--------------|-----------------|
| **Five9 / Convoso / VICIdial** | Script theo bước, disposition (callback, no answer, DNC), progressive dialer đã có phần nền. |
| **Gong / Chorus / CallMiner** | Thư viện objection, highlight câu thắng/thua, điểm chất lượng script. |
| **Observe.AI / voice bot** | Intent khách → nhánh; ASR + confidence; A/B script. |
| **CRM telesale VN** | Giọng Bắc/Trung/Nam, khung giờ gọi, không giảm giá qua AI khi không được phép. |

## Lộ trình phát triển

### Pha 1 — Bảng dùng được hàng ngày (1–2 sprint)

- [ ] Editor: kéo thả thứ tự dòng, xóa dòng, duplicate dòng.
- [ ] Validate bảng trước khi kích hoạt (thiếu `opening`, placeholder sai).
- [ ] Preview một khách mẫu (điền SĐT/tên/sp/giá → nghe đọc TTS đoạn mở đầu).
- [ ] Gắn **toàn bộ hội thoại** `reply()` theo nhánh `phase` + so khớp `customerReplies` (không chỉ mở đầu).
- [ ] Versioning kịch bản (bản nháp / bản đang chạy / lịch sử).

### Pha 2 — Pipeline ghi âm Zoiper (2–3 sprint)

- [ ] UI dán transcript ngay trên bảng ghi âm; outcome (interested / declined / callback).
- [ ] Whisper / STT batch (tùy chọn, self-hosted hoặc API) khi chỉ upload mp3.
- [ ] Tự gán `phase` + `intent` bằng `classify_reply` + rules tiếng Việt.
- [ ] Đề xuất dòng **objection** vào thư viện playbook (đã có `learn_from_transcript`, mở rộng gắn script).
- [ ] Liên kết `recording_id` ↔ `script_id` (nguồn học, audit).

### Pha 3 — Chất lượng & chiến dịch (3–4 sprint)

- [ ] A/B hai kịch bản trên cùng cohort; báo cáo conversion theo script.
- [ ] Điểm script (độ dài, tỷ lệ chốt, vi phạm khung giờ / compliance).
- [ ] Export/import JSON kịch bản (backup, chia sẻ giữa shop).
- [ ] Đồng bộ disposition Zoiper webhook ↔ cập nhật lead + gợi ý dòng tiếp theo trong bảng.

### Pha 4 — AI voice đầy đủ (song song Pha 2–3)

- [ ] State machine script: `branchYes` / `branchNo` / intent → `step_key` tiếp theo.
- [ ] Objection library chung + override theo sản phẩm.
- [ ] Fine-tune gợi ý từ playbook + script (RAG nhẹ trên SQLite).
- [ ] Real-time barge-in theo từng bước script (đã có `bargeIn`, gắn theo phase).

## Bắt đầu làm ngay (checklist kỹ thuật)

1. Vào `/ban` → **Xây kịch bản** → **Mẫu thị trường** → **Dùng kịch bản này**.
2. Upload 3–5 file ghi âm Zoiper có `.txt` lời thoại → **Tách kịch bản** → chỉnh bảng → **Lưu**.
3. Chạy **Mô phỏng kịch bản** (7 tình huống) sau mỗi lần đổi bảng.
4. **Bắt đầu gọi điện** với chế độ AI voice; kiểm tra câu mở đầu khớp dòng `opening`.
5. Ghi issue Pha 1: `reply()` theo script graph (ưu tiên `objection` + `close`).

## API tham khảo nhanh

| Method | Path | Ý nghĩa |
|--------|------|---------|
| GET | `/v1/desk/scripts/templates` | Mẫu thị trường |
| GET/POST | `/v1/desk/scripts` | Danh sách / tạo (body: `templateId`, `recordingId`, `rows`) |
| GET | `/v1/desk/scripts/{id}` | Chi tiết bảng |
| PUT | `/v1/desk/scripts/{id}/rows` | Lưu toàn bộ bảng |
| POST | `/v1/desk/scripts/{id}/activate` | Bật cho chiến dịch |
| POST | `/v1/desk/recordings/{id}/to-script` | Tách từ transcript |
| GET | `/v1/calls/recordings/{id}/audio` | Nghe file (Bearer token) |

## Rủi ro & lưu ý

- **Zoiper không đưa audio vào trình duyệt** — AI voice vẫn dùng micro máy tính như hiện tại.
- **STT tiếng Việt** — chất lượng transcript quyết định chất lượng tách kịch bản; nên chuẩn hóa format `NV:` / `Khách:`.
- **Giá / giảm giá** — script không được tự ý giảm giá; giữ rule trong `call_close.py`.

---

*Cập nhật cùng PR bàn gọi — branch `cursor/ai-goi-chot-don-ad8d`.*