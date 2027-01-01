# Phân tích cuộc gọi — tính năng tổng hợp từ phần mềm thị trường

Tài liệu này liệt kê tính năng phân tích ghi âm mà các nhóm phần mềm đang bán, rồi ghi rõ phần nào đã gắn vào phần phân tích cuộc gọi của phần mềm PC. Học cấu trúc tính năng. Không chép kịch bản, giọng, hay dữ liệu khách của họ.

Nhóm tham khảo:

- Conversation intelligence: Gong, Observe.AI, CallMiner, Chorus, Zoom Revenue Accelerator.
- Trợ lý lúc gọi: Balto, Cresta.
- Tổng đài và callbot Việt Nam: FPT AI Engage, Viettel Cyberbot, StringeeX, Callio, OMICall.
- Máy dò hộp thư: VICIdial AMD, AMDY, VM Hunter.

## Đã gắn vào tab Phân tích

| Tính năng thị trường | Phần mềm của mình đo gì |
| --- | --- |
| Chép lời | Có lời thoại, độ tin STT khi đã cài model |
| Tách người nói | Lượt nhân viên / khách, kênh stereo, chồng tiếng, chen lời |
| Talk / listen | Tỷ lệ nhân viên nói, tỷ lệ khách nói |
| Im lặng | Tỷ lệ im, khoảng im dài nhất, im đầu và cuối file |
| Chất lượng ghi âm | SNR, âm lượng, méo tiếng, jitter, shimmer, cao độ |
| Scorecard | Điểm chất lượng, điểm cuộc gọi, sẵn sàng / cần duyệt |
| Phản đối | Chủ đề giá, giao hàng, hạn dùng, đổi trả, tin cậy |
| Tín hiệu mua | Hỏi giá, xin giao, đồng ý chốt |
| Câu hỏi bỏ ngỏ | Câu nhân viên hỏi mà khách chưa trả lời |
| Cảm xúc ngắn | Bực, vội, thân thiện, trung tính |
| Kết quả cuộc gọi | Quan tâm, đặt, xác nhận, từ chối, gọi lại, không nghe |
| Hộp thư / máy bận | Nhãn AMD từ lời và tín hiệu cuộc ngắn |
| Bài học | Câu nhân viên mẫu, loại bài học, chặn câu tự giảm giá |
| Kho giọng | Clip nhân viên đạt SNR, loại clip kém, không cắt giọng khách |
| Che dữ liệu | Che số điện thoại trước khi lưu bài học |
| Tự phân tích 100% file mới | File trên đĩa được phân tích, không lấy mẫu |
| Tái tạo giọng nhân viên | HNR, F1/F2, biên độ cao độ, nghiêng phổ, băng thông, đuôi vang, giây NV sạch, thanh điệu, từ đệm, nhịp nghỉ, điểm và mức instant/studio |

## Cần model hoặc duyệt thêm

| Tính năng | Điều kiện |
| --- | --- |
| Chép lời khi file không có sẵn chữ | Cài `requirements-voice.txt` và model Whisper |
| Tách người nói chính xác hơn | pyannote nếu đã cài |
| Gợi ý câu ngay lúc đang gọi | Bàn gọi `/ban`, không nằm trong file ghi âm đã lưu |
| So nhân viên giỏi với trung bình | Cần nhiều file đã gán mã nhân viên |
| A/B kịch bản theo tỷ lệ chốt | Cần gắn mã kịch bản vào từng cuộc |
| Nhắc tên đối thủ | Cần danh sách thương hiệu cửa hàng tự khai |

Số liệu tổng nằm trên tab **Phân tích** và `data/pc-voice-lab/lab-dashboard.json`. Từng file nằm trong `data/pc-voice-lab/reports/`.
