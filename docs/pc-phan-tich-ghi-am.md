# Phân tích ghi âm trên PC: thông số, kho giọng, lộ trình

Tài liệu này liệt kê **mọi thông số** phần mềm đo được từ file ghi âm cuộc gọi chốt đơn, cách tính, chỗ lưu, và hướng phát triển thêm. Phần mềm PC (`MO-PHAN-MEM-PC.bat`) đọc tài liệu này rồi tự chạy phân tích bằng CPU/RAM/GPU của máy Windows.

Phạm vi: bàn gọi `/ban`, ghi âm Zoiper / ITY, kho bài học và clip giọng nhân viên. Giá, khuyến mãi và địa chỉ vẫn do người vận hành quyết định. Câu nhân viên tự giảm giá không được đưa vào kho học.

## Cách PC dùng tài liệu này

1. Người vận hành mở `MO-PHAN-MEM-PC.bat` trên PC (một phần mềm, tự chạy hết).
2. PC đọc `pc-call-lab.json` (file kết nối; tự tạo từ mẫu nếu chưa có).
3. PC đo tài nguyên máy, chọn số luồng, phân tích ghi âm, theo dõi file mới và đồng bộ VPS.
4. Kết quả lưu vào `data/pc-voice-lab/` và trên VPS để cuộc gọi sau phát lại giọng nhân viên.

Chi tiết chạy máy nằm ở cuối tài liệu, sau phần thông số.

## 1. Thông số đang đo được hôm nay

Mỗi nhóm dưới đây đã có trong hub hoặc sẽ được PC tính khi chạy file phân tích.

### 1.1 File và codec

| Thông số | Ý nghĩa | Cách tính | Dùng khi gọi |
| --- | --- | --- | --- |
| `originalName` | Tên file gốc | Tên file trên đĩa | Đối soát với Zoiper / ITY |
| `byteSize` | Dung lượng | `stat().st_size` | Loại file rỗng / hỏng |
| `sha256` | Vân tay file | Hash nội dung | Không phân tích trùng |
| `durationSec` | Thời lượng | `ffprobe format.duration` | Lọc cuộc quá ngắn |
| `sampleRate` | Tần số lấy mẫu | `ffprobe stream.sample_rate` | Chuẩn hóa 16 kHz trước khi cắt giọng |
| `channels` | Số kênh | `ffprobe stream.channels` | File stereo cần gộp mono |
| `codec` | Bộ mã | `ffprobe codec_name` | Biết wav / mp3 / m4a |
| `bitrate` | Tốc độ bit | `ffprobe bit_rate` | Phát hiện file nén quá mạnh |

### 1.2 Độ lớn và chất lượng âm thanh

| Thông số | Ý nghĩa | Cách tính | Dùng khi gọi |
| --- | --- | --- | --- |
| `meanVolumeDb` | Độ lớn trung bình | `ffmpeg volumedetect` | Clip quá nhỏ thì không phát lại |
| `maxVolumeDb` | Đỉnh âm | `volumedetect max_volume` | Phát hiện méo / hét |
| `rms` | Năng lượng hiệu dụng | Căn bậc hai trung bình bình phương mẫu PCM | So độ rõ giữa các clip NV |
| `peak` | Biên độ đỉnh 0–1 | `max(abs(sample)) / 32768` | Loại clip clipping |
| `crestFactor` | Đỉnh / RMS | `peak / rms` | Giọng đều hay giật |
| `clippingRatio` | Tỷ lệ mẫu sát trần | Tỷ lệ mẫu `|x| > 0.98` | Loại file méo |
| `snrDb` | Tín hiệu trên nhiễu | RMS đoạn nói so với RMS đoạn im lặng | Chỉ giữ clip sạch để tái tạo giọng |
| `dcOffset` | Lệch một chiều | Trung bình mẫu | Cảnh báo mic lỗi |

### 1.3 Im lặng và đoạn nói

Ngưỡng hiện tại: `silencedetect=noise=-35dB:d=0.35`. Đoạn nói ngắn hơn 0,25 giây bị bỏ.

| Thông số | Ý nghĩa | Cách tính | Dùng khi gọi |
| --- | --- | --- | --- |
| `silenceCount` | Số khoảng lặng | Đếm `silence_end` | Nhịp hội thoại |
| `silenceTotalSec` | Tổng giây im | Cộng độ dài từng khoảng lặng | Tỷ lệ im |
| `silenceRatio` | Phần im / thời lượng | `silenceTotalSec / durationSec` | Cuộc gọi chết máy, hộp thư |
| `longestSilenceSec` | Khoảng lặng dài nhất | Max từng khoảng | Chỉnh `silenceSeconds` trên bàn gọi |
| `speechSegmentCount` | Số đoạn nói | Đảo khoảng lặng | Khớp với số lượt thoại |
| `speechTotalSec` | Tổng giây nói | Cộng đoạn nói | Talk time |
| `speechRatio` | Phần nói / thời lượng | `speechTotalSec / durationSec` | Lọc file gần như im |
| `leadingSilenceSec` | Im đầu file | Từ 0 đến đoạn nói đầu | Cắt chuông / chờ máy |
| `trailingSilenceSec` | Im cuối file | Từ đoạn nói cuối đến hết | Cắt lúc cúp máy |
| `firstSpeechAt` / `lastSpeechAt` | Mốc nói đầu / cuối | Đoạn nói đầu và cuối | Cửa sổ hội thoại thật |

### 1.4 Lời thoại và vai người nói

| Thông số | Ý nghĩa | Cách tính | Dùng khi gọi |
| --- | --- | --- | --- |
| `hasTranscript` | Có lời thoại | Transcript dán, file `.txt/.vtt/.srt` cạnh audio, hoặc STT local nếu đã cài | Không có chữ thì chưa học câu |
| `turns[]` | Từng lượt | `NV:` / `Khách:` hoặc đoán xen kẽ | Nguồn bài học và clip |
| `turnCount` | Số lượt | Đếm `turns` | Cuộc quá ngắn |
| `agentTurns` / `customerTurns` | Số lượt từng vai | Đếm theo `role` | Đủ dữ liệu giọng NV |
| `labeledTurns` | Lượt đã ghi vai, không đoán | Đếm `roleGuessed` = false | Chỉ học khi vai rõ |
| `roleGuessed` | Vai bị đoán | Luật xen kẽ khi thiếu nhãn | Bắt buộc người duyệt |
| `aligned` | Khớp giờ với audio | Có mốc VTT, hoặc số đoạn nói khớp số lượt | Chỉ cắt clip khi đã khớp |
| `start` / `end` từng lượt | Giây bắt đầu / kết thúc | VTT hoặc gán đoạn nói | Cắt đúng câu NV |

### 1.5 Nhịp hội thoại

| Thông số | Ý nghĩa | Cách tính | Dùng khi gọi |
| --- | --- | --- | --- |
| `talkRatioAgent` | NV nói bao nhiêu phần | Giây NV / (giây NV + giây khách) | Cảnh báo độc thoại |
| `talkRatioCustomer` | Khách nói bao nhiêu phần | Phần còn lại | Khách ít nói = chưa hỏi đủ |
| `avgAgentTurnSec` | Độ dài lượt NV | Trung bình `end - start` lượt NV | Giữ câu ngắn |
| `avgCustomerTurnSec` | Độ dài lượt khách | Trung bình lượt khách | Biết khách trả lời ngắn hay dài |
| `longestAgentMonologueSec` | NV nói dài nhất một mạch | Max độ dài lượt NV | Cắt kịch bản quá dài |
| `longestCustomerMonologueSec` | Khách nói dài nhất | Max độ dài lượt khách | Khách đang kể / phàn nàn |
| `questionCountAgent` | Số câu hỏi của NV | Đếm `?` hoặc mẫu “không ạ”, “được không” | Tỷ lệ hỏi xác nhận |
| `waitAfterQuestionSec` | Chờ sau câu hỏi | Khoảng từ hết câu hỏi NV đến lượt khách | Chỉnh thời gian chờ trên bàn gọi |

### 1.6 Chấm lời thoại và bài học

Điểm chất lượng transcript (`transcript_quality`) thang 0–100:

| Thành phần | Điểm | Điều kiện |
| --- | --- | --- |
| Có lời thoại | +20 | `turns` không rỗng |
| Đủ nhãn vai | +25 / +10 | Mọi lượt có NV/Khách rõ; hoặc chỉ một phần |
| Có kết quả cuộc gọi | +15 | `outcome` đã gán |
| Có audio và đã khớp đoạn | +25 / +8 | Khớp giờ; hoặc chỉ có file |
| NV nói từ 2 lượt | +15 / +6 | Đủ để học câu |

`status = ready` khi điểm ≥ 60, không đoán vai, và mọi lượt đã gắn nhãn. Còn lại `needs_review`.

Bài học (`call_lessons`):

| Trường | Ý nghĩa |
| --- | --- |
| `kind` | `opening`, `identity`, `offer`, `objection`, `close`, `callback`, `decline`, `customer` |
| `phase` | Bước kịch bản đoán từ câu NV |
| `customerText` / `agentText` | Cặp hỏi–đáp, đã che số điện thoại |
| `intent` | `yes`, `no`, `callback`, `stop`, `human`, `cancel`, `fix`, `busy`, `voicemail`, `no_answer`, `other` |
| `outcome` | Kết quả cuộc gọi |
| `quality` | Điểm transcript của file nguồn |
| `status` | `needs_review` / `ready` / `approved` / `rejected` |

Luật an toàn: câu NV chứa “giảm giá”, “bớt giá”, “giảm cho”, “bớt cho” bị loại khỏi bài học và playbook.

Khi khách nói giá cao / đắt / mắc, bài học gắn `kind = objection`. Khi khách từ chối, gắn `decline`. Cuộc `interested` / `ordered` / `confirmed` ưu tiên câu chốt.

### 1.7 Chấm cuộc gọi trên bàn (`score_session`)

| Tiêu chí | Điểm | Cách đạt |
| --- | --- | --- |
| `xungCuaHang` | 20 | Lời NV có tên cửa hàng |
| `noiSanPham` | 20 | Có tên sản phẩm trên đơn |
| `noiGia` | 20 | Có giá trên đơn |
| `khongTuGiamGia` | 15 | Không nói giảm / bớt giá |
| `coKetQua` | 15 | Phiên đã có outcome |
| `tonTrongDungGoi` | 10 | Khách bảo dừng thì xác nhận không gọi lại |

### 1.8 Giọng nhân viên để gọi lại

| Thông số | Ý nghĩa | Cách tính | Dùng khi gọi |
| --- | --- | --- | --- |
| `clipCount` | Số đoạn NV đã cắt | Chỉ vai `agent`, đã khớp giờ | Kho phát lại |
| `duration` từng clip | Độ dài đoạn | `end - start`, xuất WAV 16 kHz mono | Phát đúng câu |
| `speakingRateCharsPerSec` | Tốc độ nói | Trung vị `số ký tự / giây` trên clip ≥ 0,4s và ≥ 8 ký tự | Chỉnh tốc độ TTS khi không có clip |
| `voiceRate` | Hệ số `speechSynthesis` | `medianCharsPerSec / 14`, kẹp 0.8–1.25 | Đọc dự phòng giống nhịp NV |
| `pitchHz` | Cao độ trung vị | Tự tương quan + nội suy parabolic, sửa octave, 70–400 Hz | Hồ sơ giọng, chọn clip cùng tông |
| `pitchStdHz` / `voicedRatio` | Độ ổn định và tỷ lệ khung có thanh | Độ lệch chuẩn pitch; số khung hữu thanh / tổng khung | Loại clip nhiễu, giữ giọng đều |
| `jitter` / `shimmer` | Rung chu kỳ và rung biên độ | Sai khác chu kỳ pitch liên tiếp; sai khác RMS khung liên tiếp | Loại clip méo khi tái tạo giọng |
| `spectralCentroidHz` / `spectralBandwidthHz` / `spectralRolloffHz` | Màu âm | FFT khung 512 mẫu trên đoạn hữu thanh | So khớp chất giọng giữa các clip |
| `loudnessDb` / `zeroCrossingRate` | Độ lớn và độ nhiễu cao tần | RMS theo dB; tỷ lệ đổi dấu mẫu | Phát hiện file quá nhỏ hoặc rè |
| `clipSnrDb` | SNR từng clip | Lấy mức cao hơn giữa SNR lân cận 180 ms và SNR so với nền nhiễu cả file | Chỉ giữ clip sạch; ngưỡng `minClipSnrDb` |
| `clipQuality` | Điểm clip 0–100 | Thời lượng, SNR, clipping, pitch, RMS, độ dài chữ, voiced ratio | Ngưỡng `minClipQuality` trước khi vào kho |
| `stereo.*` | Hồ sơ hai kênh | RMS trái/phải, tách kênh dB, chồng tiếng, giây nói từng kênh | Biết file tổng đài stereo; đo barge-in |
| `vadCount` | Số đoạn nói theo năng lượng | VAD thích nghi theo nền nhiễu, gộp với silencedetect | Khớp lượt thoại chắc hơn |
| `matchScore` | Khớp câu định nói với clip | Jaccard token sau khi bỏ dấu; ngưỡng 0,72; kho đọc tới 5000 clip | Trùng câu thì phát WAV thật |
| `voiceProfile` | Hồ sơ giọng một NV / cả kho | Trung vị pitch, RMS, tốc độ nói, jitter, shimmer, số clip | Cuộc gọi sau chọn đúng kho |

Giọng khách không được cắt vào kho phát lại.

### 1.8b Chỉ số để tái tạo giọng gọi lại

| Thông số | Ý nghĩa | Dùng khi gọi |
| --- | --- | --- |
| `hnrDb` | Hài trên nhiễu | Giọng rõ mới đưa vào mẫu clone |
| `formantF1Hz` / `formantF2Hz` | Cộng hưởng nguyên âm | Giữ chất giọng khi ghép câu |
| `pitchRangeHz` | Biên độ cao độ | Chỉnh ngữ điệu TTS theo nhân viên |
| `spectralTiltDb` | Độ sáng / tối của giọng | Chọn clip cùng màu âm |
| `usableBandwidthHz` | Băng thông còn năng lượng | File tổng đài thường hẹp, xuất 8 kHz |
| `reverbTailSec` | Đuôi vang sau câu | Loại phòng vang |
| `cleanAgentSec` | Giây clip nhân viên đã giữ | Dưới 3 giây thì chưa clone |
| `toneKinds` | Số thanh điệu có trong câu NV | Thiếu thanh thì giọng đọc sai tiếng Việt |
| `fillerRate` | Tỷ lệ từ đệm | Bỏ câu nhiều à, ừ khi làm mẫu |
| `pauseAfterAgentSec` | Nghỉ sau câu nhân viên | Chỉnh nhịp chờ khách |
| `voiceClone.score` / `tier` | Điểm và mức `chua_du` / `instant` / `studio` | Chỉ dùng file `ready` để tái tạo |

### 1.9 Kết quả cuộc gọi và tín hiệu đường dây

Mã outcome đang dùng: `interested`, `ordered`, `confirmed`, `declined`, `callback`, `no_answer`, `voicemail`, `busy`, `stopped`, `handoff`.

Từ lời thoại, `detect_line_event` nhận hộp thư, máy bận, không nghe. PC ghi thêm `amdLabel`: cuộc rất ngắn + `speechRatio` thấp + `leadingSilence` dài thì gắn `no_answer`.

### 1.9b Chấm cuộc gọi chuyên sâu (`intel`)

| Thông số | Cách tính | Dùng khi gọi |
| --- | --- | --- |
| `intel.score` | 10 tiêu chí: hội thoại, mở đầu, tỷ lệ nói 0.32–0.72, có câu hỏi, trả lời câu hỏi, không giảm giá, xử lý phản đối, audio rõ, transcript đủ, có outcome | Xếp file nên học trước |
| `objectionTopics` | Câu khách: giá, giao hàng, hạn dùng, đổi trả, tin cậy, đang dùng, hỏi người nhà | Nhánh objection theo chủ đề |
| `buyingSignals` | Khách hỏi giá, xin giao, đồng ý chốt | Biết lúc chuyển sang close |
| `sentiment` | `buc` / `voi` / `than_thien` / `trung_tinh` | Chọn câu ngắn hoặc chuyển người |
| `unansweredQuestions` | Câu hỏi NV không có lượt khách tiếp | Sửa kịch bản |
| `stt.engine` / `stt.confidence` | faster-whisper hoặc whisper nếu đã cài, `language=vi` | File chỉ có WAV vẫn ra chữ để duyệt |

### 1.10 Tài nguyên PC khi chạy

| Thông số | Cách lấy | Việc |
| --- | --- | --- |
| `cpuCount` | `os.cpu_count()` | Số luồng = khoảng 70% CPU, tối thiểu 1 |
| `ramGb` | Bộ nhớ máy | Giới hạn số file mở cùng lúc |
| `gpuName` / `gpuMemMb` | `nvidia-smi` nếu có | STT nhanh hơn khi sau này bật Whisper |
| `ffmpeg` / `ffprobe` | Có trên PATH | Bắt buộc để đo và cắt |
| `workers` | File kết nối, `0` = tự chọn | Người vận hành ép số luồng |

## 2. Chỗ lưu để gọi điện sau này

Thư mục mặc định `data/pc-voice-lab/`:

| File / thư mục | Nội dung | Ai đọc |
| --- | --- | --- |
| `calls.db` | Ghi âm, phân tích, bài học, clip — cùng schema hub | Hub local hoặc copy lên VPS |
| `call-audio/` | Bản sao file ghi âm | Nghe lại |
| `call-audio/voice/` | WAV giọng NV đã cắt | Phát khi câu khớp |
| `reports/{id}.json` | Đủ thông số mục 1 của từng file | Người duyệt, báo cáo |
| `voice-index.json` | Hồ sơ giọng + danh sách clip + tốc độ nói | Bàn gọi / TTS dự phòng |
| `lessons-index.json` | Bài học đã sẵn sàng, không gồm câu giảm giá | `reply()` khi chốt đơn |
| `summary.json` | Tổng số file, điểm transcript, điểm cuộc gọi, clip giữ / loại | Người vận hành |
| `bao-cao.html` | Bảng từng file: điểm, đường dây, phản đối, clip, pitch | Mở bằng trình duyệt trên PC |
| `pc-profile.json` | CPU, RAM, GPU, số luồng đã dùng | Lần chạy sau |

Nếu `syncToHub` bật, PC đẩy file + transcript lên hub, để hub rút bài học, rồi **thay clip hub bằng clip PC đã lọc**. Bàn gọi `/ban` phát đúng WAV PC đã chọn.

## 3. Thông số và tính năng phát triển thêm

PC đã có pipeline: làm sạch audio, STT local kèm mốc từ, tách vai stereo/pyannote, chuẩn hóa clip, kho theo nhân viên, TTS local khi đã nạp Piper, khớp câu gần nghĩa. Cài gói tùy chọn bằng `requirements-voice.txt`.

### 3.1 Nghe sâu hơn

| Hướng | Thông số thêm | Cách làm | Lợi khi gọi |
| --- | --- | --- | --- |
| STT local | Đã có `stt.engine`, `confidence`, VTT | Cài `faster-whisper` trên PC; model `small` mặc định | File chỉ có WAV vẫn học được sau khi người duyệt |
| Tách người nói | `speaker`, `overlapSec` | pyannote trên file hai phía | Vai NV/khách đúng hơn đoán xen kẽ |
| Chen lời | `bargeInCount` | Đoạn hai người chồng tiếng | AI biết dừng khi khách nói |
| Hộp thư từ tín hiệu | `amdLabel` | Mẫu chuông, beep, câu máy | Không học nhầm hộp thư thành khách |
| Độ tin STT | Chỗ sai số tiền, tên, địa chỉ | So bản máy với bản người sửa | Hỏi lại đúng chỗ |
| Chuẩn hóa số | `99000` → chữ | Luật tiếng Việt + FST | Khớp clip và đọc giá |

### 3.2 Hiểu ý và chấm sâu

| Hướng | Thông số thêm | Cách làm | Lợi khi gọi |
| --- | --- | --- | --- |
| Phản đối theo mặt hàng | `objectionTopic`: giá, giao, hạn dùng, đổi trả, đang dùng hàng khác | Gom câu khách trên nhiều file | Nhánh objection đúng sản phẩm |
| Tín hiệu mua | Hỏi giao, hỏi dùng, hỏi đổi | Từ khóa + outcome thắng | Biết lúc nào chuyển sang chốt |
| Cảm xúc ngắn | `sentiment`: vội, bực, thân thiện | Nhãn tay một phần kho, rồi luật | Chọn câu ngắn hoặc chuyển người |
| Chủ đề | `topics[]` | Gom từ khóa trên kho | Báo cáo tuần |
| A/B kịch bản | Tỷ lệ chốt theo `script_id` | Gắn recording với kịch bản đang gọi | Giữ bản thắng |
| Điểm Gong-style | Talk ratio, độc thoại, câu hỏi chưa được trả lời | Mục 1.5 đã có nền | Chấm NV và chấm AI cùng thước |

### 3.3 Tái tạo giọng

| Hướng | Thông số thêm | Cách làm | Lợi khi gọi |
| --- | --- | --- | --- |
| Chọn clip sạch | Ngưỡng SNR, clipping, thời lượng 0,6–8s | Lọc mục 1.8 | Phát lại không rè |
| Hồ sơ từng NV | `agentId` từ tên máy lẻ / tài khoản ITY | Gom clip theo người | Giữ một giọng xuyên suốt |
| Ghép câu mới | TTS cùng tốc độ + pitch hồ sơ | Piper local khi không có clip khớp | Câu chưa từng thu vẫn cùng nhịp |
| Đọc số và địa chỉ | WAV số mẫu + từ điển địa danh | Thu NV đọc bảng số, hoặc TTS | Giá và địa chỉ không bị méo |
| Cấm nhái khách | Không lưu clip `customer` | Đã làm | Đúng quyền và đúng vai |

### 3.4 Vận hành PC ↔ VPS

| Hướng | Việc |
| --- | --- |
| Vai trò | **PC chỉ đọc và phân tích** (STT, diarization, DSP, cắt clip, tái tạo giọng). **VPS lưu vĩnh viễn** JSON nghiên cứu + WAV + cơ chế. Hub không phân tích lại. |
| Đẩy lên hub | `POST /v1/calls/recordings` với `source=pc` + `skipAnalyze=1` + `sha256`; rồi clip; rồi `POST /v1/calls/pc-research` |
| Kho nghiên cứu | Bảng `pc_research`: report, voice-bank, upgrade-index, features, enrollments, mechanisms |
| Tái tạo giọng | Ưu tiên clip NV thật (unit-select) → ghép chỗ trống TTS chỉnh cao độ → clone VieNeu chỉ khi NV đã đồng ý. File nằm `pc_voice_renders` |
| Chỉ phân tích file mới | `sha256` trong state trên PC và trên VPS |
| Ưu tiên GPU | STT/diarization trên card; cắt WAV vẫn CPU |
| Duyệt trên `/ban` | PC chỉ đề xuất; người bấm duyệt mới vào playbook |

## 4. Thứ tự tin kết quả

1. File có audio rõ, transcript đã ghi `NV:` / `Khách:`, đã gán outcome.
2. Điểm chất lượng ≥ 60, vai không bị đoán, đã khớp đoạn nói.
3. Clip NV đạt SNR và không clipping.
4. Người vận hành duyệt bài học trên bàn gọi.
5. Cuộc gọi sau: câu khớp thì phát WAV NV; gần khớp thì ghép clip (unit-select); chỗ trống mới TTS chỉnh cao độ theo hồ sơ NV. File render lưu trên VPS.

## 5. Chạy trên PC — một phần mềm, mở là tự chạy

Yêu cầu: Windows 10/11. Bộ cài `.exe` kèm Python; ffmpeg trong PATH vẫn cần cho phân tích ghi âm.

**Tải bộ cài Windows (.exe):** mở [ghiam-phan-mem-pc-setup.exe](https://github.com/nuocmamhaihoa-dotcom/ghiam/blob/cursor/ai-goi-chot-don-ad8d/dist/ghiam-phan-mem-pc-setup.exe) rồi bấm nút **mũi tên tải**. Không mở link file thô trên tab — trình duyệt sẽ trắng. Chạy setup, mở shortcut Desktop. Hub: `/tai/pc.exe`.

**Tải từ VPS hub:** [http://14.225.198.188:8088/tai/pc.exe](http://14.225.198.188:8088/tai/pc.exe) (bộ cài) hoặc zip [http://14.225.198.188:8088/tai/pc.zip](http://14.225.198.188:8088/tai/pc.zip) / trang [http://14.225.198.188:8088/tai-pc](http://14.225.198.188:8088/tai-pc). Không cần git.

Cách khác: clone repo rồi mở cùng file đó.

**Chỉ cần double-click `MO-PHAN-MEM-PC.bat`.** Không cần chạy thêm file phân tích hay theo dõi.

Lần đầu phần mềm:

1. Tạo `.venv` và cài `requirements-pc.txt` (nếu không có thì `requirements.txt`) nếu chưa có.
2. Tạo `pc-call-lab.json` từ file mẫu nếu chưa có. Sửa `recordingsDir` và `hubUrl` khi cần.
3. Mở giao diện tại `http://127.0.0.1:8103/` với nút **Cập nhật phiên bản mới nhất**.
4. Tự tải ghi âm về ổ đĩa PC (ITY nếu có tài khoản trên máy, kho trên VPS, file Zoiper sẵn có), hiện số file tải / đã phân tích / đang chờ, phân tích, đẩy clip/báo cáo lên VPS, theo dõi thư mục file mới.
5. Mở bàn gọi `/ban` trên trình duyệt nếu đã điền `hubUrl`.
6. Đăng ký tác vụ Windows `GhiamCallDesk` để lần đăng nhập sau tự chạy.

Nút **Cập nhật phiên bản mới nhất** kéo bản mới từ git (`git pull --ff-only`) hoặc gói hub, giữ nguyên `pc-call-lab.json`, `data/`, `logs/`, `.env`. File `CHAY-PHAN-TICH-GHI-AM.bat` và `THEO-DOI-GHI-AM.bat` chỉ mở cùng phần mềm này.

`pc-call-lab.json` (tự điền nếu thiếu):

| Khóa | Mặc định | Việc |
| --- | --- | --- |
| `recordingsDir` | `data/recordings-in` | Thư mục WAV/MP3 Zoiper hoặc ITY |
| `hubUrl` / `hubToken` | trống | Địa chỉ VPS. Có thì tự đồng bộ, không phân tích lại trên server |
| `autoUpdate` | `true` | Khi mở phần mềm, nếu git sạch và có bản mới thì kéo luôn |
| `watchIntervalSec` | `8` | Nhịp quét file ghi âm mới |
| `autoDownload` | `true` | Khi mở phần mềm, tự tải ghi âm về `recordingsDir` rồi phân tích |
| `downloadIntervalSec` | `300` | Nhịp tải lại ITY / VPS (giây) |
| `hubPullLimit` | `8000` | Số file tối đa kéo từ VPS một lần |
| `pcPort` | `8103` | Cổng giao diện phần mềm trên máy này |
| `openBrowser` | `true` | Tự mở trình duyệt |
| `syncToHub` | `true` | Đẩy báo cáo, clip, render lên VPS |
| `ityImport` | `true` | Tải ITY khi có biến môi trường; không ghi mật khẩu vào JSON |

Không ghi mật khẩu ITY vào `pc-call-lab.json`. Đặt `ITY_USERNAME` / `ITY_PASSWORD` (thêm `ITY_USERNAME_2` / `ITY_PASSWORD_2` nếu có hai tài khoản) trên máy Windows. File WAV lưu trên đĩa tại `data/recordings-in/`, không chỉ trong RAM.

Giao diện `http://127.0.0.1:8103/` hiện số file đã tải về, số đã phân tích, số đang chờ, SNR, điểm cuộc gọi, clip NV, bài học, kết quả, phản đối, và bảng từng file đã phân tích được gì. Cùng số liệu nằm ở `data/pc-voice-lab/lab-dashboard.json`.

Kết quả nằm trong `data/pc-voice-lab/`. Mở `bao-cao.html` hoặc `summary.json` để xem số file, điểm cuộc gọi, số clip giữ lại.

STT tùy chọn trên PC:

```powershell
.\.venv\Scripts\pip install faster-whisper
```

Hoặc đặt `GHIAM_INSTALL_VOICE=1` trước khi mở phần mềm để cài `requirements-voice.txt`. Giữ `"stt": "auto"` trong `pc-call-lab.json`. Lần đầu model được tải về máy; các lần sau chạy offline.
