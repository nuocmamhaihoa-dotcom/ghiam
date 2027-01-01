const state = {
  view: "reader",
  pageId: "",
  offset: 0,
  limit: 30,
  total: 0,
  postId: null,
};

const token = localStorage.getItem("metaUiToken") || "";

async function api(path, options = {}) {
  const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
  if (token) headers["X-Meta-Token"] = token;
  const res = await fetch(path, Object.assign({}, options, { headers }));
  const type = res.headers.get("content-type") || "";
  const data = type.includes("application/json") ? await res.json().catch(() => ({})) : await res.text();
  if (!res.ok) {
    const detail = data && data.detail ? data.detail : res.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

function fmt(value) {
  if (!value) return "";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString("vi-VN");
}

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function toast(message, bad = false) {
  const el = document.getElementById("toast");
  el.hidden = false;
  el.textContent = message;
  el.className = "toast" + (bad ? " error" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 3200);
}

function dayToUnix(value, end) {
  if (!value) return null;
  const stamp = Date.parse(value + (end ? "T23:59:59Z" : "T00:00:00Z"));
  return Number.isNaN(stamp) ? null : Math.floor(stamp / 1000);
}

function showView(name) {
  state.view = name;
  document.querySelectorAll(".view").forEach((el) => { el.hidden = el.id !== "view-" + name; });
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === name);
  });
  if (name === "pages") loadPages().catch(showError);
  if (name === "library") loadJobs().catch(showError);
  if (name === "settings") {
    loadStatus().catch(showError);
    loadRuns().catch(showError);
  }
}

function showError(err) {
  toast(err.message || String(err), true);
}

function renderAutomation(auto) {
  if (!auto) return;
  const box = document.getElementById("autoOut");
  const enabled = document.getElementById("autoSyncInput");
  const interval = document.getElementById("intervalInput");
  if (enabled) enabled.checked = Boolean(auto.enabled);
  if (interval && !interval.matches(":focus")) interval.value = Math.max(1, Math.round((auto.interval_sec || 900) / 60));
  if (!box) return;
  const last = auto.last_finished_at ? fmt(auto.last_finished_at) : "chưa chạy";
  const mode = auto.token_configured
    ? (auto.enabled ? "Đang tự đồng bộ" : "Tự đồng bộ đang tắt")
    : "Chưa có token nên chưa đồng bộ Facebook";
  box.textContent = `${mode}. Lần gần nhất: ${last}${auto.last_error ? " · " + auto.last_error : ""}`;
}

async function loadStatus() {
  const s = await api("/api/status");
  const auto = s.automation || {};
  document.getElementById("navStatus").innerHTML = [
    `${s.pages} Page · ${s.posts} bài · ${s.comments} comment`,
    s.token_configured ? "Đã có token Graph" : "Chưa có token Graph",
    auto.enabled && s.token_configured ? "Tự đồng bộ đang bật" : "Giao diện tự làm mới",
  ].join("<br>");
  renderAutomation(auto);
  return s;
}

async function loadPageOptions() {
  const payload = await api("/api/pages");
  const select = document.getElementById("pageFilter");
  const current = state.pageId;
  select.innerHTML = `<option value="">Tất cả Page</option>` + payload.data.map((p) => {
    const id = p.graph_id || p.page_id;
    return `<option value="${escapeHtml(id)}">${escapeHtml(p.name)}</option>`;
  }).join("");
  select.value = current;
  return payload.data;
}

async function loadPosts() {
  const params = new URLSearchParams();
  if (state.pageId) params.set("page_id", state.pageId);
  const q = document.getElementById("q").value.trim();
  const since = document.getElementById("since").value;
  const until = document.getElementById("until").value;
  if (q) params.set("q", q);
  if (since) params.set("since", since);
  if (until) params.set("until", until);
  params.set("limit", String(state.limit));
  params.set("offset", String(state.offset));
  const payload = await api("/api/posts?" + params.toString());
  state.total = payload.total || 0;
  const box = document.getElementById("posts");
  document.getElementById("postMeta").textContent = state.total
    ? `${state.offset + 1}–${Math.min(state.offset + payload.data.length, state.total)} / ${state.total} bài`
    : "0 bài";
  document.getElementById("prevBtn").disabled = state.offset <= 0;
  document.getElementById("nextBtn").disabled = state.offset + state.limit >= state.total;
  if (!payload.data.length) {
    box.innerHTML = `<p class="muted">Chưa có bài phù hợp. Thêm Page rồi đồng bộ, hoặc nạp dữ liệu mẫu trong Cài đặt.</p>`;
    return;
  }
  box.innerHTML = payload.data.map((post) => `
    <button class="post ${state.postId === post.id ? "active" : ""}" data-id="${escapeHtml(post.id)}" type="button">
      <h2>${escapeHtml(post.page_name)} · ${escapeHtml(fmt(post.created_time))}</h2>
      <p>${escapeHtml(post.message || "(không có chữ)")}</p>
      <div class="muted">${post.reaction_count ?? 0} cảm xúc · ${post.comment_count ?? 0} comment · ${post.share_count ?? 0} chia sẻ</div>
    </button>
  `).join("");
  box.querySelectorAll(".post").forEach((btn) => {
    btn.addEventListener("click", () => openPost(btn.dataset.id).catch(showError));
  });
}

async function openPost(id) {
  state.postId = id;
  const post = await api("/api/posts/" + encodeURIComponent(id));
  const detail = document.getElementById("detail");
  detail.innerHTML = `
    <div class="muted">${escapeHtml(post.page_name)} · ${escapeHtml(fmt(post.created_time))}</div>
    <p>${escapeHtml(post.message || "")}</p>
    ${post.full_picture ? `<img class="shot" src="${escapeHtml(post.full_picture)}" alt="" />` : ""}
    <p class="muted">${post.reaction_count ?? 0} cảm xúc · ${post.share_count ?? 0} chia sẻ</p>
    <div class="head-actions">
      ${post.permalink_url ? `<a href="${escapeHtml(post.permalink_url)}" target="_blank" rel="noreferrer">Mở trên Facebook</a>` : ""}
      <button class="ghost" id="syncCommentsBtn" type="button">Tải lại comment</button>
    </div>
    <h2>Comment công khai</h2>
    ${post.comments.length ? post.comments.map((c) => `
      <div class="comment ${c.parent_id ? "reply" : ""}">
        <div>${escapeHtml(c.message)}</div>
        <div class="muted">${escapeHtml(fmt(c.created_time))} · ${c.like_count ?? 0} thích</div>
      </div>
    `).join("") : `<p class="muted">Chưa có comment được lưu.</p>`}
  `;
  const btn = document.getElementById("syncCommentsBtn");
  if (btn) {
    btn.addEventListener("click", async () => {
      try {
        const result = await api("/api/posts/" + encodeURIComponent(id) + "/comments/sync", { method: "POST" });
        toast(`Đã lưu ${result.comments_fetched} comment`);
        await openPost(id);
        await loadStatus();
      } catch (err) { showError(err); }
    });
  }
  document.querySelectorAll(".post").forEach((el) => el.classList.toggle("active", el.dataset.id === id));
}

async function loadPages() {
  const rows = await loadPageOptions();
  const box = document.getElementById("pageTable");
  if (!rows.length) {
    box.innerHTML = `<p class="muted">Chưa có Page.</p>`;
    return;
  }
  box.innerHTML = rows.map((p) => `
    <div class="page-row">
      <div>
        <strong>${escapeHtml(p.name)}</strong>
        <div class="muted">${escapeHtml(p.page_id)}${p.graph_id ? " · " + escapeHtml(p.graph_id) : ""} · ${p.post_count} bài · ${p.comment_count} comment</div>
        <div class="muted">${p.last_sync_at ? "Đồng bộ " + escapeHtml(fmt(p.last_sync_at)) : "Chưa đồng bộ"}${p.last_error ? " · " + escapeHtml(p.last_error) : ""}</div>
      </div>
      <div class="row-actions">
        <button class="ghost" data-sync="${escapeHtml(p.page_id)}" type="button">Đồng bộ</button>
        <button class="ghost" data-del="${escapeHtml(p.page_id)}" type="button">Xóa</button>
      </div>
    </div>
  `).join("");
  box.querySelectorAll("[data-sync]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        const result = await api("/api/pages/" + encodeURIComponent(btn.dataset.sync) + "/sync", { method: "POST" });
        toast(`Đã đồng bộ ${result.posts_fetched} bài`);
        await refreshReader();
        await loadPages();
      } catch (err) { showError(err); }
    });
  });
  box.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("Xóa Page này cùng bài và comment đã lưu?")) return;
      try {
        await api("/api/pages/" + encodeURIComponent(btn.dataset.del), { method: "DELETE" });
        toast("Đã xóa Page");
        state.pageId = "";
        await refreshReader();
        await loadPages();
      } catch (err) { showError(err); }
    });
  });
}

async function loadJobs() {
  const payload = await api("/api/cl/jobs");
  const box = document.getElementById("jobs");
  if (!payload.data.length) {
    box.innerHTML = `<p class="muted">Chưa có truy vấn.</p>`;
    return;
  }
  box.innerHTML = payload.data.map((job) => `
    <div class="job">
      <div>
        <strong>${escapeHtml(job.query)}</strong>
        <div class="muted">${escapeHtml(job.status)}${job.result_count != null ? " · " + job.result_count + " kết quả" : ""} · ${escapeHtml(fmt(job.created_at))}</div>
      </div>
      <div class="row-actions">
        <a href="/api/cl/jobs/${job.id}/notebook">Tải notebook</a>
        <button class="ghost" data-record="${job.id}" type="button">Ghi tổng hợp</button>
      </div>
    </div>
  `).join("");
  box.querySelectorAll("[data-record]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const matched = prompt("Số bài khớp sau khi chạy trong SRE?");
      if (matched == null) return;
      const notes = prompt("Ghi chú tổng hợp, không dán nội dung bài", "") || "";
      try {
        await api("/api/cl/jobs/" + btn.dataset.record + "/record", {
          method: "POST",
          body: JSON.stringify({ matched: Number(matched), notes }),
        });
        toast("Đã ghi số liệu tổng hợp");
        await loadJobs();
      } catch (err) { showError(err); }
    });
  });
}

async function loadRuns() {
  const payload = await api("/api/sync-runs");
  const box = document.getElementById("runs");
  if (!payload.data.length) {
    box.innerHTML = `<p class="muted">Chưa có lần đồng bộ.</p>`;
    return;
  }
  box.innerHTML = payload.data.map((run) => `
    <div class="comment">
      <div>${escapeHtml(run.page_id)} · ${escapeHtml(run.status)}</div>
      <div class="muted">${escapeHtml(fmt(run.finished_at || run.started_at))} · ${run.posts_fetched} bài · ${run.comments_fetched} comment</div>
      ${run.detail ? `<div class="error">${escapeHtml(run.detail)}</div>` : ""}
    </div>
  `).join("");
}

async function refreshReader() {
  await loadStatus();
  await loadPageOptions();
  await loadPosts();
}

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => showView(btn.dataset.view));
});
document.getElementById("searchBtn").addEventListener("click", () => {
  state.offset = 0;
  loadPosts().catch(showError);
});
document.getElementById("q").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    state.offset = 0;
    loadPosts().catch(showError);
  }
});
document.getElementById("pageFilter").addEventListener("change", (ev) => {
  state.pageId = ev.target.value;
  state.offset = 0;
  loadPosts().catch(showError);
});
document.getElementById("prevBtn").addEventListener("click", () => {
  state.offset = Math.max(0, state.offset - state.limit);
  loadPosts().catch(showError);
});
document.getElementById("nextBtn").addEventListener("click", () => {
  state.offset += state.limit;
  loadPosts().catch(showError);
});
document.getElementById("syncAllBtn").addEventListener("click", async () => {
  try {
    const result = await api("/api/sync", { method: "POST" });
    const failed = result.data.filter((row) => row.error).length;
    toast(failed ? `Đồng bộ xong, ${failed} Page lỗi` : "Đã đồng bộ tất cả Page", Boolean(failed));
    await refreshReader();
  } catch (err) { showError(err); }
});
document.getElementById("exportBtn").addEventListener("click", () => {
  const params = new URLSearchParams();
  if (state.pageId) params.set("page_id", state.pageId);
  const q = document.getElementById("q").value.trim();
  if (q) params.set("q", q);
  window.location.href = "/api/export.csv?" + params.toString();
});
document.getElementById("addPagesBtn").addEventListener("click", async () => {
  const text = document.getElementById("pageInput").value;
  try {
    const result = await api("/api/pages", { method: "POST", body: JSON.stringify({ text }) });
    const hint = result.token_configured
      ? `Đã thêm ${result.inserted.length} Page và thử đồng bộ.`
      : `Đã thêm ${result.inserted.length} Page. Lưu token rồi đồng bộ để lấy bài thật.`;
    document.getElementById("addPagesHint").textContent = hint;
    document.getElementById("pageInput").value = "";
    toast(hint);
    await loadPages();
    await refreshReader();
  } catch (err) { showError(err); }
});
document.getElementById("eligibilityBtn").addEventListener("click", async () => {
  try {
    const result = await api("/api/cl/eligibility", {
      method: "POST",
      body: JSON.stringify({
        academic_or_nonprofit: document.getElementById("elAcademic").checked,
        public_interest_research: document.getElementById("elPublic").checked,
        can_use_sre: document.getElementById("elSre").checked,
        will_not_export_raw: document.getElementById("elNoExport").checked,
        sanctioned_jurisdiction: document.getElementById("elSanctioned").checked,
      }),
    });
    const box = document.getElementById("eligibilityOut");
    box.className = "result " + (result.eligible_to_apply ? "ok" : "warn");
    box.textContent = result.eligible_to_apply
      ? "Đủ điều kiện để nộp đơn. " + result.next_step
      : result.blockers.join("\n") + "\n" + result.next_step;
  } catch (err) { showError(err); }
});
document.getElementById("planBtn").addEventListener("click", async () => {
  try {
    const job = await api("/api/cl/plan", {
      method: "POST",
      body: JSON.stringify({
        q: document.getElementById("clQuery").value,
        since: dayToUnix(document.getElementById("clSince").value, false),
        until: dayToUnix(document.getElementById("clUntil").value, true),
      }),
    });
    document.getElementById("planOut").textContent = `Đã tạo job #${job.id}. Tải notebook để chạy trong SRE.`;
    await loadJobs();
  } catch (err) { showError(err); }
});
document.getElementById("mockBtn").addEventListener("click", async () => {
  try {
    const result = await api("/api/cl/mock", {
      method: "POST",
      body: JSON.stringify({ q: document.getElementById("clQuery").value || "ha noi" }),
    });
    document.getElementById("planOut").textContent =
      `Thử trên dữ liệu giả: ${result.matched} bài, ${result.comments} comment, ${result.shares} chia sẻ.`;
  } catch (err) { showError(err); }
});
document.getElementById("saveTokenBtn").addEventListener("click", async () => {
  try {
    const result = await api("/api/settings/token", {
      method: "POST",
      body: JSON.stringify({
        access_token: document.getElementById("tokenInput").value,
        app_id: document.getElementById("appIdInput").value,
        app_secret: document.getElementById("appSecretInput").value,
      }),
    });
    document.getElementById("tokenInput").value = "";
    document.getElementById("appSecretInput").value = "";
    const synced = result.synced && result.synced.pages ? result.synced.pages.length : 0;
    toast(result.token_configured ? `Đã lưu token${synced ? ", đã tự đồng bộ " + synced + " Page" : ""}` : "Đã lưu nhưng chưa đủ để gọi Graph");
    await refreshReader();
  } catch (err) { showError(err); }
});
document.getElementById("doctorBtn").addEventListener("click", async () => {
  try {
    const result = await api("/api/doctor");
    document.getElementById("doctorOut").textContent = JSON.stringify(result, null, 2);
  } catch (err) { showError(err); }
});
document.getElementById("demoBtn").addEventListener("click", async () => {
  try {
    const result = await api("/api/demo", { method: "POST" });
    toast(`Đã nạp ${result.posts} bài mẫu`);
    await refreshReader();
    await loadRuns();
  } catch (err) { showError(err); }
});

document.getElementById("saveAutoBtn").addEventListener("click", async () => {
  try {
    const minutes = Number(document.getElementById("intervalInput").value || 15);
    const result = await api("/api/automation", {
      method: "POST",
      body: JSON.stringify({
        enabled: document.getElementById("autoSyncInput").checked,
        interval_sec: Math.max(60, Math.round(minutes * 60)),
      }),
    });
    renderAutomation(result);
    toast("Đã lưu chế độ tự động");
  } catch (err) { showError(err); }
});
document.getElementById("syncNowBtn").addEventListener("click", async () => {
  try {
    const result = await api("/api/automation/sync", { method: "POST" });
    if (result.skipped === "missing_token") toast("Chưa có token Graph", true);
    else toast(`Đã đồng bộ ${result.pages.length} Page`);
    await refreshReader();
    await loadRuns();
  } catch (err) { showError(err); }
});

refreshReader().catch(showError);
setInterval(() => {
  if (document.hidden) return;
  refreshReader().catch(() => {});
  if (state.postId) openPost(state.postId).catch(() => {});
}, 20000);
