# Đọc bài Page công khai: Hướng 2 và Hướng 3

Phần mềm đọc **bài viết và comment công khai của Facebook Page** bằng API chính thức của Meta.

| Hướng | Việc phần mềm làm | Điều kiện Meta |
|---|---|---|
| **H2 — Graph API** | Đồng bộ bài, nội dung, comment của danh sách Page; xem trên giao diện local | Page bạn quản lý: token Page + `pages_read_engagement`, `pages_read_user_content`. Page bên thứ ba: **Page Public Content Access** + xác minh doanh nghiệp |
| **H3 — Content Library** | Lập truy vấn, sinh notebook, ghi số liệu tổng hợp | Tổ chức học thuật/phi lợi nhuận, duyệt CASD, phân tích trong **SRE**. Cấm tải raw data ra ngoài |

Hồ sơ cá nhân, nhóm kín và feed bạn bè không nằm trong hai hướng này.

## Chạy ngay khi chưa có token

```bash
./scripts/start-reader.sh
```

Lệnh này tự tạo môi trường nếu chưa có, tự nạp dữ liệu mẫu khi chưa có token, mở giao diện, và tự đồng bộ định kỳ sau khi đã lưu token.

Mở http://127.0.0.1:8091. Giao diện có 4 phần: Đọc bài, Page, Content Library, Cài đặt.

- Đọc bài: lọc theo Page, ngày, từ khóa trong bài hoặc comment; mở bài để xem nội dung; xuất CSV
- Page: thêm bằng URL/username/ID, đồng bộ từng Page, xóa Page
- Content Library: kiểm tra điều kiện, tạo truy vấn, tải notebook, ghi số liệu tổng hợp
- Cài đặt: lưu token Graph, kiểm tra kết nối, nạp dữ liệu mẫu, xem nhật ký đồng bộ

Dữ liệu mẫu là fixture local, không phải bài Facebook thật.

## Hướng 2 — vận hành với Graph API

### 1. Tạo app và token

1. Tạo Business app tại https://developers.facebook.com/
2. Với Page bạn quản lý: lấy Page access token, cấp `pages_read_engagement` và `pages_read_user_content`
3. Với Page bên thứ ba: xác minh doanh nghiệp, nộp App Review cho **Page Public Content Access**
4. Tạo System User token để giảm rate limit
5. Trước khi nộp review, gọi thử API ít nhất một lần trên Page mà admin Page cũng có vai trò trên app

Ghi vào `.env`:

```env
META_GRAPH_ACCESS_TOKEN=
META_GRAPH_APP_ID=
META_GRAPH_APP_SECRET=
META_GRAPH_API_VERSION=v27.0
```

Nếu chưa có user/system token, phần mềm dùng app token `APP_ID|APP_SECRET`. App token chỉ đủ cho một phần dữ liệu Page công khai không bị hạn chế, và chỉ sau khi PPCA được duyệt.

### 2. Đồng bộ và đọc

```bash
fb-poller meta doctor --page YOUR_PAGE
fb-poller meta import-pages data/meta_pages.txt
fb-poller meta sync-all
fb-poller meta list-posts --limit 20
fb-poller meta show-post PAGEID_POSTID
fb-poller meta serve
fb-poller meta watch --interval-sec 900
```

`data/meta_pages.txt` nhận Page ID, username hoặc URL Page, mỗi dòng một Page.

Lệnh khác:

- `fb-poller meta search-pages "tu khoa"` — cần PPCA hoặc PPMA
- `fb-poller meta sync-comments POST_ID`
- `fb-poller meta export-pa1-urls --out data/posts_from_graph.txt` — chỉ khi vẫn muốn đưa URL sang poller comment PA1

### 3. Giới hạn cần giữ trong vận hành

- Mỗi request tối đa 100 bài; Graph thường chỉ trả khoảng 600 bài xếp hạng mỗi năm cho mỗi Page
- Lần sync sau chỉ lấy 100 bài mới nhất, trừ khi dùng `--full`
- Comment lấy qua `/{post-id}/comments`. Với PPCA, Meta có thể không trả comment `id`; phần mềm tự tạo khóa ổn định từ nội dung và thời gian
- Không lưu tên người bình luận
- Khi gần rate limit, client tự chậm lại và retry các lỗi tạm thời

### 4. Việc Meta phải duyệt, phần mềm không tự làm được

- Business Verification
- App Review PPCA, kèm mô tả use case: phân tích và hiển thị bài/comment công khai của Page
- Ít nhất một lời gọi API thành công trong 30 ngày trước khi nộp
- Quay video màn hình: `fb-poller meta serve` → chọn Page → mở bài → xem comment

## Hướng 3 — Content Library

Content Library tìm bài công khai theo từ khóa trên Page, nhóm công khai, sự kiện và một phần profile đủ điều kiện. Kết quả chỉ được phân tích trong cleanroom.

### 1. Kiểm tra điều kiện

```bash
fb-poller meta cl-eligibility \
  --academic/--no-academic \
  --public-interest/--no-public-interest \
  --sre/--no-sre \
  --no-export/--export \
  --sanctioned/--no-sanctioned
```

Nếu không đủ điều kiện, dùng Hướng 2 cho danh sách Page đã biết.

Nộp đơn: https://transparency.meta.com/researchtools/meta-content-library/

### 2. Soạn truy vấn trên máy local

Content Library chỉ nhận **từ đơn**. Không dùng cụm trong ngoặc kép. Toán tử: `&` hoặc khoảng trắng = AND, `|` = OR, `-` = NOT.

```bash
fb-poller meta cl-plan --q "giao & thong & ha & noi" --since 1767225600 --until 1798761600
fb-poller meta cl-mock --q "ha noi"
fb-poller meta cl-jobs
```

`cl-plan` ghi:

- `data/content_library_exports/last_query_plan.json`
- notebook Python để copy vào SRE
- job `planned` trong DB

`cl-mock` chỉ chạy trên dữ liệu giả để kiểm tra bước tổng hợp.

### 3. Chạy trong SRE

1. Mở notebook Python trong Meta Secure Research Environment
2. Dán nội dung file `cl_query_*.py`
3. Notebook gọi `facebook/posts/preview`, phân trang, rồi **chỉ in summary**
4. Không ghi `text` từng bài ra file mang ra ngoài
5. Ghi số liệu tổng hợp về máy local:

```bash
fb-poller meta cl-record JOB_ID --matched 120 --notes "120 bai, tap trung 2026-12"
```

Truy vấn đồng bộ tối đa khoảng 1.000 kết quả. Muốn nhiều hơn thì dùng async search trong SRE, trần khoảng 100.000 kết quả mỗi truy vấn.

## Kiến trúc

```
data/meta_pages.txt
        │
        ▼
Graph API  ──► meta_pages / meta_page_posts / meta_page_comments
        │
        ├── fb-poller meta serve     giao diện đọc
        └── fb-poller meta watch     đồng bộ định kỳ

cl-plan ──► notebook SRE ──► summary ──► cl-record
```

Code chính:

- `meta_public/graph/` — client, sync, doctor
- `meta_public/web.py` + `meta_public/static/index.html` — giao diện
- `meta_public/content_library/` — truy vấn, notebook, tổng hợp
- CLI: `fb-poller meta …`
