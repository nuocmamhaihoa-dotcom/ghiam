# Kế hoạch triển khai Meta Hướng 2 & 3 (khả thi)

Tài liệu này bổ sung **PA1 browser** (comment trên URL bài viết) bằng hai kênh **chính thức** của Meta.

| Hướng | Công nghệ | Chạy ở đâu | Output trong repo |
|-------|-----------|------------|-------------------|
| **H2** | Graph API + **Page Public Content Access (PPCA)** | Server/VPS của bạn | `meta_pages`, `meta_page_posts`, CLI `fb-poller meta` |
| **H3** | **Content Library API** | **Meta Secure Research Environment (SRE)** only | Query plan + template notebook, **không** export raw |

---

## Phase 0 — Chuẩn bị chung (Tuần 1)

### 0.1 Tổ chức & pháp lý

- [ ] Xác nhận use case với Meta ToS (monitor Page công khai / nghiên cứu phi lợi nhuận).
- [ ] Tạo **Meta Business Portfolio** + verify doanh nghiệp (bắt buộc cho PPCA).
- [ ] Phân vai: Owner app, System User, người nộp App Review.

### 0.2 Hạ tầng phần mềm (đã scaffold trong repo)

```bash
cd /path/to/ghiam
pip install -e .
cp .env.example .env   # nếu có — hoặc thêm biến dưới đây
fb-poller init-db
fb-poller meta init-db
```

Biến môi trường **Hướng 2**:

```env
META_GRAPH_ACCESS_TOKEN=        # System User token (khuyến nghị)
META_GRAPH_API_VERSION=v21.0
META_GRAPH_PAGES_FILE=data/meta_pages.txt
```

---

## Phase 1 — Hướng 2: PPCA + Graph API (Tuần 2–6)

### 1.1 Đăng ký app Meta

1. [developers.facebook.com](https://developers.facebook.com/) → **Create App** → loại **Business**.
2. Thêm sản phẩm **Facebook Login for Business** (nếu cần OAuth admin) và **Webhooks** (tuỳ chọn).
3. **App Review** → xin feature **Page Public Content Access (PPCA)**.
   - Mô tả: đọc `published_posts` của danh sách Page công khai; không lưu PII người dùng.
   - Screencast: dashboard nội bộ + `fb-poller meta list-posts`.
4. **Business verification** hoàn tất trước khi PPCA được duyệt.

### 1.2 Token vận hành (khuyến nghị Meta)

| Bước | Việc cần làm |
|------|----------------|
| 1 | Business Settings → **System Users** → tạo system user |
| 2 | Gán asset App + quyền đọc Page public content |
| 3 | Generate token → lưu vào secret manager (không commit) |
| 4 | Rotate token theo lịch; monitor `x-app-usage` |

### 1.3 Luồng đồng bộ (đã code)

```
data/meta_pages.txt  →  fb-poller meta import-pages
                      →  fb-poller meta sync-all  (cron mỗi 15–60 phút)
                      →  SQLite/Postgres meta_page_posts
```

Lệnh:

```bash
echo "MetaVietnam" >> data/meta_pages.txt    # username hoặc numeric page id
fb-poller meta import-pages data/meta_pages.txt
fb-poller meta sync-page MetaVietnam
fb-poller meta list-posts --limit 10
```

**Giới hạn API (thiết kế sẵn):**

- `limit` ≤ 100/request; ~600 ranked posts/năm/Page.
- Backoff khi code `613`, `4`, `17` (đã implement trong `meta_public/graph/rate_limit.py`).
- Post share từ nguồn không visible → có thể thiếu `message`.

### 1.4 Tích hợp với PA1 (comment poller)

1. Export permalink từ Graph → đưa vào `data/posts.txt`:

```sql
-- ví dụ: permalink_url từ meta_page_posts
SELECT permalink_url FROM meta_page_posts WHERE page_id = '...' ORDER BY created_time DESC LIMIT 50;
```

2. `fb-poller import-urls data/posts.txt` → tier hot/warm như hiện tại.

**Kiến trúc mục tiêu:**

```
[PPCA Sync] ──► meta_page_posts ──► (filter mới) ──► posts PA1 ──► comment poller
```

### 1.5 Cron & quan sát

| Job | Tần suất | Ghi chú |
|-----|----------|---------|
| `meta sync-all` | 15–60 phút | Giảm khi gần rate limit |
| `meta list-posts` | ad-hoc | Debug |
| Push metrics | optional | Mở rộng `fb_poller/obs/metrics.py` |

Checkpoint: **≥ 5 Page công khai**, sync ổn định 7 ngày, export URL sang PA1.

---

## Phase 2 — Hướng 3: Content Library API (Tuần 3–12)

### 2.1 Điều kiện đủ (ngoài code)

- Affiliation **học thuật / phi lợi nhuận** (theo [Transparency Center](https://transparency.meta.com/researchtools/meta-content-library/)).
- Đơn qua **Research Tools Manager** → review **CASD**.
- Chấp nhận: **phân tích trong SRE/cleanroom**, **cấm tải raw data** ra ngoài.

### 2.2 Hai luồng song song với H2

| Nhu cầu | Dùng H2 | Dùng H3 |
|---------|---------|---------|
| Theo dõi **danh sách Page cố định** | ✅ PPCA | Không cần |
| Tìm post theo **từ khóa / OR / NOT** toàn archive | Hạn chế | ✅ `search/facebook_posts` |
| Nghiên cứu thống kê (100k kết quả/query) | Không | ✅ |
| Vận hành SaaS trên VPS tự host | ✅ | ❌ |

### 2.3 Quy trình làm việc trong SRE

1. Trên máy dev (repo này), soạn truy vấn:

```bash
fb-poller meta cl-plan \
  --q '"điện thoại" & (Samsung | Apple)' \
  --since 1704067200 \
  --until 1735689600
```

→ File `data/content_library_exports/last_query_plan.json` + bản ghi `meta_cl_jobs`.

2. Trong SRE: mở notebook Python, dùng client Meta, copy logic từ:

   `meta_public/content_library/sre_runner_template.py`

3. **Chỉ lưu aggregate** (count, histogram, model coefficients) — không ghi từng `text` post ra USB/cloud.

4. Ghi chú kết quả vào `meta_cl_jobs.notes` (số lượng, ngày chạy) để audit nội bộ.

### 2.4 Async search (scale)

Khi query lớn, dùng **asynchronous search** của Content Library (theo changelog Meta v5+):

- Submit job → poll status → lấy trang kết quả trong SRE.
- Repo local chỉ lưu `job_id` + metadata (nếu Meta cho phép ghi trong SRE).

### Checkpoint H3

- [ ] Đơn CASD **approved**
- [ ] Chạy thử 1 query trong SRE, có summary `matched` / `with_text`
- [ ] Quy trình nội bộ vetted (compliance không export raw)

---

## Phase 3 — Hợp nhất vận hành (Tuần 6–8)

### 3.1 PostgreSQL (tuỳ chọn production)

Đổi `DATABASE_URL=postgresql+asyncpg://...` — schema Meta dùng chung `Base` với PA1.

### 3.2 Ma trận rủi ro

| Rủi ro | Giảm thiểu |
|--------|------------|
| PPCA bị từ chối | Bắt đầu với Page bạn quản lý (`pages_read_*`) để pilot |
| Rate limit | System user token, sync spacing, `max_posts_per_page_per_run` |
| CL không đủ điều kiện tổ chức | Chỉ H2; đối tác học thuật host SRE |
| PA1 + Graph trùng URL | Dedup theo `permalink_url` / normalize URL |

### 3.3 KPI đề xuất

- H2: % Page sync thành công; độ trễ bài mới (Graph `created_time` → có trong DB).
- H3: số query hoàn thành / tháng; zero violation export.
- PA1: giữ KPI hiện tại (hot interval, p95).

---

## Checklist nhanh

**Hướng 2 — tuần này**

1. Business verify + tạo app
2. Nộp PPCA
3. `META_GRAPH_ACCESS_TOKEN` + `meta import-pages` + `meta sync-all`

**Hướng 3 — song song**

1. Nộp đơn Research Tools Manager
2. `meta cl-plan` cho từng nghiên cứu
3. Chạy template trong SRE khi được duyệt

---

## Tham chiếu code

| Thành phần | Path |
|------------|------|
| Graph client + sync | `meta_public/graph/` |
| CL query builder | `meta_public/content_library/query_builder.py` |
| SRE template | `meta_public/content_library/sre_runner_template.py` |
| CLI | `fb-poller meta …` hoặc `meta-public …` |
| Models DB | `meta_public/storage/models.py` |