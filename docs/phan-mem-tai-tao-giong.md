# Phần mềm thị trường tái tạo và đọc giọng từ file ghi âm

Ngày khảo sát: 21 tháng 12 2026 (UTC+7). Học **cấu trúc và tính năng**. Không chép giọng, kịch bản, transcript hay danh sách khách của họ. Chỉ clone giọng **nhân viên đã đồng ý**. Cấm clone khách.

Ba cách tái tạo từ ghi âm (thị trường trộn tên, cần tách):

| Cách | Đầu vào | Đầu ra | Dùng khi gọi chốt đơn |
| --- | --- | --- | --- |
| **TTS clone** | Văn bản + file mẫu giọng | Câu mới cùng âm sắc | Câu chưa có clip NV |
| **Voice conversion** | Lời nói sẵn + mẫu giọng đích | Cùng lời, đổi tembre | Ít dùng lúc gọi (cần audio nguồn) |
| **Unit-select / phát clip** | Câu cần nói + kho WAV NV | Ghép đoạn thật | Ưu tiên nhất trên ghiam: nghe đúng người |

ghiam đang làm cả ba lớp an toàn: phát clip NV → ghép clip + TTS chỉnh cao độ → VieNeu clone khi có consent. Catalog dưới đây là phần mềm **cùng loại** (bán dịch vụ tái tạo/đọc) và **hỗ trợ** (model/API gắn vào).

---

## 1. Việt Nam — TTS / nhân bản từ ghi âm

| Sản phẩm | Cách từ file ghi âm | Tính năng gần | Ghi chú |
| --- | --- | --- | --- |
| [Vbee AIVoice — Nhân bản giọng](https://help.vbee.vn/huong-dan-su-dung/phien-ban-5.0/nhan-ban-giong) | Flash/Pro: ~10 giây; Chuyên nghiệp: ≥ 5 phút | Chỉ tiếng Việt; code-switching Việt–Anh ở Pro; API đọc văn bản; giới hạn số giọng theo gói | Công bố chân thực tới ~90% trên [FAQ](https://help.vbee.vn/docs/faq) |
| [VieNeu-TTS v3](https://github.com/pnnbao97/VieNeu-TTS) | Clip 3–8 giây, `ref_audio`, denoise sẵn | On-device; 48 kHz; streaming ~115 ms first audio | Apache-2.0 v3; **v4 proprietary** trên vieneu.io, không mã nguồn |
| [VinBase Product APIs](https://vinbase.ai/product-apis-asr-tts-nlp) | Trang sản phẩm ghi “bắt chước giọng nói chỉ với 5 giây tín hiệu” | TTS cảm xúc; on-cloud / on-prem; sinh trắc 16 kHz và tele-8 kHz | Doanh nghiệp, không self-serve công khai |
| [EverAI Voice Cloning](https://www.everai.vn/voice-cloning) | Tải 2–60 giây, lọc nhiễu, tạo giọng rồi TTS | Công bố ~95% giống | Công cụ tiêu dùng VN |
| FPT.AI Text to Speech | **Không clone** từ file của mình (kho 9 giọng có sẵn) | 3 miền; API ổn định | So sánh 6/2026: [FPT vs Vbee](https://giaiphapvideoai.vn/giong-noi-ai-tieng-viet/fpt-ai-text-to-speech-vs-vbee-ai-voice/) |
| Viettel AI | Clone zero-shot nội bộ (ViettelRoar / F5-TTS, VLSP 2025) | MOS/SMOS nghiên cứu; callbot Cyberbot | Không self-serve; [bài VLSP](https://aclanthology.org/2025.vlsp-1.14.pdf) |
| VAIS / VNPT Smart Voice | TTS + STT callbot | 3 miền, latency thấp | TTS kho giọng; clone tùy hợp đồng, không thấy form tự phục vụ |

---

## 2. Cloud quốc tế — clone từ recording rồi đọc văn bản

| Sản phẩm | Audio mẫu | Tính năng gần | Ghi chú (cuối 2026) |
| --- | --- | --- | --- |
| [ElevenLabs](https://thestudiodesk.com/blog/best-ai-voice-cloning-tools) | Instant: ~10 giây–2 phút; Pro: ≥ 30 phút (tốt 1–3 giờ) | 90+ ngôn ngữ; Voice Captcha bản Pro; mu-law 8 kHz cho điện thoại | v4 28/09/2026; Starter ~$6/tháng |
| [Cartesia Sonic](https://uncoverai.co/compare/elevenlabs-vs-cartesia/) | Instant ~10 giây (tới 60 giây giữ accent); Pro ≥ 30 phút | Latency thấp; voice agent | Clone từ gói Pro ~$5/tháng |
| [MiniMax Audio](https://www.zenfixai.com/best-ai-tools-for/voice) | Rapid ~10 giây | Speech 2.8; sound tags (cười); Voice Design từ mô tả | Rẻ; consent công khai yếu |
| [Inworld](https://www.bland.ai/blog/best-voice-cloning-for-phone-calls) | Instant ~3 giây; bản dài ≥ 10 phút (beta) | First audio công bố ~50 ms; mu-law | Gắn Pipecat / LiveKit / Vapi |
| [Fish Audio / OpenAudio](https://thestudiodesk.com/blog/best-ai-voice-cloning-tools) | 10 giây–vài phút | Đa ngôn ngữ; API | Community license: thương mại dưới ~$500k/năm, không làm dịch vụ clone cho người khác |
| [Speechify](https://www.toolworthy.ai/blog/best-voice-cloning-ai-tools) | 10–30 giây, &lt; 60 giây, &lt; 5 MB | `consent-challenges`: đọc câu động rồi nộp | Tách Reader (nghe) và API clone |
| [LOVO](https://www.zenfixai.com/best-ai-tools-for/voice) | ~60 giây | 500+ giọng + clone | Gói Pro |
| [Descript Overdub](https://knowara.com/ai-tools/voice/best-ai-voice-cloning-tools/) | ~10 phút script + xác minh | Sửa transcript → đọc lại đúng chỗ | Podcast/video, không phải dialer |
| [Murf](https://knowara.com/ai-tools/voice/best-ai-voice-cloning-tools/) | Rapid ~2 phút; Pro ~90 phút (Enterprise) | Timeline, dịch giữ tông | Clone khóa gói cao |
| WellSaid Labs | Enterprise, liên hệ sales | Brand voice khóa | Không self-serve upload |
| [Azure Custom Neural Voice](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/custom-neural-voice) | Studio + script + consent statement | Fine-tune, endpoint riêng | Limited access |
| [Amazon Polly CreateVoice](https://docs.aws.amazon.com/polly/latest/dg/custom-voices.html) | 1–10 file, mỗi 10 giây–15 phút, tổng ≤ 15 phút | Generative engine; 5–10 phút train | Preview; khác Brand Voice (đội Polly làm) |
| [Google Cloud Custom Voice](https://cloud.google.com/text-to-speech/custom-voice/docs/user-guide) | Bộ WAV + CSV + câu consent | Train tới 3 ngày; Instant Custom Voice | Deploy qua sales |
| Resemble AI | — | Chatterbox OSS MIT, watermark | [Studio Desk 07/10/2026](https://thestudiodesk.com/blog/best-ai-voice-cloning-tools): **ngừng bán clone thương mại**, chuyển detection |
| PlayHT / PlayAI | — | — | Meta mua 07/2025, API tắt cuối 2025 |
| Replica Studios | — | — | Đóng 2025 |

---

## 3. Gọi điện / voice agent — clone rồi nói trên đường dây

| Sản phẩm | Từ ghi âm | Tính năng gần bàn gọi |
| --- | --- | --- |
| [Bland Speech](https://www.bland.ai/blog/best-voice-cloning-for-phone-calls) | Instant ~10 giây; studio ≥ 30 phút + duyệt quyền | TTS train trên cuộc gọi; 8 kHz mu-law; barge-in WebSocket; clone nằm trong org |
| [Retell Clone Voice](https://docs.retellai.com/api-references/clone-voice) | Upload file; provider ElevenLabs / Cartesia / MiniMax / Fish / Inworld / platform | Checkbox consent; 1 file (Cartesia/MiniMax) hoặc tới 25 file (ElevenLabs); OpenAI bắt đọc câu consent |
| [Retell dashboard](https://docs.retellai.com/build/voice) | Một clip hội thoại sạch, không cần kịch bản cố định | Pace/energy trong mẫu = pace lúc gọi |
| Vapi | Không clone native: nối giọng đã clone ở ElevenLabs/Cartesia | Orchestrator cuộc gọi |
| ElevenLabs Agents | Clone Eleven rồi agent realtime | Studio mạnh hơn telephony |
| Rime | 30–60 phút, đặt hàng | Telephony LiveKit/Vapi |

Không đưa ghi âm ITY/Zoiper lên cloud này nếu chưa có hợp đồng và consent NV. Đường ghiam: clone **trên PC**, WAV render **lưu VPS**.

---

## 4. Local / mã nguồn mở — file WAV trên máy

| Model | Mẫu | Giấy phép (cần đọc đúng bản weights) | Tiếng Việt |
| --- | --- | --- | --- |
| [VieNeu-TTS v3](https://github.com/pnnbao97/VieNeu-TTS) | 3–8 giây | Apache-2.0 | Chuyên Việt; benchmark clone local cao |
| [VoxCPM2](https://github.com/OpenBMB/VoxCPM) | Clip ngắn; Ultimate = audio + transcript | Xem README | Có trong 30 ngôn ngữ, gồm Vietnamese |
| [GPT-SoVITS](https://git-homed.org/best/open-source-text-to-speech) | Zero-shot ~5 giây; fine-tune ~1 phút | MIT | WebUI cắt/ASR/train; tiếng Việt không phải lõi |
| [CosyVoice 3 / Fun-CosyVoice](https://www.femaleswitch.com/directories/tpost/open-source-voice-cloning-tools) | Zero-shot | Apache-2.0 code+weights | 9 ngôn ngữ; Việt cần đo |
| [OpenVoice V2](https://www.femaleswitch.com/directories/tpost/open-source-voice-cloning-tools) | Clip ngắn, 6 ngôn ngữ | MIT | Code ít cập nhật từ 04/2025 |
| [F5-TTS](https://teravoice.co/blog/open-source-voice-cloning-models/) | &lt; 12 giây + transcript | MIT code, **CC BY-NC weights** | Không thương mại với weights gốc |
| [IndexTTS 2.5](https://dev.to/furkangozukara/best-local-tts-voice-cloning-in-2026-with-indextts-25-omnivoice-and-auk-3ebo) | ~10 giây | Apache-2.0 (IndexTTS 2) | Emotion tách khỏi speaker |
| [Coqui XTTS / YourTTS / Tortoise](https://coqui-tts.readthedocs.io/en/latest/cloning.html) | `speaker_wav` (XTTS ~6 giây) | XTTS weights thường NC | Cache speaker id |
| [Chatterbox](https://thestudiodesk.com/blog/best-ai-voice-cloning-tools) | ~10 giây | MIT; watermark Resemble | 23 ngôn ngữ; CPU Nano |
| Fish Speech / OpenAudio S1 | Clip ngắn | Community / NC tùy checkpoint | Không làm SaaS clone cho người khác |
| Piper (vais1000) | **Không clone** — giọng kho | CC-BY khi dùng VAIS | Đang dùng trên ghiam khi chưa clone |

MOSS-TTS trên benchmark clone tiếng Việt điểm thấp hơn VieNeu/VoxCPM2 ([MLX listen](https://vanch007.github.io/mlx-tts-benchmarks/listen.html?case=clone_vi_same)).

---

## 5. Voice conversion — đổi tembre file có sẵn, không đọc chữ

| Sản phẩm | Từ ghi âm | Khác TTS clone |
| --- | --- | --- |
| [RVC](https://tasarim.ai/en/guides/ses-klonlama-nedir-nasil-yapilir-rehberi) | Train ~10 phút giọng sạch; realtime mic | Giữ nhịp/cảm xúc nguồn; MIT; &lt; 4 GB VRAM |
| so-vits-svc | Train lâu hơn, VRAM cao | Hát / cover |
| FreeVC | One-shot | Speech-to-speech |
| [iMyFone MagicMic](https://fr.imyfone.com/voice-tips/ai-voice-cloning/) | Import ~60 giây, đổi mic realtime | Discord/game; bản trả phí unlimited |
| HitPaw Edimakor | Import hoặc thu | 35+ ngôn ngữ, avatar |
| [TopMediai](https://www.topmediai.com/app/ai-voice-cloning/) | Instant 30–60 giây; High-Precision &gt; 3 phút | Video/podcast |
| FakeYou | Upload + F5/Seed-VC | Thư viện celebrity **không dùng** — rủi ro quyền |

Conversion **không** thay TTS lúc gọi (cần câu nguồn). Có thể học: tách vocal, train tembre NV từ giờ ghi âm sạch, rồi convert TTS Piper cho gần giọng hơn — vẫn cần consent.

---

## 6. Tính năng tương tự — học được cho ghiam

Không mua giọng hay kịch bản của họ. Học **cơ chế**:

### Từ file ghi âm thành giọng dùng được

1. **Cửa mẫu:** một người nói, không overlap, SNR cao, cắt 3–15 giây sạch (VieNeu/Eleven instant) hoặc 5–30 phút (Vbee Pro / Eleven Pro).
2. **Denoise chỉ cho clone**, giữ WAV gốc cho kho clip (đã làm trên PC lab).
3. **Transcript mẫu** (VoxCPM Ultimate, F5): lời đúng của đoạn reference.
4. **Bảng đọc có chủ đích:** số tiền, địa danh, câu hỏi, chốt — Azure/Retell khuyên ghi đúng phong cách lúc gọi.
5. **Một NV một hồ sơ** suốt cuộc gọi (prompt-consistency).
6. **Instant vs studio:** instant cho câu lẻ; fine-tune khi có ≥ 30 phút NV đồng ý.

### Đọc lúc gọi

7. **Ưu tiên clip thật** rồi mới clone (unit-select trên ghiam).
8. **Ghép slot:** khung WAV NV + TTS số/tên (Retell/Bland không công bố; đây là chỗ cửa hàng làm local).
9. **Pitch/rate/pause** theo median NV (Cartesia/Eleven chỉnh emotion; mình chỉnh asetrate).
10. **8 kHz / điện thoại:** Bland/Cartesia/Eleven xuất mu-law — học loudnorm và kiểm MOS trên loa Zoiper, không chỉ tai nghe studio.
11. **Barge-in** cắt TTS clone (Bland context id, MiniMax cancel).
12. **Speculative render** 2–3 câu nhánh trước (đã có hướng).
13. **Voicemail** khác giọng người nghe.

### An toàn và vận hành

14. **Consent có bằng chứng:** checkbox + (nếu clone nặng) đọc câu cố định (Speechify challenge, Azure/Google/OpenAI statement, Eleven Voice Captcha).
15. **Cấm clone khách** và giọng cộng đồng không rõ nguồn (FakeYou).
16. **Watermark** nếu model có (Chatterbox).
17. **Similarity check** clip gốc vs bản clone trước khi bật live (embedding / pitch).
18. **Rollback** kho giọng khi MOS giảm.
19. **Không đưa ghi âm khách lên API nước ngoài.**
20. **Giấy phép weights:** F5/XTTS/Fish thường NC — VieNeu v3 + clip bank + Piper là đường độc lập.

---

## 7. Ánh xạ sang phần mềm cửa hàng

| Việc thị trường | Trên ghiam |
| --- | --- |
| Upload 10 giây → clone cloud | PC cắt clip sạch → VieNeu local khi consent; không bắt buộc cloud |
| Professional 30 phút | Thu bảng đọc NV, lưu VPS `pc_research` / enrollments |
| Voice agent Bland/Retell | `/ban` + Zoiper; VPS phát clip/render |
| RVC realtime | Không thay TTS; không đổi giọng khách |
| Descript Overdub | Sửa transcript → render lại câu NV, không phải editor podcast |
| Vbee/FPT TTS kho | Fallback Piper vais1000 khi chưa có clip |
| Clone rồi gọi đơn mới | `voicePack` theo giá/sản phẩm đơn mới; bàn `/ban` phát `renderId` trước clip |

20 tính năng trên đã gắn local: `control_plane/voice_market.py`, API `/v1/calls/voice/market`, consent có câu đọc, cổng mẫu `/v1/calls/voice/gate`, xuất 8 kHz `/telephony`, MOS rollback, watermark `.wm.json`. Chốt đơn mới: `POST /v1/calls/sessions` (purpose `close_order`) tạo pack; `POST /v1/calls/sessions/{id}/voice-pack` gắn lại.

Nguồn chi tiết TTS/STT/dialer khác: `docs/nang-cap-8-lop-thi-truong.md`.
