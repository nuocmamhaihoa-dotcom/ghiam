# Nâng cấp 8 lớp đọc, nghe và tái tạo giọng — nghiên cứu thị trường

Ngày khảo sát: 21 tháng 12 2026 (UTC+7). Phạm vi: tám lớp đã làm trên PC lab của bàn gọi `/ban`. Học **cấu trúc** từ sản phẩm thị trường. Không chép kịch bản, giọng, transcript hay danh sách khách của họ.

Ba cột dùng xuyên suốt:

- **Cùng loại:** phần mềm cung cấp dịch vụ gần với lớp đó (voicebot, analytics, dialer, clone giọng).
- **Hỗ trợ:** công cụ, API hoặc mô hình gắn vào lớp đó mà không thay cả hệ thống.
- **Học được:** tính năng nên nâng cấp trên phần mềm của mình.

Không có một sản phẩm nào vừa chạy local trên PC cửa hàng, vừa tiếng Việt gọi điện, vừa cắt giọng nhân viên từ ghi âm ITY/Zoiper, vừa chốt đơn theo giá trên đơn. Thị trường tách thành bốn nhóm: voicebot tiếng Việt trên cloud, AI outbound quốc tế, conversation intelligence / QA, tổng đài telesales Việt Nam, cộng với mô hình mã nguồn mở.

Catalog riêng phần mềm **tái tạo và đọc giọng từ file ghi âm của mình** (TTS clone, voice conversion, unit-select, voice agent): `docs/phan-mem-tai-tao-giong.md`.

Tám lớp đang chạy:

| # | Lớp | Đã có trên ghiam |
| --- | --- | --- |
| 1 | STT / chép lời | faster-whisper hoặc Web Speech; mốc từ; WER; từ điển cửa hàng |
| 2 | Tách người nói / vai | pyannote nếu cài; stereo; VAD xen kẽ; barge-in |
| 3 | Phân tích sâu | làm sạch audio, SNR, pitch, intel score, AMD từ lời, objection |
| 4 | TTS | Piper / sherpa-onnx; đọc số và địa chỉ; cắt câu |
| 5 | Kho giọng NV | clip WAV, `agentId`, loudnorm, không clone khách |
| 6 | Khớp và phát | `normalize_for_match`, clip → TTS local → trình duyệt |
| 7 | Nghe live | `/v1/calls/listen` + MediaRecorder / Web Speech |
| 8 | Vận hành / an toàn | `.bat` PC, sync hub, DNC, chặn giảm giá, gitignore bí mật |

---

## 1. STT — chép lời tiếng Việt

### Đang có

PhoWhisper / faster-whisper khi cài `requirements-voice.txt`. Không có model thì Web Speech trên trình duyệt. Lưu mốc từ, độ tin, so WER với bản người sửa, từ điển tên hàng.

### Cách nâng cấp

1. Đổi backend theo máy: PhoWhisper-small trên CPU; `large-v3-turbo` hoặc PhoWhisper-medium trên GPU; sherpa-onnx Zipformer streaming cho live.
2. Fine-tune ASR trên transcript đã sửa của cửa hàng (số tiền, tên hàng, địa danh miền Nam/Bắc).
3. Hotword / biasing: ép nhận đúng tên sản phẩm, tên NV, phường xã.
4. Inverse text normalization: “chín chín nghìn” → `99000` trước khi khớp đơn.
5. Confidence theo từ: chỗ thấp thì hỏi xác nhận, không học vào playbook.
6. WhisperX: căn chỉnh wav2vec2 cho biên clip sát hơn.
7. Đo WER theo miền (Bắc/Trung/Nam), theo SNR, theo codec 8 kHz điện thoại.
8. Dual-pass: bản nhanh (tiny) lúc gọi, bản chậm (medium) lúc học sau cuộc gọi.
9. Punctuation và số: VAIS/VinBase chuẩn hóa tên, ngày, email, từ nước ngoài — học luật đó vào `vi_normalize.py`.
10. Không denoise trước STT nếu WER tăng (đã tách: clean cho diarize, gốc cho clip). Mở rộng A/B theo từng model denoise.

### Cùng loại

| Sản phẩm | Việc gần lớp 1 | Ghi chú |
| --- | --- | --- |
| [VAIS Speech-to-text](https://vais.vn/speech-to-text-core/) | ASR tiếng Việt 3 miền, nhiễu, chuẩn hóa số/tên/địa danh, cloud hoặc máy riêng | Độ chính xác công bố tới 95%, trễ ~0,5 s |
| [VinBase ASR / ViVoice](https://vinbase.ai/product-apis-asr-tts-nlp) | ASR đa vùng, WER công bố dưới 6%, latency ~0,3 s | Cloud / on-prem; gắn callbot |
| [VNPT Smart Voice STT](https://smartvoice.vnpt.vn/vi/usecase/speech-to-text) | STT cho callbot và voicebot | API nhà mạng |
| [Viettel AI STT](https://viettelai.vn/en/giai-phap/cyberbot) | STT ~95%, khử nhiễu, Bắc/Nam | Nằm trong Cyberbot |
| [FPT AI Engage](https://fpt.ai/products/fpt-ai-engage/) | Nghe tiếng Việt trong voicebot inbound/outbound | Hiểu ngôn ngữ công bố 92% trên case NVIDIA |
| [Deepgram Nova / Flux](https://deepgram.com/blog/real-time-voice-ai-stack-agents-architecture-guide.md) | Streaming STT + end-of-turn | Mạnh tiếng Anh; tiếng Việt cần đo |
| [AssemblyAI Universal streaming](https://www.assemblyai.com/docs/voice-agents/pipecat) | Partial ~307 ms, `SpeechStarted` barge-in | Cloud |
| [Zoiper Scribe](https://scribe.zoiper.com/en/zoiper-call-transcription) | Chép file ghi âm Zoiper 5 trên máy, tiếng Việt beta | Không gọi điện, chỉ transcript |

### Hỗ trợ

| Công cụ | Gắn vào lớp 1 |
| --- | --- |
| PhoWhisper (VinAI), 5 cỡ tiny–large, 844 giờ tiếng Việt | Model STT local |
| faster-whisper / WhisperX | Engine + mốc từ |
| sherpa-onnx Zipformer `vi-2025-04-20` | Streaming on-device |
| [vntts](https://pypi.org/project/vntts/) | Gói Piper TTS + Zipformer STT |
| Qwen3-ASR, Parakeet, Nemotron ASR | Chỉ dùng nếu có tiếng Việt; đo WER trước |
| Callio / OMICall / StringeeX speech-to-text | Nguồn transcript sẵn nếu đổi tổng đài |

### Tính năng học được (đủ danh sách)

- Chép lời file 8 kHz điện thoại (ITY/Zoiper), không chỉ 16 kHz sạch.
- Nhận 3 miền và giọng lớn tuổi / nhỏ tuổi.
- Hotword tên hàng, combo, đơn vị (chai, thùng, lít).
- ITN số tiền, số điện thoại, ngày giao.
- Confidence từng từ + ngưỡng hỏi lại.
- WER nội bộ theo NV, theo miền, theo SNR.
- Dual-pass realtime vs offline.
- Chuẩn hóa dấu câu, viết tắt (Q.1, P.Bến Nghé).
- Từ điển sửa tay: cặp “máy nghe / người sửa”.
- Language pin `vi` để không nhảy sang tiếng Trung/Anh ở câu ngắn.
- Hallucination guard: đoạn im lặng không bị chép thành câu.
- Xuất VTT/SRT/JSON word-level để cắt clip.
- Đo latency P50/P95 lúc live (mục tiêu dưới 400 ms transcript lag).

---

## 2. Tách người nói và gán vai

### Đang có

pyannote nếu cài; không thì kênh stereo; không thì VAD xen kẽ. Gán NV = người mở máy. Barge-in hủy phát.

### Cách nâng cấp

1. pyannote `community-1` (v4, 2025) thay 3.1: đếm speaker và gán vai tốt hơn.
2. NVIDIA NeMo Sortformer streaming 4spk-v2.1 cho live (tối đa 4 người, thương mại CC-BY-4.0).
3. Enrollment: mẫu giọng NV đã đồng ý → gắn tên, không chỉ “Speaker 1”.
4. Stereo/kênh tổng đài: ưu tiên kênh NV/khách hơn model khi file 2 kênh.
5. Overlap: đánh overlapSec; không cắt clip đoạn chồng tiếng.
6. Role rules: NV nói dài hơn, khách trả lời ngắn; người duyệt khi `needs_review`.
7. Speaker change event cho barge-in (không chờ hết câu TTS).
8. Voiceprint NV để loại file nhầm máy lẻ.

### Cùng loại

| Sản phẩm | Việc gần lớp 2 |
| --- | --- |
| [pyannote community-1](https://www.pyannote.ai/blog/community-1) | Diarization offline, giảm nhầm speaker |
| [NVIDIA Sortformer](https://docs.nvidia.com/nemo/speech/latest/asr/speaker_diarization/intro.html) | Streaming, 4 speaker |
| [WhisperX](https://acta.ai/blogs/whisperx-vs-pyannote-local-speaker-diarization) | ASR + align + pyannote |
| [Zoiper Scribe](https://scribe.zoiper.com/en/zoiper-call-transcription) | Tới 4 nhãn speaker trên file Zoiper |
| VinBase voice biometrics | Nhận người nói 16 kHz và tele-8 kHz, công bố ~92% |
| VNPT Voice identification | Xác thực giọng trên callbot |

### Hỗ trợ

- pyannote.audio 3.1 / community-1 (HF gated).
- NeMo cascaded: MarbleNet VAD + TitaNet embedding + clustering (không giới hạn số speaker như Sortformer).
- Stereo split ffmpeg khi ITY/Zoiper ghi 2 kênh.
- Silero VAD / Picovoice Cobra: phát hiện ai đang nói trước khi gán vai.

### Tính năng học được

- DER (diarization error) đo trên 30 file cửa hàng đã gán tay.
- Enrollment NV, cấm enrollment khách.
- Overlap detection và bỏ clip chồng.
- Channel-aware: trái = NV, phải = khách khi stereo.
- Re-identification giữa nhiều file cùng NV.
- Live speaker-turn cho barge-in dưới 200 ms.
- `needs_review` khi model và luật vai lệch nhau.
- Tách 3 người (NV, khách, người nhà) — Sortformer tối đa 4.
- Không học giọng hộp thư / IVR nhà mạng vào kho NV.

---

## 3. Phân tích sâu ghi âm

### Đang có

ffmpeg silencedetect, energy VAD, SNR clip vs noise floor, pitch/jitter/shimmer, phổ, stereo, AMD nhãn từ lời, objection topics, buying signals, sentiment ngắn, unanswered questions, scorecard 10 tiêu chí, HTML `bao-cao.html`. Denoise chỉ cho STT/diarize; SNR đo trên file gốc.

### Cách nâng cấp

1. Scorecard kiểu Gong/Observe: mỗi điểm gắn timestamp transcript (bằng chứng).
2. Talk-to-listen ratio, độc thoại dài, competitor mention, missed close.
3. Real-time guidance kiểu Balto/Cresta/CallMiner RealTime: gợi ý lúc gọi, không chỉ sau.
4. AMD từ tín hiệu (beep, SIT, greeting máy) chứ không chỉ lời — học VICIdial `AMDSTATUS` / VM Hunter / AMDY.
5. Topic clustering đa cuộc gọi (giá, giao, hạn dùng, đối thủ).
6. A/B kịch bản theo `script_id` × tỷ lệ chốt.
7. Redaction PII trước khi lưu playbook (đã che SĐT; thêm CMND, địa chỉ đầy đủ nếu cần).
8. Emotion/sentiment đa lớp (bực, vội, thân thiện) để chọn tốc độ TTS.
9. Auto-QA 100% cuộc gọi, không lấy mẫu.
10. Root-cause: cuộc thua vì giá / sai người / AMD / STT sai.

### Cùng loại

| Sản phẩm | Việc gần lớp 3 |
| --- | --- |
| [Gong](https://agnost.ai/blog/best-ai-call-analytics-tools/) | Talk ratio, objection, competitor, buying signal, scorecard, deal risk |
| [Observe.AI](https://agnost.ai/blog/best-ai-call-analytics-tools/) | Auto QA 100%, intent/sentiment, evidence trên transcript |
| [CallMiner Eureka](https://callminer.com/compare/callminer-vs-observe-ai) | Coach scoring, RealTime, redaction, emotion |
| [Zoom Revenue Accelerator](https://www.zoom.com/en/products/conversation-intelligence/) | Sales Assist live, playbook, scorecard |
| [Balto](https://www.balto.ai/blog/best-ai-tools-for-real-time-agent-assist-on-sales-calls-2026/) | Prompt dưới 1 giây lúc gọi |
| [Cresta](https://www.balto.ai/blog/best-ai-tools-for-real-time-agent-assist-on-sales-calls-2026/) | Học từ cuộc gọi NV giỏi, prompt live |
| FPT AI Engage Analytics | Dashboard callbot |
| VinBase ViVoice Analytics | Call metrics, callbot performance |
| Viettel Cyberbot reporting | Chiến dịch, chất lượng cuộc gọi |
| Callio AI speech-to-text + báo cáo | Team nhỏ VN |

### Hỗ trợ

- [RNNoise](https://www.enterprisebot.ai/blog/noise-cancellation-for-voice-ai-comparing-options), DeepFilterNet3, NVIDIA Maxine, Krisp: denoise. **Không** luôn gắn vào STT — Krisp từng làm WER tệ hơn khi denoise xong mới chép lời.
- Silero VAD / Cobra: endpointing.
- ffmpeg `silencedetect`, `loudnorm`, `afftdn` (đã dùng).
- VICIdial `res_amd`, [AMDY](https://amdy.io/docs/integrations/vicidial), [VM Hunter](https://vmhunter.com/blog/vicidial-amd-setup-guide-replacing-built-in-detector): AMD tín hiệu. False positive built-in ~15–20% trên list dân sự.

### Tính năng học được

- Talk ratio NV/khách; cảnh báo độc thoại > 30–45 giây.
- Objection taxonomy theo sản phẩm (đắt, hỏi người nhà, đang dùng hàng khác, giao chậm, không tin).
- Buying signal: hỏi giao, hạn dùng, đổi trả, số lượng.
- Unanswered question list.
- Scorecard có evidence timestamp.
- So NV giỏi vs trung bình (Gong coaching).
- AMD: HUMAN / MACHINE / CALLGUARD / DISCONNECT / BEEP / SILENCE.
- Voicemail-drop sau beep (nếu cửa hàng muốn để lời).
- Sentiment + emotion; đổi tốc độ và độ dài câu.
- Missed close / missed upsell.
- Competitor mention (thương hiệu nước mắm khác).
- Compliance: đọc giá đúng đơn, không giảm giá, tôn trọng DNC.
- Redact PII.
- Topic trends theo tuần.
- A/B script_id.
- Disposition hygiene: không gộp “không nghe” với “không mua”.
- Screen/recording quality flags (clipping, SNR thấp).
- Real-time next-best-line (Balto) trên bàn `/ban`.
- Persona khách (FPT Nemotron-Personas-Vietnam): kiên nhẫn, vùng, tốc độ — chỉ từ dữ liệu cửa hàng + giả định tổng hợp, không bịa hồ sơ người thật.

---

## 4. TTS — đọc thành tiếng

### Đang có

Piper `vi_VN-vais1000-medium` qua sherpa-onnx; không có model thì `speechSynthesis`. `vi_normalize` đọc số/địa chỉ. Cắt câu. Fallback clip → TTS local → trình duyệt.

### Cách nâng cấp

1. Nhiều giọng vùng Bắc/Trung/Nam (FPT 100+ voices, VNPT/Viettel/Vbee).
2. SSML: tốc độ, pause sau câu hỏi, nhấn giá.
3. Streaming TTS first-byte < 200 ms (VieNeu ~115 ms trên GPU).
4. Pre-render toàn bộ dòng kịch bản đang bật thành WAV.
5. Emotion / style: thuyết phục telesales khác giọng IVR (FPT NVIDIA case).
6. Fine-tune Piper 1–2 giờ giọng NV đã đồng ý.
7. FST + lexicon mở rộng (viết tắt, combo, đơn vị).
8. Watermark / content_guard nếu dùng VieNeu clone.
9. Đo MOS / similarity trước khi bật giọng mới.

### Cùng loại

| Sản phẩm | Việc gần lớp 4 |
| --- | --- |
| [Vbee](https://vbee.vn/en) | TTS cảm xúc, 3 miền, clone vài phút, API, callbot ngân hàng/telco |
| [FPT AI Engage voices](https://fpt.ai/products/fpt-ai-engage/) | 100+ giọng Việt, inbound/outbound/telesales |
| [VNPT Smartbot TTS](https://vnpt.vn/doanh-nghiep/san-pham-dich-vu/phan-mem-giai-phap-ho-tro-cham-soc-tu-van-khach-hang-vnpt-smartbot/) | Nam/nữ, 3 miền, đọc sách/báo, giọng MC |
| [Viettel AI TTS](https://viettelai.vn/en/giai-phap/cyberbot) | Tự nhiên ~95% |
| [VinBase TTS](https://vinbase.ai/product-apis-asr-tts-nlp) | Ngữ điệu/cảm xúc, cloud hoặc on-prem |
| [ElevenLabs Agents](https://www.plivo.com/blog/ai-auto-dialer-software-for-outbound-sales/) | Giọng rất thật, batch outbound; cloud, tiếng Việt cần đo |
| Piper / sherpa-onnx | Local CPU, một giọng/file |

### Hỗ trợ

- VieNeu-TTS v3 Turbo Apache-2.0 on-device; v4 proprietary API clone gần gốc — chỉ dùng giọng NV đã đồng ý.
- F5-TTS-Vietnamese (MIT code; kiểm tra trọng số).
- `vietnamese_tn.fst`, `lexicon-vi.txt`.
- espeak-ng `-v vi` khi train Piper.
- Cartesia / Kokoro / StyleTTS2: đo tiếng Việt trước khi nạp.

### Tính năng học được

- Giọng theo vùng khách.
- Đọc giá, phần trăm, ngày, giờ, số nhà.
- Pause sau câu hỏi = `waitAfterQuestionSec` học từ ghi âm.
- Câu ngắn, một ý một hơi.
- Pre-render kịch bản.
- Streaming chunk khi câu dài.
- Voice rate lấy từ NV thắng.
- Fallback chuỗi clip / local / browser (đã có).
- MOS listening test nội bộ.
- Không đọc số điện thoại khách thành tiếng trên loa văn phòng nếu có người cạnh.
- Style telesales (nhiệt) khác style xác nhận đơn (rõ, chậm).

---

## 5. Kho giọng nhân viên (tái tạo)

### Đang có

Cắt clip NV, `agentId`, loudnorm + fade, chọn clip chất lượng. Không clone khách. Cửa SNR/quality.

### Cách nâng cấp

1. Zero-shot clone giọng NV từ 3–8 giây sạch (VieNeu / F5 / Vbee) **chỉ khi NV đồng ý bằng văn bản**.
2. LoRA / fine-tune Piper trên 30 phút–2 giờ giọng NV.
3. Multi-speaker bank: mỗi NV một hồ sơ pitch/RMS/rate.
4. Prompt-consistency: cùng NV suốt một cuộc gọi.
5. Similarity check clip gốc vs TTS (pitch, MFCC, embedding).
6. Versioned bank theo ngày; rollback nếu MOS giảm.
7. Consent log: ai, ngày, phạm vi dùng.
8. Không dùng giọng người nổi tiếng / giọng cộng đồng không rõ nguồn.

### Cùng loại

| Sản phẩm | Việc gần lớp 5 |
| --- | --- |
| [Vbee Voice Cloning](https://vbee.vn/en/voice-cloning) | Clone vài phút, công bố ~90% giống |
| [VieNeu-TTS](https://github.com/pnnbao97/VieNeu-TTS) | Clone 3–8 s on-device v3; v4 API gần gốc, không mã nguồn |
| [VinBase](https://vinbase.ai/product-apis-asr-tts-nlp) | Bắt chước giọng 5 giây |
| [ElevenLabs](https://startupik.com/best-ai-voice-agent-platforms-2026-retell-vs-vapi-bland/) | Clone thương mại mạnh; cloud |
| Bland style-transfer | Outbound + clone trên platform của họ |

### Hỗ trợ

- Box XV (15/11/2026): bảng 6 cách train TTS/clone trên PC, VRAM và dữ liệu.
- Coqui / XTTS-v2: kiểm tra giấy phép và tiếng Việt.
- ffmpeg loudnorm, fade (đã có).

### Tính năng học được

- Hồ sơ NV: pitch median, rate, RMS, miền.
- Clip sạch: SNR, không overlap, không khách.
- Consent + hạn dùng.
- Clone chỉ câu chưa có clip.
- Similarity threshold trước khi bật.
- Một cuộc gọi một `agentId`.
- Thu bảng đọc: số, địa danh, mở đầu, chốt, từ chối.
- Watermark nếu model hỗ trợ.
- Cấm customer-voice trong mọi nhánh code.
- Backup bank trước khi sync hub.

---

## 6. Khớp câu và phát khi gọi

### Đang có

Jaccard rồi `normalize_for_match` ngưỡng 0,62. Ưu tiên clip chất lượng. Slot số/tên. Barge-in hủy Audio + SpeechSynthesis.

### Cách nâng cấp

1. Embedding semantic (câu gần nghĩa, khác chữ).
2. Slot-fill: khung WAV NV + TTS số/tên/địa chỉ ghép (concat hoặc clone).
3. Chọn clip theo phase (opening/offer/close) + outcome thắng.
4. Speculative TTS: render sẵn 2–3 nhánh có thể tới.
5. Barge-in 2 lớp: media (cắt loa) + logic (hủy TTS/LLM) — Picovoice/Pipecat.
6. Nhật ký `clipId` / `tts` từng lượt.
7. Warm transfer: tóm tắt cho người khi `handoff`.
8. Voicemail drop khác kịch bản người nghe.

### Cùng loại

| Sản phẩm | Việc gần lớp 6 |
| --- | --- |
| [Bland / Retell / Vapi](https://www.plivo.com/blog/ai-auto-dialer-software-for-outbound-sales/) | Pathways/script, voicemail, warm transfer, batch |
| [FPT AI Conversation](https://fpt.ai/products/fpt-ai-engage/) | Bước, biến, nhảy bước, chuyển người |
| Five9 Script Designer, Convoso, VICIdial | Nhánh theo câu trả lời |
| [Voiceflow / Botpress / Rasa](https://futurepicker.com/en/botpress-alternatives-b2b-saas-teams-2026/) | Flow builder, NLU, stories |
| Balto / Cresta | Next line lúc gọi |

### Hỗ trợ

- Pipecat Smart Turn v3, LiveKit, AssemblyAI SpeechStarted.
- Rasa CALM: NLU tách khỏi luồng nghiệp vụ (giá vẫn lấy từ đơn).
- Embedding nhỏ tiếng Việt (PhoBERT) để khớp gần nghĩa local.

### Tính năng học được

- Khớp tuyệt đối → Jaccard → normalize số → embedding.
- Template slots `{name}{product}{price}`.
- Phase-aware clip pick.
- Outcome-aware: ưu tiên cuộc `ordered`.
- Barge-in latency (âm tiết khách → im loa).
- Backchannel ignore (“ừ”, “dạ”) không cắt TTS nếu chưa phải lượt.
- Speculative render nhánh.
- Handoff summary.
- Voicemail script riêng.
- Không phát clip cuộc thua / clip giảm giá.

---

## 7. Nghe khách lúc gọi

### Đang có

`POST /v1/calls/listen` STT local nếu có; không thì Web Speech + MediaRecorder. Im lặng `silenceSeconds`. Xác nhận khi không chắc.

### Cách nâng cấp

1. WASAPI loopback: nghe **đường dây Zoiper**, không chỉ micro phòng ([AI Record](https://ducnguyen.vn/ai-record/), [live-audio-transcription](https://github.com/Pazran/live-audio-transcription), [Zoiper Scribe live](https://scribe.zoiper.com/en/transcribe-zoom-meetings)).
2. Streaming ASR (sherpa-onnx / Zipformer / Deepgram Flux) + semantic end-of-turn.
3. Endpointing 3 lớp: VAD + transcript hoàn chỉnh + ngưỡng “đang đọc số thì chờ lâu hơn”.
4. Partial intent: phân loại ý khi khách còn nói dở.
5. Echo cancellation: không barge-in vào chính TTS.
6. Context-dependent silence: hỏi địa chỉ chờ lâu hơn hỏi có/không.
7. Pin language `vi`.
8. Số điện thoại / số lượng / giờ giao ưu tiên nhận.

### Cùng loại

| Sản phẩm | Việc gần lớp 7 |
| --- | --- |
| Zoiper Scribe live capture | Mic + loopback, speaker labels |
| AI Record (ducnguyen.vn) | WASAPI + faster-whisper tiếng Việt |
| Deepgram Flux | STT + turn detection một model |
| AssemblyAI realtime agent | SpeechStarted, min/max turn silence |
| Picovoice Cheetah + Cobra | On-device STT + VAD |
| FPT/Viettel/VNPT/VinBase callbot | Nghe live trên tổng đài họ |
| Retell (~600 ms reply) / Bland / Vapi | Voice agent outbound live |

### Hỗ trợ

- Windows WASAPI loopback, không cần Stereo Mix.
- Silero VAD, WebRTC VAD, Cobra.
- VB-Audio Cable / virtual cable nếu Zoiper không lộ loopback.
- ITY recording chỉ **sau** cuộc gọi — không thay live.

### Tính năng học được

- Nguồn audio: Zoiper record folder watcher + live loopback.
- Streaming partials trên UI bàn gọi.
- Semantic EOT vs timeout cố định.
- Adaptive silence theo slot (số, địa chỉ, có/không).
- Echo / AEC.
- False barge-in rate đo trên 50 cuộc.
- Hỏi lại một câu khi confidence thấp.
- Không chốt đơn khi STT số lượng không chắc.
- Interruptible listen trong lúc TTS.
- Fallback Web Speech nếu model local lỗi.

---

## 8. Vận hành PC, hub, an toàn

### Đang có

`CHAY-PHAN-TICH-GHI-AM.bat`, `pc-call-lab.json` gitignore, sync hub thay clip, DNC, chặn `giam gia` / `bot gia`, không commit mật ITY.

### Cách nâng cấp

1. Folder watcher Zoiper/ITY: file mới → hàng đợi phân tích (Scribe pattern).
2. GPU queue + SHA256 skip file cũ (đã có hướng).
3. Campaign windows, retry, branded CLI — học Retell/VICIdial/Five9/Convoso.
4. Preview / progressive / predictive dialer — học StringeeX; Zoiper vẫn click-to-call.
5. Consent + DNC + opt-out giữa cuộc (FCC/TCPA với AI voice ở Mỹ; Việt Nam: tôn trọng dừng gọi, giờ gọi).
6. Audit: ai duyệt clip, ai bật kịch bản.
7. Secrets: ITY chỉ env trên PC, không VPS.
8. Backup `data/pc-voice-lab` và `calls.db`.
9. Observability: số file/ngày, WER, tỷ lệ clip đạt cửa.
10. Human handoff queue.

### Cùng loại

| Sản phẩm | Việc gần lớp 8 |
| --- | --- |
| [VICIdial](https://vicifast.com/blog/use-vd-amd-agi) | AMD, disposition, retry, DNC, self-host |
| [Five9 / Convoso](https://vicistack.com/compare/convoso-vs-five9/) | Cloud dialer, AMD, campaign |
| [Callio, OMICall, StringeeX, Alohub, FPT ONCALL](https://alohub.vn/top-phan-mem-telesale-viet-nam/) | Telesales VN, ghi âm, IVR, báo cáo |
| [Retell / Vapi / Bland](https://www.open.cx/blog/best-ai-outbound-calling-software) | Batch, DNC, calling window, CRM write-back |
| FPT/Viettel/VNPT/VinBase platforms | Vận hành callbot 24/7, hàng nghìn cuộc đồng thời |

### Hỗ trợ

- Zoiper 5 Pro recording (Scribe cần Pro để có file).
- ITY `cms-report.ity.vn` / `be-report.ity.vn`: tải từ PC Việt Nam, không từ VPS cloud.
- Gitignore, env, không log token.
- Rasa/Voiceflow: chỉ học flow, kịch bản vẫn dữ liệu cửa hàng.

### Tính năng học được

- Watcher thư mục ghi âm.
- Idempotent job theo hash.
- Campaign: giờ, max attempts, retry, wrap-up.
- Disposition chuẩn: `interested` `ordered` `declined` `callback` `no_answer` `voicemail` `busy` `stopped` `handoff`.
- DNC + opt-out giữa cuộc.
- Consent giọng NV.
- Audit duyệt playbook.
- Sync một chiều PC → hub clip đã lọc.
- Không mật khẩu ITY trên git/VPS.
- Báo cáo HTML + CSV.
- Health: STT/TTS ready, disk, GPU.
- Rollback kịch bản / voice bank.
- Handoff + tin nháp SMS/Zalo (không tự gửi trừ khi người bấm).
- Giữ giá; chặn giảm giá ở extract + play + TTS.

---

## Ma trận sản phẩm × 8 lớp

Ký hiệu: **C** = cùng loại (làm gần đủ lớp), **H** = hỗ trợ (gắn được), **—** = không dùng trực tiếp. Không copilot nội dung của họ.

| Sản phẩm | 1 STT | 2 Diar | 3 Phân tích | 4 TTS | 5 Clone NV | 6 Khớp/phát | 7 Live | 8 Vận hành |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| FPT AI Engage / Conversation | C | H | C | C | H | C | C | C |
| VinBase ViVoice | C | H | C | C | C | C | C | C |
| Viettel Cyberbot | C | — | C | C | — | C | C | C |
| VNPT Smartbot / Smart Voice | C | H | H | C | — | C | C | C |
| VAIS STT | C | — | — | — | — | — | H | H |
| Vbee | H | — | — | C | C | H | H | H |
| Bland / Retell / Vapi | H | — | H | H | H | C | C | C |
| ElevenLabs Agents | — | — | — | C | C | H | H | H |
| Gong | H | H | C | — | — | — | — | H |
| Observe.AI | H | H | C | — | — | H | H | H |
| CallMiner | H | H | C | — | — | H | C | H |
| Balto / Cresta / Zoom RA | H | — | C | — | — | C | C | H |
| VICIdial | — | — | H AMD | — | — | C | — | C |
| Five9 / Convoso | — | — | H AMD | — | — | C | — | C |
| Callio / StringeeX / OMICall / ONCALL | H | — | H | — | — | — | — | C |
| Zoiper + Scribe | H | H | — | — | — | — | C | H |
| PhoWhisper / faster-whisper / WhisperX | H | H | — | — | — | — | H | — |
| pyannote / NeMo Sortformer | — | H | — | — | — | — | H | — |
| Piper / sherpa-onnx / vntts | H | — | — | H | H | H | — | — |
| VieNeu-TTS / F5-TTS-VI | — | — | — | H | H | H | — | — |
| RNNoise / DeepFilterNet / Maxine / Krisp | H | — | H | — | — | — | H | — |
| Deepgram / AssemblyAI / Picovoice | H | — | — | — | — | H | C | — |
| Voiceflow / Botpress / Rasa | — | — | — | — | — | C | — | H |
| FPT Nemotron-Personas-Vietnam | — | — | H | H tông | — | H | — | — |

---

## Danh sách phẳng: mọi tính năng có thể nâng cấp / học

Gộp từ 8 lớp, bỏ trùng. Đánh dấu **đã có** nếu pipeline hiện tại đã làm.

### Nghe và chữ

1. STT local tiếng Việt file điện thoại 8 kHz — **đã có hướng**
2. STT streaming live dưới 400 ms
3. Mốc từng từ — **đã có**
4. Confidence từng từ
5. WER nội bộ theo miền / SNR / NV — **đã có khung**
6. Hotword tên hàng / NV / địa danh
7. ITN số tiền, SĐT, ngày
8. Language pin `vi` — **đã có**
9. Dual-pass realtime vs offline
10. Hallucination / silence guard
11. Từ điển sửa tay máy↔người
12. WhisperX alignment
13. Fine-tune ASR trên transcript cửa hàng

### Vai và lượt nói

14. pyannote community-1
15. Sortformer streaming
16. Enrollment giọng NV
17. Stereo channel-aware — **đã có**
18. Overlap detection
19. Live speaker-turn barge-in — **đã có hủy phát**
20. DER đo trên bộ vàng
21. Tách hộp thư / IVR khỏi NV
22. Re-ID NV giữa các file

### Audio và đường dây

23. Denoise có A/B WER (không mù) — **đã tách clean vs gốc**
24. RNNoise / DeepFilterNet / Maxine tùy máy
25. SNR, clipping, loudness — **đã có**
26. Pitch, jitter, shimmer — **đã có**
27. AMD HUMAN/MACHINE/CALLGUARD/DISCONNECT/BEEP
28. Voicemail drop sau beep
29. Echo cancellation lúc live
30. WASAPI loopback Zoiper
31. Folder watcher ghi âm mới

### Hiểu ý và chấm điểm

32. Intent đồng ý / từ chối / callback / DNC / sai người — **đã có classify_reply**
33. Objection taxonomy theo sản phẩm — **đã có chủ đề**
34. Buying signals — **đã có**
35. Sentiment / emotion
36. Unanswered questions — **đã có**
37. Talk ratio / độc thoại — **đã có intel**
38. Scorecard + evidence timestamp
39. Auto-QA 100%
40. So NV giỏi vs trung bình
41. Competitor mention
42. Missed close
43. Topic trends tuần
44. A/B `script_id`
45. Persona tốc độ/vùng (synthetic, không bịa PII)
46. Real-time next-best-line trên `/ban`

### Nói

47. Piper local — **đã có**
48. Nhiều giọng / 3 miền
49. SSML pause / rate
50. Streaming first-byte TTS
51. Pre-render kịch bản — **đã có hướng**
52. Đọc số / địa chỉ — **đã có**
53. Style telesales vs xác nhận
54. Fine-tune Piper giọng NV
55. VieNeu/F5 clone có consent
56. MOS / similarity gate
57. Fallback clip → local → browser — **đã có**

### Kho giọng

58. Cửa SNR/quality — **đã có**
59. `agentId` — **đã có**
60. loudnorm + fade — **đã có**
61. Consent log
62. Bảng đọc số/địa danh
63. Versioned bank + rollback
64. Cấm giọng khách — **đã có**
65. Một cuộc một giọng

### Khớp và cuộc gọi

66. Jaccard + normalize — **đã có**
67. Embedding gần nghĩa
68. Slot-fill khung + TTS biến
69. Phase + outcome clip pick — **một phần**
70. Speculative TTS nhánh
71. Barge-in media + logic
72. Ignore backchannel
73. Handoff summary
74. Voicemail script
75. Nhật ký clip/tts — **một phần**

### Live

76. `/v1/calls/listen` — **đã có**
77. Loopback đường dây
78. Semantic end-of-turn
79. Adaptive silence theo slot
80. Partial intent
81. Hỏi lại khi không chắc — **đã có**
82. Đo false barge-in

### Vận hành và an toàn

83. PC `.bat` lab — **đã có**
84. Sync hub clip lọc — **đã có**
85. Gitignore bí mật — **đã có**
86. DNC + giờ gọi — **đã có khung**
87. Chặn giảm giá — **đã có**
88. Disposition chuẩn — **đã có**
89. Campaign retry / wrap-up — **đã có khung**
90. Predictive/preview dialer (nếu bỏ click Zoiper)
91. Audit duyệt
92. Health STT/TTS/disk
93. Backup lab
94. CRM write-back đơn nháp
95. Opt-out giữa cuộc
96. Không tự gửi SMS/Zalo
97. Giấy phép model (Piper CC-BY, VieNeu Apache, pyannote HF, VietTTS NC)
98. Không clone khách, không giọng nổi tiếng
99. ITY tải từ PC VN, không VPS SSL-timeout
100. Người duyệt trước khi câu vào playbook — **đã có hướng**

---

## Nên làm tiếp trên phần mềm mình (không mua cả platform)

Thứ tự gợi ý, mỗi bước học cấu trúc ở trên, dữ liệu vẫn của cửa hàng:

1. Watcher thư mục Zoiper/ITY + WASAPI loopback (lớp 7+8) — nghe đúng đường dây.
2. pyannote community-1 + enrollment NV (lớp 2) — clip sạch hơn.
3. AMD tín hiệu (lớp 3+8) — bớt học hộp thư.
4. Scorecard có timestamp + objection taxonomy đầy đủ (lớp 3) — như Gong/Observe nhưng local.
5. Embedding khớp câu + slot-fill (lớp 6).
6. Streaming ASR + semantic EOT (lớp 7).
7. Piper fine-tune hoặc VieNeu clone **chỉ giọng NV đã đồng ý** (lớp 4–5).
8. Next-best-line trên `/ban` (Balto) từ playbook đã duyệt (lớp 3+6).

Mua API cloud (FPT, Viettel, Vbee, VAIS) chỉ khi WER/MOS local không đủ **và** chấp nhận tiếng nói ra ngoài máy. Mục tiêu ban đầu của bàn gọi vẫn là độc lập trên PC+VPS.

## Đã làm trong phần mềm (lưu vĩnh viễn, chạy độc lập)

100 tính năng trong danh sách phẳng đã được gắn vào mã local. Máy không cần API cloud lúc gọi. Model nặng (faster-whisper, Piper, pyannote, VieNeu, NeMo) nạp khi đã cài; không có model thì lớp đó dùng luật local và fallback.

| Lưu | Chỗ |
| --- | --- |
| Catalog 100 tính năng | `GET /v1/calls/voice/features`, `data/pc-voice-lab/features-100.json` |
| Kết quả AMD / ITN / intel | `upgrade` trên báo cáo lab, `upgrade-index.json` |
| Consent giọng NV, audit, MOS, sửa STT, nhật ký phát | `calls.db` |
| Kho giọng có phiên bản + rollback | `voice-bank.json` và `voice-bank-prev.json` |
| Backup lab | `data/pc-voice-lab/backups/` |
| Watcher file mới | `THEO-DOI-GHI-AM.bat`, `scripts/watch_recordings.py` |
| Cặp fine-tune | `scripts/export_stt_finetune.py` → `finetune/metadata.csv` |

Clone VieNeu chỉ chạy khi NV đã đồng ý (`POST /v1/calls/voice/consent`) và đã cài gói. Giọng khách bị loại khỏi kho. Giá vẫn lấy từ đơn.

---

## Nguồn

- [FPT AI Engage](https://fpt.ai/products/fpt-ai-engage/) (2024-03-22)
- [FPT AI Engage VI](https://fpt.ai/vi/san-pham/fpt-ai-engage/) (2024-04-15)
- [NVIDIA × FPT Smart Cloud](https://www.nvidia.com/en-gb/case-studies/fpt-smart-cloud-levels-up-customer-service-operations/)
- [FPT Nemotron-Personas-Vietnam telesales](https://fpt.ai/blogs/building-a-personalized-telesales-agent-with-nemotron-personas-vietnam-dataset/) (2026-10-28)
- [Best AI call analytics tools](https://agnost.ai/blog/best-ai-call-analytics-tools/)
- [AI Call Analytics features](https://cxfoundation.com/blog/ai-call-analytics) (2026-12-04)
- [CallMiner vs Observe.AI](https://callminer.com/compare/callminer-vs-observe-ai)
- [CloudTalk call center analytics 2026](https://www.cloudtalk.io/blog/best-call-center-analytics-software/) (2026-08-04)
- [VICIfast VD_amd.agi](https://vicifast.com/blog/use-vd-amd-agi) (2026-06-28)
- [AMDY × VICIdial](https://amdy.io/docs/integrations/vicidial)
- [VM Hunter VICIdial AMD](https://vmhunter.com/blog/vicidial-amd-setup-guide-replacing-built-in-detector) (2026-06-05)
- [Convoso vs Five9](https://vicistack.com/compare/convoso-vs-five9/) (2026-12-18)
- [VieNeu-TTS](https://github.com/pnnbao97/VieNeu-TTS)
- [VieNeu SDK](https://docs.vieneu.io/vi/docs/sdk/overview/)
- [Box XV TTS/ASR Việt](https://boxxv.github.io/2026/11/15/tu-huan-luyen-ai-nho-2-tts-voice-clone-asr/) (2026-11-15)
- [vntts PyPI](https://pypi.org/project/vntts/)
- [Plivo AI dialers 2026](https://www.plivo.com/blog/ai-auto-dialer-software-for-outbound-sales/) (2026-08-02)
- [Open.cx outbound calling](https://www.open.cx/blog/best-ai-outbound-calling-software) (2026-11-15)
- [Retell vs Vapi vs Bland vs ElevenLabs](https://nomadx.ae/blog/ai-voice-agent-platforms-compared-retell-vapi-bland-elevenlabs-2026/) (2026-08-06)
- [Zoiper Scribe transcription](https://scribe.zoiper.com/en/zoiper-call-transcription)
- [Zoiper Scribe languages](https://scribe.zoiper.com/en)
- [AI Record WASAPI](https://ducnguyen.vn/ai-record/)
- [VinBase ViVoice](https://vinbigdata.com/en/vinbase/vivoice)
- [VinBase ASR/TTS APIs](https://vinbase.ai/product-apis-asr-tts-nlp)
- [VAIS STT](https://vais.vn/speech-to-text-core/)
- [VNPT Smartbot](https://vnpt.vn/doanh-nghiep/san-pham-dich-vu/phan-mem-giai-phap-ho-tro-cham-soc-tu-van-khach-hang-vnpt-smartbot/)
- [VNPT Smartbot features](https://vnptai.io/smartbot/vi/feature)
- [Viettel Cyberbot](https://viettelai.vn/en/giai-phap/cyberbot)
- [Viettel Voicebot](https://viettelai.vn/en/tin-tuc/voicebot-tro-ly-ao-giong-noi-ho-tro-nang-cao-trai-nghiem-khach-hang) (2025-03-30)
- [pyannote community-1](https://www.pyannote.ai/blog/community-1)
- [WhisperX vs pyannote](https://acta.ai/blogs/whisperx-vs-pyannote-local-speaker-diarization) (2026-11-26)
- [NeMo speaker diarization](https://docs.nvidia.com/nemo/speech/latest/asr/speaker_diarization/intro.html)
- [Noise cancellation comparison](https://www.enterprisebot.ai/blog/noise-cancellation-for-voice-ai-comparing-options) (2026-11-19)
- [Voiceflow / Botpress / Rasa](https://futurepicker.com/en/botpress-alternatives-b2b-saas-teams-2026/) (2026-07-21)
- [Vbee TTS](https://vbee.vn/en)
- [Vbee cloning](https://vbee.vn/en/voice-cloning)
- [Balto real-time assist](https://www.balto.ai/blog/best-ai-tools-for-real-time-agent-assist-on-sales-calls-2026/) (2026-08-10)
- [Zoom conversation intelligence](https://www.zoom.com/en/products/conversation-intelligence/)
- [Deepgram voice agent stack](https://deepgram.com/blog/real-time-voice-ai-stack-agents-architecture-guide.md)
- [AssemblyAI Pipecat](https://www.assemblyai.com/docs/voice-agents/pipecat)
- [Picovoice turn-taking](https://picovoice.ai/guide/voice-agents/voice-ux-latency-turn-taking/)
- [Callio](https://callio.vn/san-pham/call-center/)
- [Alohub so sánh telesale 2026](https://alohub.vn/top-phan-mem-telesale-viet-nam/) (2026-08-30)
- [StringeeX](https://stringeex.com/vi/features)
- [FPT ONCALL](https://fpt-oncall.vn/tinh-nang/)
