# Tính năng học được và nguồn nạp cho gọi điện AI

Tài liệu này liệt kê những gì có thể học để cuộc gọi chốt đơn thông minh hơn, và những nguồn có thể nạp vào phần mềm để chạy độc lập trên máy của cửa hàng.

Phạm vi: bàn gọi `/ban`, Zoiper, kịch bản bảng, ghi âm cuộc gọi. AI chỉ đọc thông tin đơn đã có. Giá, địa chỉ và khuyến mãi do người vận hành quyết định.

## Phần mềm đang có

| Lớp | Đang chạy | Còn thiếu để gọi thông minh |
| --- | --- | --- |
| Quay số | Zoiper, hàng đợi, gọi lại, khung giờ, DNC | AMD từ tín hiệu máy (hộp thư, máy bận) thay vì chỉ từ lời nói |
| Nói | `speechSynthesis` trên trình duyệt | Giọng tiếng Việt cố định, đọc đúng số tiền và địa chỉ, chạy khi không có mạng ngoài |
| Nghe | Web Speech API trên Chrome/Edge | STT tiếng Việt local từ file Zoiper; micro máy tính vẫn là đường nghe cuộc gọi hiện tại |
| Hiểu ý | Từ khóa `classify_reply` | Ý định học từ câu khách thật, hỏi lại khi không chắc |
| Kịch bản | Bảng bước + mẫu khách; mở đầu lấy dòng `opening` | Cả cuộc gọi đi theo nhánh bảng |
| Học | Playbook objection/close từ transcript; điểm 6 tiêu chí | Tách người nói, chủ đề, tỷ lệ nói, thư viện từ chối theo sản phẩm |
| Mô phỏng | 7 tình huống mẫu | Tình huống lấy từ ghi âm thắng/thua của chính cửa hàng |

## Tính năng có thể học

Mỗi dòng là một năng lực. Cột “Học từ” nói nguồn nào dạy được năng lực đó. Cột “Nạp thành” nói dạng dữ liệu phần mềm giữ lại để dùng khi không gọi dịch vụ ngoài.

### 1. Nghe và tách cuộc gọi

| Tính năng | Học được gì | Học từ | Nạp thành |
| --- | --- | --- | --- |
| Chép lời tiếng Việt | Chữ kèm mốc thời gian từ file mp3/wav Zoiper | PhoWhisper, faster-whisper; chỉnh thêm bằng ghi âm của mình | Transcript `NV:` / `Khách:` gắn `recording_id` |
| Tách người nói | Ai đang nói ở giây nào | pyannote trên file hai phía | Đoạn speaker + thời gian |
| Gán vai NV / khách | Người mở máy thường là NV; người trả lời ngắn là khách | Luật vai + xác nhận tay trên UI | Nhãn vai trên từng lượt |
| Phát hiện im lặng | Khách ngừng nói bao lâu thì hỏi lại | Cài đặt `silenceSeconds` + thống kê ghi âm | Ngưỡng im lặng theo chiến dịch |
| Cắt lời | Khách nói chen khi AI đang đọc | Sự kiện barge-in trên bàn gọi | Cờ barge-in theo giai đoạn kịch bản |
| Hộp thư / máy bận / không nghe | Câu máy và nhịp chuông | Webhook Zoiper + câu mẫu trong transcript | Mã kết quả `voicemail`, `busy`, `no_answer` |
| Độ tin cậy STT | Chỗ máy nghe sai số tiền, tên, địa chỉ | So transcript máy với bản người sửa | Cặp “máy nghe / người sửa” để hỏi lại |
| Chuẩn hóa lời nói | “chín chín nghìn”, “ấp bốn”, số điện thoại đọc rời | Luật tiếng Việt + mẫu trong ghi âm | Bộ chuẩn hóa trước khi phân loại ý |

### 2. Hiểu ý khách

| Tính năng | Học được gì | Học từ | Nạp thành |
| --- | --- | --- | --- |
| Ý định cơ bản | đồng ý, từ chối, hẹn gọi lại, dừng gọi, đòi gặp người | `classify_reply` hiện có + câu khách trong ghi âm | Bảng intent + mẫu câu |
| Ý định chốt đơn | “đặt giúp em”, “lấy hai chai”, “giao chiều” | Transcript cuộc gọi đã chốt | Intent `order` / `quantity` / `time` |
| Phản đối | đắt, để hỏi người nhà, đang dùng hàng khác, giao chậm, không tin | Câu khách bị từ chối hoặc suýt chốt | Thư viện objection theo sản phẩm |
| Tín hiệu mua | hỏi giao, hỏi hạn dùng, hỏi đổi trả | Cuộc gọi `interested` / `ordered` | Danh sách buying signal |
| Sai người / sai số | “không phải”, “nhầm số” | Transcript + disposition | Nhánh `handoff` hoặc loại số |
| Cảm xúc ngắn | bực, vội, thân thiện | Nhãn tay trên một phần ghi âm | Nhãn cảm xúc để chọn giọng và độ dài câu |
| Hỏi lại khi mơ hồ | “ừ” có thể là nghe tiếp hoặc đồng ý | Các lượt AI hiểu sai | Luật hỏi xác nhận một câu |
| Thực thể | tên, số lượng, giờ gọi lại, địa chỉ khách đọc | Slot trên đơn + lời khách | Biến hội thoại, không tự ghi đè giá |

### 3. Nói

| Tính năng | Học được gì | Học từ | Nạp thành |
| --- | --- | --- | --- |
| Giọng tiếng Việt | Giọng rõ, tốc độ vừa, xưng hô cửa hàng | Piper `vi_VN-vais1000-medium` hoặc giọng NV tự thu có đồng ý | File ONNX + cấu hình giọng |
| Vùng miền | Mở đầu Bắc / Trung / Nam | Cài đặt `voiceRegion` + cách NV thật mở máy | Mẫu mở đầu theo vùng |
| Đọc số | Giá `99000` đọc “chín mươi chín nghìn đồng” | Luật đọc số + `vietnamese_tn.fst` của sherpa-onnx | Bộ đọc số trước TTS |
| Đọc địa chỉ | Tên đường, phường, viết tắt | Kho địa chỉ khách + `vietnam_places` | Từ điển phát âm địa danh |
| Ngắt câu | Câu ngắn, một ý một hơi | Độ dài câu NV trong cuộc gọi chốt được | Giới hạn độ dài dòng kịch bản |
| Im lặng sau câu hỏi | Chờ khách trả lời | Thống kê khoảng lặng trong ghi âm | Thời gian chờ theo giai đoạn |
| Không nói quá dài | Một lượt AI ngắn hơn một đoạn độc thoại | Talk ratio trên ghi âm của mình | Cảnh báo khi dòng kịch bản quá dài |

### 4. Kịch bản và nhánh

| Tính năng | Học được gì | Học từ | Nạp thành |
| --- | --- | --- | --- |
| Bước hội thoại | mở đầu, đúng người, chào hàng, từ chối, chốt, hẹn gọi lại | Bảng `desk_script_rows` + mẫu thị trường đã có | Kịch bản đang dùng |
| Nhánh theo câu khách | Mỗi mẫu trả lời đi một bước tiếp | Cột `customerReplies`, `branchYes`, `branchNo` | Đồ thị bước |
| Điền dữ liệu khách | Tên, sản phẩm, giá lấy từ đơn | Placeholder `{name}` `{product}` `{price}` | Dòng đã điền trước khi đọc |
| Đọc lại đơn | Nhắc sản phẩm, giá, và hỏi xác nhận | Cuộc gọi chốt thành công | Bước `close` bắt buộc |
| Xử lý từ chối | 5–8 phản đối hay gặp, mỗi phản đối một nhánh | Ghi âm thua + thư viện objection | Nhánh objection trong bảng |
| Hẹn gọi lại | Lấy giờ khách nói, không ép chốt | Disposition `callback` | Lịch `nextAttemptAt` |
| Chuyển người | Khi thiếu tin, khách đòi người, hoặc AI không chắc | Outcome `handoff` | Tóm tắt bàn giao |
| Phiên bản kịch bản | Bản nháp, bản đang gọi, bản cũ | Lịch sử sửa bảng | `script_id` + phiên bản trên mỗi cuộc gọi |
| Kịch bản theo sản phẩm | Nước mắm, combo, khách cũ khác câu mở | Đơn hàng + kết quả theo sản phẩm | Một kịch bản gắn một nhóm sản phẩm |

### 5. Nghiệp vụ chốt đơn

| Tính năng | Học được gì | Học từ | Nạp thành |
| --- | --- | --- | --- |
| Mở đầu ngắn | Xưng cửa hàng, nói sản phẩm và giá, xin một phút | Ghi âm mở đầu thành công | Dòng `opening` |
| Xác nhận đúng người | Hỏi tên trước khi chào giá sâu | Bước `identity` | Luật có tên thì hỏi tên |
| Giữ giá | Nhắc đúng giá trên đơn, không tự bớt | Luật `call_close.py` + điểm `khongTuGiamGia` | Câu giữ giá cố định |
| Chốt | Khách đồng ý thì ghi đơn nháp, chuyển người xác nhận giao | Outcome `interested` / `ordered` | Đơn nháp + tin nhắn nháp |
| Từ chối lịch sự | Cảm ơn, không gọi ép | Outcome `declined` | Câu kết |
| Dừng gọi | Khách bảo đừng gọi thì vào DNC | Outcome `stopped` | Số DNC + câu xác nhận |
| Gọi lại | Không nghe máy, máy bận, hộp thư theo số lần và khoảng cách | Cài đặt `maxAttempts`, `retryMinutes` | Luật hàng đợi |
| Tin sau cuộc gọi | SMS/Zalo nháp đúng sản phẩm và giá | Mẫu follow-up hiện có | Bản nháp, người gửi |

### 6. Vận hành chiến dịch

| Tính năng | Học được gì | Học từ | Nạp thành |
| --- | --- | --- | --- |
| Mã kết quả | Mỗi cuộc gọi một mã, không gộp “không nghe” với “không mua” | Bộ mã đang có + mã dialer chuẩn | Disposition trên lead |
| Khung giờ | Chỉ gọi trong giờ đã đặt | Cài đặt bàn gọi | `hourStart` / `hourEnd` |
| Danh sách không gọi | Tôn trọng yêu cầu dừng | DNC | Bảng DNC |
| Thứ tự gọi | Khách đến hạn, chưa đủ lần gọi | Hàng đợi hiện có | Lead `queued` |
| Thời gian ghi chú sau gọi | Khoảng nghỉ trước số tiếp | `wrapUpSeconds` | Cài đặt chiến dịch |
| Gắn ghi âm với khách | File Zoiper đúng số, đúng phiên | Tên file + webhook + số điện thoại | `recording.phone` + `session_id` |

### 7. Học lại sau mỗi cuộc gọi

| Tính năng | Học được gì | Học từ | Nạp thành |
| --- | --- | --- | --- |
| Thư viện câu thắng | Câu NV đi trước một lần chốt | Transcript outcome tốt | Playbook `close` |
| Thư viện câu thua | Câu khách từ chối và câu NV đáp chưa ổn | Transcript outcome xấu | Playbook `objection` + ghi chú sửa |
| Chấm cuộc gọi | Xưng cửa hàng, nói sản phẩm, nói giá, không giảm giá, có kết quả, tôn trọng dừng gọi | `score_session` | Điểm + chi tiết kiểm |
| Tỷ lệ nói | NV nói bao nhiêu phần cuộc gọi | Thời lượng từng vai sau khi tách người nói | Chỉ số talk ratio |
| Độc thoại dài | NV nói một mạch quá lâu | Mốc thời gian lượt nói | Cảnh báo kịch bản |
| Tỷ lệ hỏi | AI có hỏi xác nhận hay chỉ đọc | Đếm câu hỏi trong lượt AI | Chỉ số trên báo cáo |
| Chủ đề lặp | Giá, giao hàng, hạn dùng, đổi trả | Gom câu theo từ khóa trên nhiều cuộc gọi | Topic gắn recording |
| So kịch bản | Hai bảng, cùng nhóm khách, khác tỷ lệ chốt | Kết quả lead theo `script_id` | Báo cáo A/B |
| Mô phỏng từ cuộc gọi thật | Phát lại nhánh bằng câu khách đã nói | Transcript đã gán outcome | Bộ tình huống mô phỏng |
| Người duyệt trước khi học | Câu máy tách sai không vào playbook | UI duyệt dòng đề xuất | Trạng thái `proposed` / `approved` |

### 8. An toàn khi gọi

| Tính năng | Học được gì | Học từ | Nạp thành |
| --- | --- | --- | --- |
| Không bịa | Chỉ nói sản phẩm, giá, địa chỉ có trên đơn | Luật hiện tại | Chặn câu ngoài đơn |
| Không tự giảm giá | Giữ giá đã báo | Điểm cuộc gọi | Câu giữ giá |
| Không lưu số trong playbook | Che số điện thoại trong câu học | `redact_phones` | Câu đã che số |
| Chuyển người khi rủi ro | Sai đơn, khách giận, nghe không rõ | Ngưỡng tin cậy + intent | Handoff |
| Giọng của mình | Chỉ dùng giọng có quyền | File thu của NV hoặc model có giấy phép dùng thương mại | Hồ sơ giọng |
| Ghi âm có kiểm soát | Chỉ học file cửa hàng đã có quyền dùng | Thư mục ghi âm nội bộ | Quyền truy cập file |

## Nguồn có thể học và nạp

### A. Nguồn của chính cửa hàng — nạp trước, dùng được ngay

Đây là nguồn dạy đúng giọng khách, đúng sản phẩm, đúng cách chốt. Phần mềm giữ file và chữ trên máy chủ của mình.

| Nguồn | Lấy ở đâu | Nạp vào | Dùng để |
| --- | --- | --- | --- |
| Ghi âm Zoiper | Máy Windows đã gọi, file mp3/wav/m4a | `POST /v1/calls/recordings` | Nghe lại, chép lời, tách kịch bản |
| Lời thoại đi kèm | File `.txt` / `.vtt` / `.srt`, hoặc dán transcript | Cùng bản ghi, trường `transcript` | Tách dòng `NV:` / `Khách:` |
| Kết quả cuộc gọi | Nút kết quả trên bàn gọi, webhook Zoiper | `outcome` trên recording và lead | Biết câu nào đi với lần chốt hoặc lần thua |
| Kho khách | Danh sách dán vào bàn gọi | Tên, SĐT, sản phẩm, giá | Điền kịch bản, không để AI tự đặt giá |
| Đơn nháp và đơn đã xác nhận | Sau cuộc gọi `interested` | `desk` orders | Học câu chốt đã ra đơn |
| Kịch bản đang dùng | Bảng trên `/ban` | `desk_scripts` | Chuẩn để so với cuộc gọi thật |
| Playbook đã duyệt | Các dòng objection/close | `playbook_lines` | Gợi ý câu khi gọi và khi mô phỏng |
| Cách NV giỏi mở máy | 10–20 cuộc gọi chốt được của cùng một người | Transcript + ghi chú người duyệt | Viết lại dòng `opening` và `close` |
| Câu khách hay nói | Mọi cuộc gọi có transcript | Cột mẫu khách trên bảng | Nhánh ý định |
| Giọng NV | Thu 1–3 phút đọc câu mẫu, có đồng ý của người đó | Thư mục giọng nội bộ | TTS đúng chất cửa hàng, khi giấy phép model cho phép |
| Danh mục hàng | Tên hàng, quy cách, giá đang bán | Hồ sơ cửa hàng / đơn | Đọc đúng tên sản phẩm |
| Câu hỏi thường gặp | Hạn dùng, giao, đổi trả do cửa hàng soạn | Tài liệu nội bộ | Nhánh trả lời, không lấy từ trang đối thủ |

Thứ tự nạp một file Zoiper:

1. Upload file nghe được.
2. Có transcript thì lưu; chưa có thì chép bằng STT local rồi người sửa.
3. Gán kết quả cuộc gọi.
4. Tách thành bảng kịch bản.
5. Người duyệt từng dòng.
6. Dòng đạt thì vào playbook; cả bảng đạt thì bật cho chiến dịch.

### B. Phần mềm thị trường — học cách làm, viết lại bằng dữ liệu của mình

Không chép nguyên văn kịch bản, giọng, hay transcript của họ. Học cấu trúc, rồi điền câu từ ghi âm của cửa hàng.

| Nguồn | Học cấu trúc | Không lấy |
| --- | --- | --- |
| FPT.AI Engage | Kịch bản theo bước, nhánh theo ý định, giọng nhiều vùng, gọi đi theo kịch bản, thống kê sau cuộc gọi | Tài khoản, giọng máy, kịch bản mẫu trên nền tảng của họ |
| FPT.AI Conversation | Bước, thẻ “đi đến bước”, điều kiện biến, chuyển người hỗ trợ | Bot đã dựng sẵn |
| VICIdial | Kịch bản rẽ nhánh, mã kết quả SALE / CB / NI / DNC / NA / AM / B, gọi lại theo mã | Script HTML của chiến dịch người khác |
| Five9 Script Designer | Câu hỏi, điều kiện nhảy bước, kiểm tra dữ liệu trước khi hỏi | Nội dung call guide |
| Convoso | Kịch bản đổi theo câu trả lời, phiên bản kịch bản, gắn chiến dịch | Thư viện objection đóng |
| Gong | Tỷ lệ nói, câu độc thoại dài, chủ đề giá / bước tiếp, scorecard, câu phản đối chưa được trả lời | Bản ghi và mô hình của Gong |
| Observe.AI và voicebot cùng loại | Ý định khách dẫn nhánh, độ tin cậy nhận dạng, thử hai kịch bản | Giọng và dữ liệu huấn luyện của họ |

Catalog đầy đủ (cách nâng cấp từng lớp, phần mềm cùng loại / hỗ trợ, 100 tính năng học được): `docs/nang-cap-8-lop-thi-truong.md`.

Mã kết quả nên giữ thống nhất với bàn gọi hiện tại: `interested`, `ordered`, `declined`, `callback`, `no_answer`, `voicemail`, `busy`, `stopped`, `handoff`.

### C. Mô hình chạy trên máy — tải một lần, gọi không cần mạng ngoài

| Thành phần | Bản nên nạp | Giấy phép cần đọc | Việc trong phần mềm |
| --- | --- | --- | --- |
| STT tiếng Việt | `vinai/PhoWhisper-small` để chạy nhẹ; `PhoWhisper-medium` hoặc `large` khi có GPU | BSD-3-Clause | Chép file Zoiper thành chữ |
| STT nhanh | faster-whisper + `large-v3-turbo`, luôn đặt `language=vi` | MIT (engine); trọng số Whisper theo giấy phép model | Chép hàng loạt trên CPU hoặc GPU |
| Bản PhoWhisper cho faster-whisper | `quocphu/PhoWhisper-ct2-FasterWhisper` | Theo model gốc | Cùng pipeline chép lời |
| Tách người nói | pyannote `speaker-diarization` | Điều khoản model trên Hugging Face; tải trọng số về rồi chạy local | Gán lượt NV / khách |
| TTS nhẹ | Piper `vi_VN-vais1000-medium` qua sherpa-onnx | Đọc giấy phép voice và corpus VAIS-1000 trước khi dùng thương mại | Đọc dòng kịch bản thành wav |
| Đọc số tiếng Việt | `lexicon-vi.txt` + `vietnamese_tn.fst` | Theo gói sherpa-onnx | Giá và số lượng đọc đúng |
| TTS thử nghiệm | VietTTS | Mã Apache-2.0; trọng số công bố CC BY-NC — không đưa vào bản bán hàng khi chưa có quyền khác | Chỉ phòng thử |
| Giọng cộng đồng khác | Một số voice Piper cộng đồng | Kiểm tra lineage; có bản dựa trên dữ liệu chỉ dành nghiên cứu | Không nạp khi giấy phép chưa rõ |
| Giọng người nổi tiếng | Không dùng | Không có quyền thì không nạp | — |

Gợi ý máy:

- Chép lời vài chục file mỗi ngày: CPU với PhoWhisper-small hoặc faster-whisper `int8`.
- Chép và tách người nói thường xuyên: GPU khoảng 6–8 GB VRAM.
- TTS Piper chạy được trên CPU, file model khoảng 60 MB.

Sau khi tải model về đĩa, lần gọi sau không cần Hugging Face.

### D. Bộ dữ liệu công khai — chỉ để đo và chỉnh máy nghe

Các bộ này là giọng đọc hoặc tin tức. Chúng không thay ghi âm chốt đơn. Dùng để biết STT sai bao nhiêu trước khi tin transcript máy.

| Bộ | Giấy phép | Dùng thương mại | Việc phù hợp |
| --- | --- | --- | --- |
| Mozilla Common Voice tiếng Việt | CC0-1.0 | Được, theo điều khoản bộ dữ liệu | Đo STT; không dùng để nhái giọng người trong bộ |
| Google FLEURS `vi_vn` | CC-BY-4.0 | Được, cần ghi công | Bộ đo 857 câu test |
| VIVOS | CC BY-NC-SA 4.0 | Không | Chỉ đo nội bộ nghiên cứu |
| VLSP 2020–2025 | Đăng ký, thường chỉ nghiên cứu | Không, trừ khi thỏa thuận khác | Không nạp vào bản chạy cửa hàng |
| VAIS-1000 | CC BY 4.0 theo nguồn voice Piper | Đọc kỹ trước khi dùng voice thương mại | Nguồn của một số giọng Piper |

Muốn STT nghe đúng tiếng gọi điện, dữ liệu quyết định vẫn là ghi âm Zoiper của mình, đã có người sửa transcript.

### E. Luật và từ điển trong repo — đã có, cần mở rộng

| Nguồn nội bộ | Việc |
| --- | --- |
| `classify_reply` | Hạt giống ý định; bổ sung câu lấy từ ghi âm |
| `vietnam_places` | Đọc và khớp địa danh |
| `score_session` | Khung chấm; thêm tiêu chí tỷ lệ nói và câu hỏi xác nhận |
| `SIM_SCENARIOS` | 7 tình huống; thêm tình huống từ transcript thật |
| Mẫu `tpl-chot-don-co-ban`, `tpl-goi-lai` | Khung bảng; thay câu bằng câu cửa hàng |

## Gói nạp để chạy độc lập

Một máy chủ đủ chạy gọi điện thông minh khi đã có đủ các gói sau. Mỗi gói là file hoặc bảng trong phần mềm, không phụ thuộc tài khoản bên ngoài lúc gọi.

| Gói | Nội dung tối thiểu | Điều kiện coi là sẵn sàng |
| --- | --- | --- |
| `models/stt` | PhoWhisper hoặc faster-whisper đã tải | Chép được một file Zoiper khi rút mạng ngoài |
| `models/diarization` | Trọng số pyannote đã tải | Tách được hai người nói trên một file |
| `models/tts` | Một voice tiếng Việt có giấy phép dùng được | Đọc được dòng `opening` thành tiếng |
| `lexicon` | Đọc số, địa danh, tên sản phẩm | “99000” và tên hàng đọc đúng |
| `scripts` | Ít nhất một kịch bản đã duyệt và đang bật | Cuộc gọi lấy câu từ bảng |
| `intents` | Mẫu câu khách theo từng ý định | Câu mới khớp được nhánh |
| `objections` | 5–8 phản đối của đúng mặt hàng | Mỗi phản đối có câu đáp đã duyệt |
| `playbook` | Câu thắng và câu từ chối đã duyệt | Gợi ý khi gọi lấy từ kho này |
| `recordings` | File + transcript + outcome + số điện thoại | Nghe lại và học lại được |
| `scorecard` | Tiêu chí chấm | Mỗi cuộc gọi có điểm |
| `sim` | Tình huống từ cuộc gọi thật | Đổi kịch bản thì chạy lại được |
| `policy` | Giờ gọi, DNC, không giảm giá, chuyển người | Cuộc gọi dừng đúng luật |

Luồng độc lập:

```text
Ghi âm Zoiper
  -> STT local
  -> tách người nói
  -> người sửa transcript và outcome
  -> đề xuất dòng kịch bản + intent + objection
  -> người duyệt
  -> bật kịch bản
  -> cuộc gọi sau đọc bằng TTS local, hiểu bằng intent local
  -> lưu outcome và ghi âm
  -> học tiếp
```

Trong lúc Zoiper chưa đưa âm thanh cuộc gọi vào máy chủ, hai đường chạy song song:

- Học: file ghi âm Zoiper, xử lý sau cuộc gọi, hoàn toàn trên máy mình.
- Gọi trực tiếp: trình duyệt đọc câu và nghe micro trên máy Windows đang mở Zoiper. Khi có TTS/STT local, thay `speechSynthesis` và Web Speech bằng model đã nạp, vẫn trên máy đó.

## Thứ tự nạp

1. Gom 30–50 file Zoiper có kết quả rõ: chốt, từ chối, hẹn gọi lại, không nghe máy.
2. Chép lời, sửa tay, gán `NV:` / `Khách:`.
3. Bật một kịch bản bảng, thay câu mẫu bằng câu lấy từ các cuộc gọi chốt được.
4. Duyệt thư viện phản đối của mặt hàng đang bán.
5. Tải STT và TTS về đĩa, chép thử 5 file, đo số câu sai.
6. Cho cuộc gọi mới dùng kịch bản đã duyệt.
7. Mỗi tuần lấy cuộc gọi thua, thêm mẫu câu khách, sửa một nhánh, mô phỏng lại.

Mốc đủ để gọi “đã nạp”:

- Có transcript đã sửa cho các cuộc gọi mẫu.
- Có kịch bản đang bật, câu mở đầu là câu cửa hàng.
- Có thư viện phản đối đã duyệt.
- STT và TTS chạy khi không gọi API ngoài.
- Mỗi cuộc gọi lưu outcome, và outcome đó quay lại làm dữ liệu học.

## Việc làm tiếp trên phần mềm

1. Nút chép lời local cho file đã upload, lưu transcript để người sửa.
2. Tách người nói rồi điền sẵn `NV:` / `Khách:`.
3. Màn duyệt dòng đề xuất trước khi vào playbook.
4. `reply()` đi theo nhánh bảng, không chỉ câu mở đầu.
5. Thay giọng trình duyệt bằng TTS local đã nạp.
6. Báo cáo theo kịch bản: tỷ lệ chốt, tỷ lệ nói, phản đối hay gặp.

Chi tiết pha kịch bản nằm ở `docs/desk-kich-ban-lo-trinh.md`.
