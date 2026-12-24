var state = {
  days: 1, owner: "", search: "", data: null, onlyPosted: true,
  accountSort: { key: "play", dir: "desc" },
  ownerView: "summary",
  ownerSort: { key: "play", dir: "desc" },
  growthSort: { key: "play", dir: "desc" },
  videoSort: { key: "create_time", dir: "desc" },
  ownerData: null, growthData: null, accountData: null,
  logFilter: { event: "", q: "" },
  funnelMonth: "", funnelData: null,
  revenueOwner: "", revenueAccount: "", revenueData: null,
  revenueScrollToAccounts: false, revenueScrollToVideos: false,
  routerPreview: null
};

function fmt(n) {
  n = Number(n || 0);
  if (n >= 100000000) return (n / 100000000).toFixed(2) + "亿";
  if (n >= 10000) return (n / 10000).toFixed(1) + "万";
  return n.toLocaleString("zh-CN");
}
function pctText(part, total) {
  part = Number(part || 0);
  total = Number(total || 0);
  if (!total) return "—";
  return (part * 100 / total).toFixed(1) + "%";
}
function fmtTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false }) : "--";
}
function fmtDate(ts) {
  return ts ? new Date(ts * 1000).toLocaleDateString("zh-CN") : "--";
}
function fmtDateTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false }) : "--";
}
function fmtDuration(sec) {
  if (sec == null || isNaN(Number(sec))) return "--";
  sec = Math.max(0, Math.round(Number(sec)));
  var minutes = Math.floor(sec / 60);
  var seconds = sec % 60;
  return minutes + ":" + String(seconds).padStart(2, "0");
}
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
    return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
  });
}
function profileLink(username) {
  return '<a class="home-link" target="_blank" rel="noopener noreferrer" title="打开 TikTok 主页" href="https://www.tiktok.com/@' +
    encodeURIComponent(username) + '">主页</a>';
}
function sortRows(rows, sort, valueOf, textKeys) {
  textKeys = textKeys || [];
  return rows.slice().sort(function (a, b) {
    var av = valueOf(a, sort.key);
    var bv = valueOf(b, sort.key);
    if (av == null && bv == null) return 0;
    if (av == null) return 1;
    if (bv == null) return -1;
    if (textKeys.indexOf(sort.key) >= 0) {
      var cmp = String(av).localeCompare(String(bv), "zh-CN");
      return sort.dir === "asc" ? cmp : -cmp;
    }
    av = Number(av || 0);
    bv = Number(bv || 0);
    return sort.dir === "asc" ? av - bv : bv - av;
  });
}

async function load() {
  var res = await fetch("/api/overview?days=" + state.days, { cache: "no-store", credentials: "include" });
  if (res.status === 401) { location.href = "/login"; return; }
  var data = await res.json();
  if (res.status === 403 && data.must_change_password) { location.href = "/change-password"; return; }
  state.data = data;
  if (!data.ok) {
    var el = document.getElementById("status");
    el.textContent = data.error || "暂无数据";
    el.className = "status err";
    return;
  }
  render(data);
}

function render(data) {
  var k = data.kpis;
  state.days = (typeof data.selected_days !== "undefined") ? data.selected_days : data.range_days;
  state.user = data.user || null;
  var isAdmin = !!(data.user && data.user.role === "admin");
  var isViewer = !!(data.user && data.user.role === "viewer");
  var canViewReports = !!(data.user && ["admin", "leader", "viewer"].indexOf(data.user.role) >= 0);
  var canViewLowFollowers = !!(data.user && ["admin", "leader", "owner"].indexOf(data.user.role) >= 0);
  var canViewRevenue = !!(data.user);
  var canControlRouter = !!(data.user && ["admin", "leader"].indexOf(data.user.role) >= 0 && data.config && data.config.router_control_enabled);
  document.getElementById("manageBtn").classList.toggle("hidden", !isAdmin);
  document.getElementById("logsBtn").classList.toggle("hidden", !canViewReports);
  document.getElementById("funnelBtn").classList.toggle("hidden", !canViewReports);
  document.getElementById("lowFollowersBtn").classList.toggle("hidden", !canViewLowFollowers);
  document.getElementById("revenueBtn").classList.toggle("hidden", !canViewRevenue);
  document.getElementById("routerBtn").classList.toggle("hidden", !canControlRouter);
  document.getElementById("refresh").classList.toggle("hidden", !isAdmin);
  document.getElementById("settingsBtn").classList.toggle("hidden", !isAdmin);
  document.querySelector(".accounts-card").classList.toggle("hidden", isViewer);
  document.querySelector(".day-picker").classList.toggle("hidden", isViewer);
  if (isViewer) document.getElementById("dayCard").classList.add("hidden");
  document.getElementById("userBadge").textContent = data.user
    ? (isAdmin
      ? "管理员"
      : data.user.role === "leader"
        ? "组长：" + (data.user.owners || []).join("、")
        : data.user.role === "viewer"
          ? "公司大屏"
        : "负责人：" + (data.user.owner || ""))
    : "";
  var status = document.getElementById("status");
  var errors = Number(data.state.last_error_count || 0);
  status.textContent = data.collecting ? "采集中" : (errors ? "最近一轮 " + errors + " 个账号异常" : "运行正常");
  status.className = "status" + (data.collecting || !errors ? "" : " warn");
  document.getElementById("updated").textContent = "更新于 " + fmtTime(data.state.last_success_at);
  var rosterCount = typeof data.roster_total !== "undefined" ? data.roster_total : data.accounts.length;
  var rocketCount = Number(data.rocket_total || 0);
  document.getElementById("rosterBadge").textContent =
    "新过中号 " + rosterCount + " 个" + (rocketCount ? " · 小火箭 " + rocketCount + " 个" : "");
  document.getElementById("rosterBadge").title =
    (data.owner_total || 0) + " 位负责人" +
    (data.monitored_total ? " · 监控账号 " + data.monitored_total + " 个" : "");
  document.getElementById("dataDate").textContent = k.period_label + " " +
    (data.range_days > 1 ? k.start + " ~ " + k.date : k.date);
  document.querySelectorAll("#rangeSeg button").forEach(function (btn) {
    btn.classList.toggle("active", Number(btn.dataset.days) === state.days);
  });
  document.getElementById("nextRun").textContent =
    data.state.next_run_at ? "下次 " + fmtTime(data.state.next_run_at) : "";

  var cards = [
    ["发布账号", k.accounts_posted, "负责人 " + (k.owners_posted || 0) + " 位"],
    ["发布视频", k.videos_posted, k.period_label],
    ["播放量", k.play, k.period_label + "发布视频累计"],
    ["爱心", k.like, k.period_label + "点赞"],
    ["评论", k.comment, k.period_label],
    ["收藏", k.save, k.period_label],
    ["转发", k.share, k.period_label],
    ["粉丝量", k.followers, k.period_label + "发布账号"]
  ];
  document.getElementById("kpis").innerHTML = cards.map(function (c) {
    return '<div class="kpi"><div class="label">' + c[0] + '</div><div class="value">' +
      fmt(c[1]) + '</div><div class="foot">' + esc(c[2] || "") + "</div></div>";
  }).join("");

  var owners = [];
  data.owners.forEach(function (o) { if (owners.indexOf(o.owner) < 0) owners.push(o.owner); });
  document.getElementById("ownerFilter").innerHTML =
    '<option value="">全部负责人</option>' +
    owners.sort().map(function (o) {
      return '<option value="' + esc(o) + '"' + (o === state.owner ? " selected" : "") + ">" + esc(o) + "</option>";
    }).join("");

  var shownOwners = data.owners.filter(function (o) {
    if (state.owner && o.owner !== state.owner) return false;
    if (state.onlyPosted && !o.videos) return false;
    return true;
  });
  document.querySelector("#ownerTable tbody").innerHTML = shownOwners.map(function (o) {
    return '<tr><td><a class="link" href="#/owner/' + encodeURIComponent(o.owner) + '">' + esc(o.owner) +
      "</a></td><td>" + o.accounts + "</td><td>" + (o.accounts_posted || 0) +
      "</td><td>" + o.videos + "</td><td>" + fmt(o.play) + "</td><td>" + fmt(o.like) +
      "</td><td>" + fmt(o.comment) + "</td><td>" + fmt(o.save) + "</td><td>" + fmt(o.share) +
      "</td><td>" + fmt(o.hearts) + "</td><td>" + fmt(o.followers) + "</td></tr>";
  }).join("") || '<tr><td colspan="11" class="hint">暂无数据</td></tr>';

  renderChart(data.days);
  var chartCard = document.getElementById("chartCard");
  chartCard.style.display = data.range_days === 1 ? "none" : "";
  document.querySelector(".grid").classList.toggle("single", data.range_days === 1);

  var q = state.search.trim().toLowerCase();
  var accounts = data.accounts.filter(function (a) {
    if (state.owner && a.owner !== state.owner) return false;
    if (state.onlyPosted && !a.videos) return false;
    if (!q) return true;
    return (a.username + " " + a.owner + " " + (a.phone_id || "")).toLowerCase().indexOf(q) >= 0;
  });
  accounts.sort(function (a, b) {
    var key = state.accountSort.key;
    var av = a[key];
    var bv = b[key];
    if (key === "username" || key === "owner" || key === "status" || key === "phone_id") {
      av = String(av || "");
      bv = String(bv || "");
      return state.accountSort.dir === "asc"
        ? av.localeCompare(bv, "zh-CN")
        : bv.localeCompare(av, "zh-CN");
    }
    av = Number(av || 0);
    bv = Number(bv || 0);
    return state.accountSort.dir === "asc" ? av - bv : bv - av;
  });
  document.querySelectorAll("#accountTable thead th[data-sort]").forEach(function (th) {
    var active = th.dataset.sort === state.accountSort.key;
    th.classList.toggle("sorted", active);
    th.dataset.dir = active ? state.accountSort.dir : "";
  });
  document.getElementById("accountHint").textContent =
    accounts.length + " 个账号 · 点击表头排序";
  document.querySelector("#accountTable tbody").innerHTML = accounts.map(function (a) {
    var statusText = (a.status || "").replace("【", "").replace("】", "") || "--";
    return '<tr><td class="acct"><a class="link" href="#/account/' + encodeURIComponent(a.username) + '">@' + esc(a.username) + "</a></td><td>" + profileLink(a.username) + "</td><td>" + esc(a.phone_id || "--") + "</td><td>" + esc(a.owner) +
      '</td><td><span class="pill">' + esc(statusText) + "</span></td><td>" + a.videos +
      "</td><td>" + fmt(a.play) + "</td><td>" + fmt(a.like) + "</td><td>" + fmt(a.comment) +
      "</td><td>" + fmt(a.save) + "</td><td>" + fmt(a.share) + "</td><td>" + fmt(a.hearts) +
      "</td><td>" + fmt(a.followers) + "</td><td>" + fmtDateTime(a.last_post) + "</td></tr>";
  }).join("") || '<tr><td colspan="14" class="hint">暂无数据</td></tr>';

  renderScheduleInputs(data.config.schedule_times || []);
}

function renderChart(days) {
  var box = document.getElementById("chart");
  if (!days.length) { box.innerHTML = '<div class="hint">暂无趋势数据</div>'; return; }
  var W = 640, H = 220, padL = 38, padR = 10, padT = 10, padB = 24;
  var maxVideos = 1, maxPlay = 1;
  days.forEach(function (d) {
    maxVideos = Math.max(maxVideos, d.videos);
    maxPlay = Math.max(maxPlay, d.play);
  });
  var slot = (W - padL - padR) / days.length;
  var barW = Math.min(46, slot * 0.64);
  function y(v) { return H - padB - (v / maxVideos) * (H - padT - padB); }
  function yp(v) { return H - padB - (v / maxPlay) * (H - padT - padB); }
  var bars = days.map(function (d, i) {
    var x = padL + i * slot + (slot - barW) / 2;
    var h = H - padB - y(d.videos);
    return '<rect class="bar" data-date="' + d.date + '" x="' + x.toFixed(1) + '" y="' + y(d.videos).toFixed(1) +
      '" width="' + barW.toFixed(1) + '" height="' + Math.max(1, h).toFixed(1) +
      '" rx="3"><title>' + d.date + " 发布 " + d.videos + " 条</title></rect>";
  }).join("");
  var pts = days.map(function (d, i) {
    return (padL + i * slot + slot / 2).toFixed(1) + "," + yp(d.play).toFixed(1);
  }).join(" ");
  var dots = days.map(function (d, i) {
    return '<circle class="dot" cx="' + (padL + i * slot + slot / 2).toFixed(1) + '" cy="' +
      yp(d.play).toFixed(1) + '" r="2.6"><title>' + d.date + " 播放 " + fmt(d.play) + "</title></circle>";
  }).join("");
  var step = Math.max(1, Math.ceil(days.length / 6));
  var labels = days.map(function (d, i) {
    return i % step === 0 ? '<text class="tick" x="' + (padL + i * slot + slot / 2).toFixed(1) +
      '" y="' + (H - 6) + '" text-anchor="middle">' + d.date.slice(5) + "</text>" : "";
  }).join("");
  var grid = [0, 0.25, 0.5, 0.75, 1].map(function (p) {
    var yy = padT + p * (H - padT - padB);
    return '<line class="axis" x1="' + padL + '" x2="' + (W - padR) + '" y1="' + yy + '" y2="' + yy +
      '"/><text class="tick" x="4" y="' + (yy + 3) + '">' + fmt(maxPlay * (1 - p)) + "</text>";
  }).join("");
  box.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" preserveAspectRatio="none">' +
    grid + bars + '<polyline class="line" points="' + pts + '"/>' + dots + labels + "</svg>";
}

document.getElementById("rangeSeg").addEventListener("click", function (e) {
  var btn = e.target.closest("button");
  if (!btn) return;
  document.querySelectorAll("#rangeSeg button").forEach(function (b) { b.classList.remove("active"); });
  btn.classList.add("active");
  state.days = Number(btn.dataset.days);
  load();
});
document.getElementById("ownerFilter").addEventListener("change", function (e) {
  state.owner = e.target.value;
  if (state.data) render(state.data);
});
document.getElementById("onlyPosted").addEventListener("change", function (e) {
  state.onlyPosted = e.target.checked;
  if (state.data) render(state.data);
});
document.getElementById("dayDate").addEventListener("change", function (e) {
  if (!e.target.value) {
    document.getElementById("dayCard").classList.add("hidden");
    return;
  }
  loadDay(e.target.value);
});
document.getElementById("search").addEventListener("input", function (e) {
  state.search = e.target.value;
  if (state.data) render(state.data);
});
document.querySelector("#accountTable thead").addEventListener("click", function (e) {
  var th = e.target.closest("th[data-sort]");
  if (!th) return;
  var key = th.dataset.sort;
  if (state.accountSort.key === key) {
    state.accountSort.dir = state.accountSort.dir === "desc" ? "asc" : "desc";
  } else {
    var textColumn = key === "username" || key === "owner" || key === "status" || key === "phone_id";
    state.accountSort = { key: key, dir: textColumn ? "asc" : "desc" };
  }
  if (state.data) render(state.data);
});
document.getElementById("settingsBtn").addEventListener("click", function () {
  document.getElementById("modal").classList.remove("hidden");
});
document.getElementById("closeModal").addEventListener("click", function () {
  document.getElementById("modal").classList.add("hidden");
});
document.getElementById("scheduleCount").addEventListener("change", function (e) {
  var count = Number(e.target.value);
  var current = Array.from(document.querySelectorAll(".schedule-time"))
    .map(function (input) { return input.value; })
    .filter(Boolean);
  var times = current.slice(0, count);
  while (times.length < count) {
    var candidate = DEFAULT_SCHEDULE_TIMES.find(function (value) {
      return times.indexOf(value) < 0;
    }) || "12:00";
    times.push(candidate);
  }
  renderScheduleInputs(times);
});
document.getElementById("saveSettings").addEventListener("click", async function () {
  var times = Array.from(document.querySelectorAll(".schedule-time"))
    .map(function (input) { return input.value; })
    .filter(Boolean);
  if (!times.length) {
    alert("至少设置一个采集时间");
    return;
  }
  var body = { schedule_times: times };
  await fetch("/api/settings", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  document.getElementById("modal").classList.add("hidden");
  load();
});
document.getElementById("refresh").addEventListener("click", async function () {
  var status = document.getElementById("status");
  status.textContent = "已启动采集";
  status.className = "status";
  await fetch("/api/refresh", { method: "POST", credentials: "include" });
  setTimeout(load, 4000);
});

function kpiBlock(items) {
  return items.map(function (it) {
    return '<div class="kpi"><div class="label">' + it[0] + '</div><div class="value">' +
      (typeof it[1] === "string" ? it[1] : fmt(it[1])) +
      '</div><div class="foot">' + esc(it[2] || "") + "</div></div>";
  }).join("");
}

function spark(history) {
  if (!history || history.length < 2) return '<span class="hint">—</span>';
  var W = 92, H = 26, pad = 2;
  var values = history.map(function (point) { return Number(point[1] || 0); });
  var min = Math.min.apply(null, values);
  var max = Math.max.apply(null, values);
  if (max === min) max = min + 1;
  var points = history.map(function (point, index) {
    var x = pad + (index / (history.length - 1)) * (W - pad * 2);
    var y = H - pad - ((Number(point[1] || 0) - min) / (max - min)) * (H - pad * 2);
    return x.toFixed(1) + "," + y.toFixed(1);
  }).join(" ");
  return '<svg class="spark" viewBox="0 0 92 26" preserveAspectRatio="none"><polyline points="' +
    points + '"/></svg>';
}

function rangeButtons() {
  var options = [[1, "今日"], [-1, "昨日"], [3, "3 天"], [7, "7 天"], [15, "15 天"], [30, "30 天"], [60, "60 天"]];
  return '<div class="seg detail-seg">' + options.map(function (option) {
    return '<button type="button" data-days="' + option[0] + '"' +
      (state.days === option[0] ? ' class="active"' : "") + ">" + option[1] + "</button>";
  }).join("") + "</div>";
}

function ownerTabs() {
  return '<div class="seg owner-tabs">' +
    '<button type="button" data-owner-view="summary"' +
    (state.ownerView === "summary" ? ' class="active"' : "") + ">汇总</button>" +
    '<button type="button" data-owner-view="growth"' +
    (state.ownerView === "growth" ? ' class="active"' : "") + ">增长</button></div>";
}

var DEFAULT_SCHEDULE_TIMES = ["08:30", "13:00", "17:30", "21:00", "10:00", "15:00"];

function renderScheduleInputs(times) {
  var list = (times || []).slice();
  if (!list.length) list = ["08:30"];
  document.getElementById("scheduleCount").value = String(list.length);
  document.getElementById("scheduleInputs").innerHTML = list.map(function (value) {
    return '<input type="time" class="schedule-time" step="60" value="' + esc(value) + '">';
  }).join("");
}

async function showOwner(name, cachedData) {
  state.ownerView = "summary";
  var box = document.getElementById("detailView");
  document.getElementById("overviewView").classList.add("hidden");
  box.classList.remove("hidden");
  try {
    var data = cachedData || null;
    if (!data) {
      box.innerHTML = '<div class="card">加载中…</div>';
      var res = await fetch("/api/owner?name=" + encodeURIComponent(name) + "&days=" + state.days, { cache: "no-store", credentials: "include" });
      if (res.status === 401) { location.href = "/login"; return; }
      data = await res.json();
      if (!data.ok) {
        box.innerHTML = '<a class="back" href="#/">← 返回总览</a><div class="card">' +
          esc(data.error || "加载失败") + "</div>";
        return;
      }
      state.ownerData = data;
    }
    if (data.restricted) {
      box.innerHTML = '<a class="back" href="#/">← 返回总览</a>' +
        '<div class="detail-head"><div><h2>负责人：' + esc(data.owner) + "</h2><p>" +
        data.totals.accounts + " 个账号 · 仅可查看汇总</p></div>" +
        '<div class="detail-actions">' + rangeButtons() + ownerTabs() + "</div></div>" +
        '<div class="detail-kpis">' + kpiBlock([
          ["账号数", data.totals.accounts, ""],
          ["粉丝", data.totals.followers, ""],
          ["总获赞", data.totals.hearts, ""],
          [data.period_label + "视频", data.totals.videos, ""],
          [data.period_label + "播放", data.totals.play, ""]
        ]) + "</div>" +
        '<div class="card"><div class="card-head"><h2>权限说明</h2></div>' +
        '<p class="note">你可以查看公司总量和其他负责人的汇总数据；账号、手机编号、视频明细仅该负责人本人可见。</p></div>';
      bindOwnerControls(box, name);
      return;
    }
    var sortedAccounts = data.accounts.slice().sort(function (a, b) {
      var key = state.ownerSort.key;
      var av = a[key];
      var bv = b[key];
      if (key === "username" || key === "owner" || key === "status" || key === "phone_id") {
        av = String(av || "");
        bv = String(bv || "");
        return state.ownerSort.dir === "asc"
          ? av.localeCompare(bv, "zh-CN")
          : bv.localeCompare(av, "zh-CN");
      }
      av = Number(av || 0);
      bv = Number(bv || 0);
      return state.ownerSort.dir === "asc" ? av - bv : bv - av;
    });
    function ownerHeader(label, key) {
      var active = state.ownerSort.key === key;
      return '<th data-osort="' + key + '"' +
        (active ? ' class="sorted" data-dir="' + state.ownerSort.dir + '"' : "") + ">" + label + "</th>";
    }
    var rows = sortedAccounts.map(function (a) {
      var statusText = (a.status || "").replace("【", "").replace("】", "") || "--";
      return '<tr><td><a class="link" href="#/account/' + encodeURIComponent(a.username) +
        '">@' + esc(a.username) + "</a></td><td>" + profileLink(a.username) + "</td><td>" + esc(a.phone_id || "--") +
        '</td><td><span class="pill">' + esc(statusText) + "</span></td><td>" + fmt(a.followers) +
        "</td><td>" + fmt(a.hearts) + "</td><td>" + a.video_count + "</td><td>" + a.videos +
        "</td><td>" + fmt(a.play) + "</td><td>" + fmt(a.like) + "</td><td>" + fmt(a.comment) +
        "</td><td>" + fmt(a.save) + "</td><td>" + fmt(a.share) + "</td><td>" +
        fmtDateTime(a.last_post) + "</td></tr>";
    }).join("");
    box.innerHTML = '<a class="back" href="#/">← 返回总览</a>' +
      '<div class="detail-head"><div><h2>负责人：' + esc(data.owner) + "</h2><p>" +
      data.totals.accounts + " 个账号 · 粉丝 " + fmt(data.totals.followers) +
      " · 总获赞 " + fmt(data.totals.hearts) + "</p></div>" +
      '<div class="detail-actions">' + rangeButtons() + ownerTabs() + "</div></div>" +
      '<div class="detail-kpis">' + kpiBlock([
        ["账号数", data.totals.accounts, ""],
        ["粉丝", data.totals.followers, ""],
        ["总获赞", data.totals.hearts, ""],
        [data.period_label + "视频", data.totals.videos, ""],
        [data.period_label + "播放", data.totals.play, ""]
      ]) + "</div>" +
      '<div class="card"><div class="card-head"><h2>名下账号</h2>' +
      '<span class="hint">点击账号查看视频明细 · 点击表头排序</span></div>' +
      '<div class="table-wrap tall"><table id="ownerAccountsTable"><thead><tr>' +
      ownerHeader("账号", "username") + "<th>主页</th>" + ownerHeader("手机编号", "phone_id") +
      ownerHeader("状态", "status") + ownerHeader("粉丝", "followers") +
      ownerHeader("总获赞", "hearts") + ownerHeader("作品数", "video_count") +
      ownerHeader("视频", "videos") + ownerHeader("播放", "play") +
      ownerHeader("爱心", "like") + ownerHeader("评论", "comment") +
      ownerHeader("收藏", "save") + ownerHeader("转发", "share") +
      ownerHeader("最近发布", "last_post") + "</tr></thead><tbody>" +
      rows + "</tbody></table></div></div>";
    bindOwnerControls(box, name);
    box.querySelectorAll("#ownerAccountsTable th[data-osort]").forEach(function (th) {
      th.addEventListener("click", function () {
        var next = th.dataset.osort;
        if (state.ownerSort.key === next) {
          state.ownerSort.dir = state.ownerSort.dir === "desc" ? "asc" : "desc";
        } else {
          var textColumn = next === "username" || next === "phone_id" || next === "status";
          state.ownerSort = { key: next, dir: textColumn ? "asc" : "desc" };
        }
        showOwner(name, data);
      });
    });
  } catch (err) {
    box.innerHTML = '<a class="back" href="#/">← 返回总览</a><div class="card">加载失败：' +
      esc(String(err)) + "</div>";
  }
}

function bindOwnerControls(box, name) {
  box.querySelectorAll(".detail-seg button").forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.days = Number(btn.dataset.days);
      if (state.ownerView === "growth") showOwnerGrowth(name);
      else showOwner(name);
    });
  });
  box.querySelectorAll(".owner-tabs button").forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.ownerView = btn.dataset.ownerView;
      if (state.ownerView === "growth") showOwnerGrowth(name);
      else showOwner(name);
    });
  });
}

async function showOwnerGrowth(name, cachedData) {
  state.ownerView = "growth";
  var box = document.getElementById("detailView");
  document.getElementById("overviewView").classList.add("hidden");
  box.classList.remove("hidden");
  try {
    var data = cachedData || null;
    if (!data) {
      box.innerHTML = '<div class="card">加载中…</div>';
      var res = await fetch("/api/owner-growth?name=" + encodeURIComponent(name) + "&days=" + state.days, { cache: "no-store", credentials: "include" });
      if (res.status === 401) { location.href = "/login"; return; }
      data = await res.json();
      if (!data.ok) {
        box.innerHTML = '<a class="back" href="#/">← 返回总览</a><div class="card">' +
          esc(data.error || "加载失败") + "</div>";
        return;
      }
      state.growthData = data;
    }
    var key = state.growthSort.key;
    var rows = data.rows.slice().sort(function (a, b) {
      var av = Number(a.current[key] || 0);
      var bv = Number(b.current[key] || 0);
      return state.growthSort.dir === "asc" ? av - bv : bv - av;
    });
    function rate(value) {
      return value == null ? "—" : (value * 100).toFixed(1) + "%";
    }
    function header(label, sortKey) {
      var active = state.growthSort.key === sortKey;
      return '<th data-gsort="' + sortKey + '"' + (active ? ' class="sorted" data-dir="' + state.growthSort.dir + '"' : "") + ">" + label + "</th>";
    }
    var body = rows.map(function (row) {
      var cur = row.current;
      var prev = row.previous;
      var rt = row.rate;
      return '<tr><td><a class="link" href="#/account/' + encodeURIComponent(row.username) +
        '">@' + esc(row.username) + "</a></td><td>" + profileLink(row.username) + "</td><td>" + esc(row.phone_id || "--") +
        "</td><td>" + cur.new_videos + ' <span class="hint">上期 ' + prev.new_videos + "</span></td><td>" +
        fmt(cur.play) + "</td><td>" + rate(rt.play) + "</td><td>" + fmt(cur.like) + "</td><td>" +
        rate(rt.like) + "</td><td>" + fmt(cur.followers) + "</td><td>" + rate(rt.followers) +
        "</td><td>" + fmt(cur.hearts) + "</td><td>" + rate(rt.hearts) + "</td></tr>";
    }).join("") || '<tr><td colspan="12" class="hint">暂无增长数据</td></tr>';
    var totals = data.totals;
    var curTotal = totals.current;
    var prevTotal = totals.previous;
    var totalRate = totals.rate;
    var hint = data.previous_available
      ? "环比对比上期 " + data.previous_start + " ~ " + data.previous_end
      : "上期数据不足，环比暂不可用；数据从开始跟踪日累积";
    var tableHtml = data.restricted
      ? '<div class="card"><div class="card-head"><h2>权限说明</h2></div>' +
        '<p class="note">你可以查看该负责人的汇总增长；账号明细和逐账号增长仅该负责人本人可见。</p></div>'
      : '<div class="card"><div class="card-head"><h2>账号增长</h2>' +
        '<span class="hint">本期 ' + data.current_start + " ~ " + data.current_end +
        " · 点击表头排序</span></div>" +
        '<div class="table-wrap tall"><table id="growthTable"><thead><tr>' +
        '<th>账号</th><th>主页</th><th>手机编号</th>' + header("新视频", "new_videos") +
        header("播放增长", "play") + "<th>播放环比</th>" +
        header("爱心增长", "like") + "<th>爱心环比</th>" +
        header("粉丝增长", "followers") + "<th>粉丝环比</th>" +
        header("总获赞增长", "hearts") + "<th>总获赞环比</th>" +
        "</tr></thead><tbody>" + body + "</tbody></table></div></div>";
    box.innerHTML = '<a class="back" href="#/">← 返回总览</a>' +
      '<div class="detail-head"><div><h2>负责人：' + esc(data.owner) + "</h2><p>" +
      (data.restricted ? "仅汇总" : data.rows.length + " 个账号") + " · " + hint + "</p></div>" +
      '<div class="detail-actions">' + rangeButtons() + ownerTabs() + "</div></div>" +
      '<div class="detail-kpis">' + kpiBlock([
        ["新视频", curTotal.new_videos, "上期 " + prevTotal.new_videos],
        ["播放增长", curTotal.play, "环比 " + rate(totalRate.play)],
        ["爱心增长", curTotal.like, "环比 " + rate(totalRate.like)],
        ["粉丝增长", curTotal.followers, "环比 " + rate(totalRate.followers)],
        ["总获赞增长", curTotal.hearts, "环比 " + rate(totalRate.hearts)]
      ]) + "</div>" + tableHtml;
    bindOwnerControls(box, name);
    box.querySelectorAll("#growthTable th[data-gsort]").forEach(function (th) {
      th.addEventListener("click", function () {
        var next = th.dataset.gsort;
        if (state.growthSort.key === next) {
          state.growthSort.dir = state.growthSort.dir === "desc" ? "asc" : "desc";
        } else {
          state.growthSort = { key: next, dir: "desc" };
        }
        showOwnerGrowth(name, data);
      });
    });
  } catch (err) {
    box.innerHTML = '<a class="back" href="#/">← 返回总览</a><div class="card">加载失败：' +
      esc(String(err)) + "</div>";
  }
}

async function showAccount(username, cachedData) {
  var box = document.getElementById("detailView");
  document.getElementById("overviewView").classList.add("hidden");
  box.classList.remove("hidden");
  try {
    var data = cachedData || null;
    if (!data) {
      box.innerHTML = '<div class="card">加载中…</div>';
      var res = await fetch("/api/account?username=" + encodeURIComponent(username) + "&days=" + state.days, { cache: "no-store", credentials: "include" });
      if (res.status === 401) { location.href = "/login"; return; }
      data = await res.json();
      if (!data.ok) {
        box.innerHTML = '<a class="back" href="#/">← 返回总览</a><div class="card">' +
          esc(data.error || "加载失败") + "</div>";
        return;
      }
      state.accountData = data;
    }
    var account = data.account;
    var sortedVideos = sortRows(data.videos, state.videoSort, function (v, key) {
      if (key === "title") return v.title || v.video_id || "";
      return v[key];
    }, ["title"]);
    function videoHeader(label, key) {
      var active = state.videoSort.key === key;
      return '<th data-vsort="' + key + '"' +
        (active ? ' class="sorted" data-dir="' + state.videoSort.dir + '"' : "") + ">" + label + "</th>";
    }
    var videos = sortedVideos.map(function (v) {
      var delta = v.delta_play == null ? "—" : "+" + fmt(v.delta_play);
      return "<tr><td>" + fmtDateTime(v.create_time) +
        '</td><td class="video-title"><a target="_blank" rel="noopener" href="' + esc(v.url) +
        '">' + esc(v.title || v.video_id) + "</a></td><td>" + fmtDuration(v.duration) +
        "</td><td>" + fmt(v.play) + "</td><td>" + delta +
        "</td><td>" + fmt(v.like_count) + "</td><td>" + fmt(v.comment_count) + "</td><td>" +
        fmt(v.save_count) + "</td><td>" + fmt(v.share_count) + "</td><td>" +
        fmtDateTime(v.captured_at) + "</td><td>" + spark(v.history) + "</td></tr>";
    }).join("");
    box.innerHTML = '<a class="back" href="#/">← 返回总览</a>' +
      '<div class="detail-head"><div><h2>@' + esc(account.username) + " " + profileLink(account.username) + "</h2><p>负责人 " +
      '<a class="link" href="#/owner/' + encodeURIComponent(account.owner) + '">' + esc(account.owner) +
      "</a> · 手机编号 " + esc(account.phone_id || "--") + " · 状态 " +
      esc((account.status || "").replace("【", "").replace("】", "") || "--") +
      " · 粉丝 " + fmt(account.followers) + " · 总获赞 " + fmt(account.hearts) +
      "</p></div>" + rangeButtons() + "</div>" +
      '<div class="detail-kpis">' + kpiBlock([
        [data.period_label + "视频", data.totals.videos, ""],
        ["播放", data.totals.play, ""],
        ["爱心", data.totals.like, "点赞"],
        ["评论", data.totals.comment, ""],
        ["收藏", data.totals.save, ""],
        ["转发", data.totals.share, ""]
      ]) + "</div>" +
      '<div class="card"><div class="card-head"><h2>视频数据</h2>' +
      '<span class="hint">点击表头排序 · ' + data.period_label + ' · 播放为累计值，24h 增长为与前一次快照的增量</span></div>' +
      '<div class="table-wrap tall"><table id="videoTable"><thead><tr>' +
      videoHeader("发布时间", "create_time") + videoHeader("标题", "title") +
      videoHeader("时长", "duration") + videoHeader("播放", "play") +
      videoHeader("24h 增长", "delta_play") +
      videoHeader("爱心", "like_count") + videoHeader("评论", "comment_count") +
      videoHeader("收藏", "save_count") + videoHeader("转发", "share_count") +
      videoHeader("数据时间", "captured_at") + "<th>趋势</th>" +
      "</tr></thead><tbody>" + videos + "</tbody></table></div></div>";
    box.querySelectorAll(".detail-seg button").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.days = Number(btn.dataset.days);
        showAccount(username);
      });
    });
    box.querySelectorAll("#videoTable th[data-vsort]").forEach(function (th) {
      th.addEventListener("click", function () {
        var next = th.dataset.vsort;
        if (state.videoSort.key === next) {
          state.videoSort.dir = state.videoSort.dir === "desc" ? "asc" : "desc";
        } else {
          var textColumn = next === "title";
          state.videoSort = { key: next, dir: textColumn ? "asc" : "desc" };
        }
        showAccount(username, data);
      });
    });
  } catch (err) {
    box.innerHTML = '<a class="back" href="#/">← 返回总览</a><div class="card">加载失败：' +
      esc(String(err)) + "</div>";
  }
}

var LOG_EVENT_LABELS = {
  added: "新增账号",
  removed: "移出名单",
  owner_changed: "负责人变更",
  phone_changed: "手机编号变更",
  status_changed: "状态变更"
};

function logEventLabel(event) {
  return LOG_EVENT_LABELS[event] || event || "--";
}

function logChangeText(oldValue, newValue) {
  oldValue = oldValue || "";
  newValue = newValue || "";
  if (oldValue && newValue && oldValue !== newValue) {
    return esc(oldValue) + " → " + esc(newValue);
  }
  return esc(newValue || oldValue || "--");
}

function renderLogs(logs) {
  var body = document.getElementById("logsBody");
  if (!body) return;
  body.innerHTML = logs.map(function (log) {
    var pillClass = log.event === "removed"
      ? "pill danger"
      : log.event === "owner_changed"
        ? "pill info"
        : "pill";
    return "<tr><td>" + fmtDateTime(log.changed_at) + "</td><td><span class=\"" + pillClass + "\">" +
      esc(logEventLabel(log.event)) + "</span></td><td>" + esc(log.phone_id || "--") +
      '</td><td class="acct">@' + esc(log.username) + "</td><td>" +
      logChangeText(log.owner_old, log.owner_new) + "</td><td>" +
      logChangeText(log.status_old, log.status_new) + '</td><td class="log-detail">' +
      esc(log.detail || "--") + "</td></tr>";
  }).join("") || '<tr><td colspan="7" class="hint">暂无变更记录</td></tr>';
  var hint = document.getElementById("logHint");
  if (hint) hint.textContent = logs.length + " 条记录";
}

async function fetchLogs() {
  var params = new URLSearchParams();
  params.set("limit", "500");
  if (state.logFilter.event) params.set("event", state.logFilter.event);
  if (state.logFilter.q) params.set("q", state.logFilter.q);
  var res = await fetch("/api/logs?" + params.toString(), { cache: "no-store", credentials: "include" });
  if (res.status === 401) { location.href = "/login"; return null; }
  var data = await res.json();
  if (!data.ok) {
    alert(data.error || "加载日志失败");
    return null;
  }
  return data.logs || [];
}

async function showLogs() {
  var box = document.getElementById("detailView");
  document.getElementById("overviewView").classList.add("hidden");
  box.classList.remove("hidden");
  var options = ['<option value="">全部事件</option>'].concat(
    Object.keys(LOG_EVENT_LABELS).map(function (key) {
      return '<option value="' + key + '">' + LOG_EVENT_LABELS[key] + "</option>";
    })
  ).join("");
  box.innerHTML = '<a class="back" href="#/">← 返回总览</a>' +
    '<div class="detail-head"><div><h2>变更日志</h2><p>WPS 名单同步记录：负责人调动、移出名单和状态变化</p></div>' +
    '<div class="detail-actions"><button id="reloadLogs" class="btn ghost small">刷新</button></div></div>' +
    '<div class="card"><div class="log-toolbar">' +
    '<select id="logEvent" class="select">' + options + "</select>" +
    '<input id="logSearch" class="search" placeholder="搜索账号 / 手机编号 / 负责人 / 状态">' +
    '<span id="logHint" class="hint"></span></div>' +
    '<div class="table-wrap tall"><table id="logsTable"><thead><tr>' +
    "<th>时间</th><th>事件</th><th>手机编号</th><th>账号</th><th>负责人</th><th>状态</th><th>说明</th>" +
    '</tr></thead><tbody id="logsBody"><tr><td colspan="7" class="hint">加载中…</td></tr></tbody></table></div></div>';
  document.getElementById("logEvent").value = state.logFilter.event;
  document.getElementById("logSearch").value = state.logFilter.q;
  async function refresh() {
    var logs = await fetchLogs();
    if (logs) renderLogs(logs);
  }
  document.getElementById("logEvent").addEventListener("change", function (e) {
    state.logFilter.event = e.target.value;
    refresh();
  });
  var searchTimer = null;
  document.getElementById("logSearch").addEventListener("input", function (e) {
    state.logFilter.q = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(refresh, 250);
  });
  document.getElementById("reloadLogs").addEventListener("click", refresh);
  await refresh();
}

async function fetchFunnel() {
  var res = await fetch("/api/funnel", { cache: "no-store", credentials: "include" });
  if (res.status === 401) { location.href = "/login"; return null; }
  var data = await res.json();
  if (!data.ok) {
    alert(data.error || "加载漏斗报告失败");
    if (res.status === 403) location.hash = "#/";
    return null;
  }
  return data;
}

function funnelSlice(data, month) {
  var totals = data.totals || {};
  if (!month) {
    return {
      label: "全部月份",
      google: Number(totals.google || 0),
      entered: Number(totals.entered || 0),
      new_pass: Number(totals.new_pass || 0),
      other: Number(totals.other || 0),
      statuses: totals.statuses || {}
    };
  }
  var row = (data.months || []).filter(function (item) { return item.month === month; })[0];
  if (!row) return funnelSlice(data, "");
  return {
    label: row.month,
    google: Number(row.google || 0),
    entered: Number(row.entered || 0),
    new_pass: Number(row.new_pass || 0),
    other: Number(row.other || 0),
    statuses: row.statuses || {}
  };
}

function funnelGroups(slice) {
  var statuses = slice.statuses || {};
  var chance = Number(statuses["正在投流"] || 0) + Number(statuses["复开中"] || 0);
  var dead = Number(statuses["掉中-永封"] || 0) + Number(statuses["封禁无法登录"] || 0);
  var paused = Number(statuses["投流暂停"] || 0);
  var unclassified = Math.max(0, Number(slice.other || 0) - chance - dead - paused);
  return {
    new_pass: Number(slice.new_pass || 0),
    chance: chance,
    dead: dead,
    paused: paused,
    unclassified: unclassified
  };
}

function funnelVisualHtml(slice) {
  var google = Number(slice.google || 0);
  var entered = Number(slice.entered || 0);
  var newPass = Number(slice.new_pass || 0);
  var groups = funnelGroups(slice);
  var segments = [
    { key: "pass", count: newPass },
    { key: "chance", count: groups.chance },
    { key: "dead", count: groups.dead },
    { key: "paused", count: groups.paused + groups.unclassified }
  ];
  var total = Math.max(entered, 1);
  var cursor = 0;
  var bottomShapes = segments.filter(function (item) { return item.count > 0; }).map(function (item) {
    var start = cursor / total;
    cursor += item.count;
    var end = cursor / total;
    var points = (220 + 320 * start).toFixed(1) + ",158 " +
      (220 + 320 * end).toFixed(1) + ",158 " +
      (300 + 160 * end).toFixed(1) + ",218 " +
      (300 + 160 * start).toFixed(1) + ",218";
    return '<polygon class="funnel-shape funnel-shape-' + item.key + '" points="' + points + '"/>';
  }).join("");
  if (!bottomShapes) {
    bottomShapes = '<polygon class="funnel-shape funnel-shape-paused" points="220,158 540,158 460,218 300,218"/>';
  }
  var legend = '<span class="legend-item"><i class="legend-dot pass"></i>【新】过中号 <b>' +
    fmt(newPass) + '</b> · 占已投流 ' + pctText(newPass, entered) + '</span>' +
    '<span class="legend-item"><i class="legend-dot chance"></i>仍可能成功（投流+复开）<b>' +
    fmt(groups.chance) + '</b> · ' + pctText(groups.chance, entered) + '</span>' +
    '<span class="legend-item"><i class="legend-dot dead"></i>已死（掉中+封禁）<b>' +
    fmt(groups.dead) + '</b> · ' + pctText(groups.dead, entered) + '</span>';
  if (groups.paused + groups.unclassified > 0) {
    legend += '<span class="legend-item"><i class="legend-dot paused"></i>投流暂停/待定 <b>' +
      fmt(groups.paused + groups.unclassified) + '</b> · ' + pctText(groups.paused + groups.unclassified, entered) + '</span>';
  }
  legend += '<span class="legend-item"><i class="legend-dot google"></i>谷歌→投流 <b>' +
    pctText(entered, google) + '</b></span>';
  return '<div class="funnel-visual">' +
    '<svg class="funnel-svg" viewBox="0 0 760 236" role="img" aria-label="账号漏斗示意图">' +
    '<polygon class="funnel-shape funnel-shape-google" points="30,18 730,18 660,78 100,78"/>' +
    '<polygon class="funnel-shape funnel-shape-traffic" points="100,88 660,88 540,148 220,148"/>' +
    bottomShapes +
    '<text class="funnel-label" x="380" y="54">谷歌自注册 ' + fmt(google) + '</text>' +
    '<text class="funnel-label" x="380" y="124">进入杭州tk（已投流） ' + fmt(entered) + '</text>' +
    '</svg>' +
    '<div class="funnel-legend">' + legend + '</div></div>';
}

function fillFunnelMonthSelect(data) {
  var select = document.getElementById("funnelMonth");
  if (!select) return;
  var months = (data.months || []).map(function (row) { return row.month; });
  if (state.funnelMonth && months.indexOf(state.funnelMonth) < 0) state.funnelMonth = "";
  select.innerHTML = '<option value="">全部月份</option>' + months.map(function (month) {
    return '<option value="' + esc(month) + '"' + (month === state.funnelMonth ? " selected" : "") +
      ">" + esc(month) + "</option>";
  }).join("");
}

function renderFunnel(data) {
  var box = document.getElementById("funnelContent");
  if (!box) return;
  var totals = data.totals || {};
  totals.statuses = totals.statuses || {};
  var months = (data.months || []).slice();
  var statusOrder = data.status_order || [];
  var slice = funnelSlice(data, state.funnelMonth || "");
  var googleTotal = Number(slice.google || 0);
  var enteredTotal = Number(slice.entered || 0);
  var newPassTotal = Number(slice.new_pass || 0);
  var otherTotal = Number(slice.other || 0);
  var groupsTotal = funnelGroups(slice);
  var kpis = [
    ["谷歌自注册", fmt(googleTotal), slice.label],
    ["进入杭州tk（已投流）", fmt(enteredTotal), "谷歌→投流 " + pctText(enteredTotal, googleTotal)],
    ["【新】过中号", fmt(newPassTotal), "占已投流 " + pctText(newPassTotal, enteredTotal)],
    ["仍可能成功", fmt(groupsTotal.chance), "正在投流+复开中 · " + pctText(groupsTotal.chance, enteredTotal)],
    ["已死", fmt(groupsTotal.dead), "掉中-永封+封禁 · " + pctText(groupsTotal.dead, enteredTotal)],
    ["新过中号占谷歌", pctText(newPassTotal, googleTotal), "当前快照"]
  ];
  var kpiHtml = '<section class="funnel-kpis">' + kpis.map(function (item) {
    return '<div class="kpi"><div class="label">' + item[0] + '</div><div class="value">' +
      item[1] + '</div><div class="foot">' + esc(item[2]) + "</div></div>";
  }).join("") + "</section>";

  var monthRows = months.map(function (row) {
    var selected = state.funnelMonth && row.month === state.funnelMonth;
    var rowGroups = funnelGroups({
      new_pass: row.new_pass,
      other: row.other,
      statuses: row.statuses || {}
    });
    return '<tr data-month="' + esc(row.month) + '"' + (selected ? ' class="selected-row"' : "") +
      "><td>" + esc(row.month) + "</td><td>" + fmt(row.google) +
      "</td><td>" + fmt(row.entered) + "</td><td>" + pctText(row.entered, row.google) +
      "</td><td>" + fmt(row.new_pass) + "</td><td>" + pctText(row.new_pass, row.entered) +
      "</td><td>" + fmt(row.other) + "</td><td>" + fmt(rowGroups.chance) +
      "</td><td>" + fmt(rowGroups.dead) + "</td></tr>";
  }).join("");
  var grandGoogle = Number(totals.google || 0);
  var grandEntered = Number(totals.entered || 0);
  var grandNewPass = Number(totals.new_pass || 0);
  var grandOther = Number(totals.other || 0);
  var grandGroups = funnelGroups({
    new_pass: grandNewPass,
    other: grandOther,
    statuses: totals.statuses || {}
  });
  monthRows += '<tr class="total-row"><td>合计</td><td>' + fmt(grandGoogle) + "</td><td>" +
    fmt(grandEntered) + "</td><td>" + pctText(grandEntered, grandGoogle) + "</td><td>" +
    fmt(grandNewPass) + "</td><td>" + pctText(grandNewPass, grandEntered) + "</td><td>" +
    fmt(grandOther) + "</td><td>" + fmt(grandGroups.chance) + "</td><td>" + fmt(grandGroups.dead) + "</td></tr>";

  var statusHead = statusOrder.map(function (status) {
    return "<th>" + esc(status) + "</th>";
  }).join("");
  var statusRows = months.map(function (row) {
    var statuses = row.statuses || {};
    var selected = state.funnelMonth && row.month === state.funnelMonth;
    var rowGroups = funnelGroups({ new_pass: row.new_pass, other: row.other, statuses: statuses });
    return '<tr data-month="' + esc(row.month) + '"' + (selected ? ' class="selected-row"' : "") +
      "><td>" + esc(row.month) + "</td><td>" + fmt(row.other) + "</td><td>" +
      fmt(rowGroups.chance) + "</td><td>" + fmt(rowGroups.dead) + "</td>" +
      statusOrder.map(function (status) {
        return "<td>" + fmt(statuses[status] || 0) + "</td>";
      }).join("") + "</tr>";
  }).join("");
  statusRows += '<tr class="total-row"><td>合计</td><td>' + fmt(grandOther) + "</td><td>" +
    fmt(grandGroups.chance) + "</td><td>" + fmt(grandGroups.dead) + "</td>" +
    statusOrder.map(function (status) {
      return "<td>" + fmt((totals.statuses || {})[status] || 0) + "</td>";
    }).join("") + "</tr>";

  box.innerHTML = kpiHtml +
    '<div class="card funnel-card"><div class="card-head"><h2>漏斗总览 <span class="hint">' +
    esc(slice.label) + '</span></h2><span class="hint">漏斗形状为示意，数字和比例为实际统计</span></div>' +
    funnelVisualHtml(slice) + '</div>' +
    '<div class="card"><div class="card-head"><h2>月度漏斗报告</h2>' +
    '<span class="hint">点击某一行可切换月份 · 只要进入杭州tk，无论万粉状态均计为已投流</span></div>' +
    '<div class="table-wrap"><table id="funnelMonthlyTable"><thead><tr>' +
    "<th>月份</th><th>谷歌自注册</th><th>进入杭州tk</th><th>谷歌→投流</th>" +
    "<th>【新】过中号</th><th>新过率</th><th>其他</th><th>仍可能成功</th><th>已死</th></tr></thead><tbody>" +
    (monthRows || '<tr><td colspan="9" class="hint">暂无月度数据</td></tr>') + "</tbody></table></div></div>" +
    '<div class="card"><div class="card-head"><h2>其他状态细分</h2>' +
    '<span class="hint">仍可能成功 = 正在投流 + 复开中；已死 = 掉中-永封 + 封禁无法登录</span></div>' +
    '<div class="table-wrap"><table id="funnelStatusTable"><thead><tr>' +
    "<th>月份</th><th>其他合计</th><th>仍可能成功</th><th>已死</th>" + statusHead + "</tr></thead><tbody>" +
    (statusRows || '<tr><td colspan="' + (statusOrder.length + 4) + '" class="hint">暂无数据</td></tr>') +
    "</tbody></table></div></div>" +
    '<p class="funnel-note">口径：谷歌自注册按“注册时间”月份统计；进入杭州tk按记录录入时间月份统计，' +
    '只统计已填写使用人或主页/TikTok ID 的账号，并剔除能匹配“满月白原始账号”的老号。' +
    '“仍可能成功”=正在投流+复开中，“已死”=掉中-永封+封禁无法登录；已经过中（小火箭号）不纳入漏斗。' +
    ' WPS 当前正常投流总数（未区分来源/月份）：' + fmt(data.normal_traffic_total || 0) + ' 个。' +
    '最后同步：' + esc(fmtDateTime(data.generated_at)) + "。</p>";
  box.querySelectorAll("tr[data-month]").forEach(function (row) {
    row.style.cursor = "pointer";
    row.addEventListener("click", function () {
      state.funnelMonth = state.funnelMonth === row.dataset.month ? "" : row.dataset.month;
      fillFunnelMonthSelect(data);
      renderFunnel(data);
    });
  });
}

async function loadFunnelView() {
  var box = document.getElementById("funnelContent");
  if (box) box.innerHTML = '<div class="card hint">加载中…</div>';
  var data = await fetchFunnel();
  if (data) {
    state.funnelData = data;
    fillFunnelMonthSelect(data);
    renderFunnel(data);
  }
}

async function showFunnel() {
  var box = document.getElementById("detailView");
  document.getElementById("overviewView").classList.add("hidden");
  box.classList.remove("hidden");
  box.innerHTML = '<a class="back" href="#/">← 返回总览</a>' +
    '<div class="detail-head"><div><h2>账号漏斗报告</h2>' +
    '<p>谷歌自注册 → 进入杭州tk（投过流）→【新】过中号 / 其他状态</p></div>' +
    '<div class="detail-actions"><label class="funnel-month-picker">按月查看 ' +
    '<select id="funnelMonth" class="select"><option value="">全部月份</option></select></label>' +
    '<button id="reloadFunnel" class="btn ghost small">刷新</button></div></div>' +
    '<div id="funnelContent"><div class="card hint">加载中…</div></div>';
  document.getElementById("funnelMonth").addEventListener("change", function (e) {
    state.funnelMonth = e.target.value;
    if (state.funnelData) renderFunnel(state.funnelData);
  });
  document.getElementById("reloadFunnel").addEventListener("click", loadFunnelView);
  await loadFunnelView();
}

async function showLowFollowers() {
  var box = document.getElementById("detailView");
  document.getElementById("overviewView").classList.add("hidden");
  box.classList.remove("hidden");
  box.innerHTML = '<div class="card">加载中…</div>';
  try {
    var res = await fetch("/api/low-followers", { cache: "no-store", credentials: "include" });
    if (res.status === 401) { location.href = "/login"; return; }
    var data = await res.json();
    if (!data.ok) {
      box.innerHTML = '<a class="back" href="#/">← 返回总览</a><div class="card">' +
        esc(data.error || "加载失败") + "</div>";
      return;
    }
    var threshold = Number(data.threshold || 10000);
    var label = threshold.toLocaleString("zh-CN");
    var items = data.items || [];
    var rows = items.map(function (item) {
      var username = item.username || "";
      var idHtml = username
        ? '<a class="link" target="_blank" rel="noopener noreferrer" href="https://www.tiktok.com/@' +
          encodeURIComponent(username) + '">' + esc(username) + '</a>'
        : "--";
      return '<tr><td>' + esc(item.phone_id || "--") + '</td><td class="acct">' + idHtml +
        '</td><td class="low-follower-count">' +
        Number(item.followers || 0).toLocaleString("zh-CN") + "</td><td>" +
        esc(item.owner || "--") + "</td></tr>";
    }).join("") || '<tr><td colspan="4" class="hint">暂无低于 ' + label + ' 粉的新过中号</td></tr>';
    box.innerHTML = '<a class="back" href="#/">← 返回总览</a>' +
      '<div class="detail-head"><div><h2>补粉提醒</h2><p>【新】过中号里粉丝量低于 ' + label + ' 的账号</p></div>' +
      '<div class="detail-actions"><button id="reloadLowFollowers" class="btn ghost small">刷新</button></div></div>' +
      '<div class="low-alert' + (items.length ? "" : " ok") + '">' +
      (items.length
        ? "共有 " + items.length + " 个【新】过中号粉丝量低于 " + label + "，请及时补粉。"
        : "当前没有粉丝量低于 " + label + " 的【新】过中号。") + "</div>" +
      '<div class="card"><div class="card-head"><h2>低粉账号</h2><span class="hint">共 ' + items.length + ' 个</span></div>' +
      '<div class="table-wrap tall"><table id="lowFollowersTable"><thead><tr>' +
      "<th>编号</th><th>id</th><th>粉丝量</th><th>负责人</th>" +
      "</tr></thead><tbody>" + rows + "</tbody></table></div></div>";
    document.getElementById("reloadLowFollowers").addEventListener("click", showLowFollowers);
  } catch (err) {
    box.innerHTML = '<a class="back" href="#/">← 返回总览</a><div class="card">加载失败：' +
      esc(String(err)) + "</div>";
  }
}

function moneyText(value) {
  return "$" + Number(value || 0).toFixed(2);
}

async function loadRevenueView() {
  var box = document.getElementById("revenueContent");
  if (!box) return;
  box.innerHTML = '<div class="card hint">加载收益数据中…</div>';
  try {
    var params = new URLSearchParams();
    params.set("range", "all");
    if (state.revenueOwner) params.set("owner", state.revenueOwner);
    if (state.revenueAccount) params.set("account", state.revenueAccount);
    var res = await fetch("/api/revenue?" + params.toString(), {
      cache: "no-store", credentials: "include"
    });
    if (res.status === 401) { location.href = "/login"; return; }
    var data = await res.json();
    if (!data.ok) { box.innerHTML = '<div class="card hint">' + esc(data.error || "加载失败") + '</div>'; return; }
    state.revenueData = data;
    renderRevenue(data);
  } catch (err) {
    box.innerHTML = '<div class="card hint">加载失败：' + esc(String(err)) + '</div>';
  }
}

function renderRevenue(data) {
  var box = document.getElementById("revenueContent");
  if (!box) return;
  var t = data.total || {};
  var cards = [
    ["今日收益", moneyText(t.today), "按账号时区"],
    ["昨日收益", moneyText(t.yesterday), "按账号时区"],
    ["本周收益", moneyText(t.this_week), "本周自然周"],
    ["上周收益", moneyText(t.last_week), "上一自然周"],
    ["本月收益", moneyText(t.month), "当前自然月"],
    ["上月收益", moneyText(t.last_month), "上一自然月"],
    ["已采集账号", fmt(t.accounts), "有收益快照的账号"]
  ];
  var html = '<section class="kpis">' + cards.map(function (c) {
    return '<div class="kpi"><div class="label">' + c[0] + '</div><div class="value">' + c[1] +
      '</div><div class="foot">' + c[2] + '</div></div>';
  }).join("") + '</section>';
  var ownerFilterHint = state.revenueOwner
    ? '当前查看：' + esc(state.revenueOwner) + ' <a class="link-btn revenue-clear-btn" href="#/revenue" id="revenueClearOwner">查看全部</a>'
    : '最新快照 · 点击负责人查看名下账号';
  function revenueOwnerLink(owner) {
    return '<a class="link revenue-owner-link" href="#/revenue" data-owner="' + esc(owner || '') + '">' +
      esc(owner || '--') + '</a>';
  }
  function revenueStatusPill(status) {
    var text = (status || '').replace('【', '').replace('】', '') || '--';
    return '<span class="pill">' + esc(text) + '</span>';
  }
  html += '<section class="card"><div class="card-head"><h2>负责人收益</h2><span class="hint">' + ownerFilterHint + '</span></div>' +
    '<div class="table-wrap"><table><thead><tr><th>负责人</th><th>账号数</th><th>今日</th><th>昨日</th><th>本周</th><th>上周</th><th>本月</th><th>上月</th></tr></thead><tbody>' +
    ((data.owners || []).map(function (o) {
      return '<tr><td>' + revenueOwnerLink(o.owner) + '</td><td>' + o.accounts +
        '</td><td>' + moneyText(o.today) + '</td><td>' + moneyText(o.yesterday) +
        '</td><td>' + moneyText(o.this_week) + '</td><td>' + moneyText(o.last_week) +
        '</td><td>' + moneyText(o.month) + '</td><td>' + moneyText(o.last_month) + '</td></tr>';
    }).join("") || '<tr><td colspan="8" class="hint">暂无收益快照</td></tr>') + '</tbody></table></div></section>';
  var accountHint = state.revenueAccount
    ? '当前账号：' + esc(state.revenueAccount) + ' <a class="link-btn revenue-clear-btn" href="#/revenue" id="revenueClearAccount">返回' +
      (state.revenueOwner ? '负责人账号' : '全部账号') + '</a>'
    : (state.revenueOwner
      ? '负责人：' + esc(state.revenueOwner) + ' · ' + (data.accounts || []).length + ' 个账号'
      : (data.accounts || []).length + ' 个账号 · 点击账号查看单条视频');
  html += '<section id="revenueAccountsCard" class="card" style="margin-top:14px"><div class="card-head"><h2>账号收益</h2><span class="hint">' +
    accountHint + '</span></div>' +
    '<div class="table-wrap tall"><table><thead><tr><th>手机编号</th><th>万粉状态</th><th>负责人</th><th>TikTok 用户名</th><th>今日</th><th>昨日</th><th>本周</th><th>上周</th><th>本月</th><th>上月</th><th>更新时间</th></tr></thead><tbody>' +
    ((data.accounts || []).map(function (a) {
      var accountLink = '<a class="link revenue-account-link" href="#/revenue" data-username="' + esc(a.username) + '">';
      return '<tr><td>' + accountLink + esc(a.phone_id || "--") + '</a></td><td>' + revenueStatusPill(a.status) + '</td><td>' + revenueOwnerLink(a.owner) + '</td><td>' +
        accountLink + esc(a.username) + '</a></td><td>' + moneyText(a.today) + '</td><td>' + moneyText(a.yesterday) +
        '</td><td>' + moneyText(a.this_week) + '</td><td>' + moneyText(a.last_week) +
        '</td><td>' + moneyText(a.month) + '</td><td>' + moneyText(a.last_month) +
        '</td><td>' + fmtTime(a.captured_at) + '</td></tr>';
    }).join("") || '<tr><td colspan="11" class="hint">暂无账号收益数据</td></tr>') + '</tbody></table></div></section>';
  var videoHint = state.revenueAccount
    ? '账号：' + esc(state.revenueAccount) + ' · RPM / Qualified views 来自 TikTok 单视频详情'
    : (state.revenueOwner ? '负责人：' + esc(state.revenueOwner) + ' · ' : '') + '按预估收益排序 · RPM / Qualified views 来自 TikTok 单视频详情（旧数据 RPM 为估算）';
  html += '<section id="revenueVideosCard" class="card" style="margin-top:14px"><div class="card-head"><h2>单条视频收益</h2><span class="hint">' +
    videoHint + '</span></div>' +
    '<div class="table-wrap tall"><table><thead><tr><th>手机编号</th><th>万粉状态</th><th>负责人</th><th>视频标题</th><th>视频链接</th><th>发布时间</th><th>播放</th><th>RPM</th><th>Qualified views</th><th>预估奖励</th><th>点赞</th><th>评论</th><th>分享</th><th>收藏</th></tr></thead><tbody>' +
    ((data.videos || []).map(function (v) {
      var videoUrl = v.video_id && v.username ? 'https://www.tiktok.com/@' + encodeURIComponent(v.username) + '/video/' + encodeURIComponent(v.video_id) : '';
      var titleHtml = videoUrl ? '<a href="' + esc(videoUrl) + '" target="_blank" rel="noopener noreferrer">' + esc(v.title) + '</a>' : esc(v.title);
      var linkHtml = videoUrl ? '<a class="link" href="' + esc(videoUrl) + '" target="_blank" rel="noopener noreferrer">打开视频</a>' : '--';
      var rpmText = v.rpm == null ? '--' : '$' + Number(v.rpm).toFixed(2);
      var qualifiedText = v.qualified_views == null ? '--' : fmt(v.qualified_views);
      return '<tr><td>' + esc(v.phone_id || "--") + '</td><td>' + revenueStatusPill(v.status) + '</td><td>' + revenueOwnerLink(v.owner) + '</td><td class="video-title" title="' + esc(v.title) + '">' + titleHtml +
        '</td><td>' + linkHtml + '</td><td>' + esc(v.publish_date || "--") + '</td><td>' + fmt(v.views) + '</td><td>' + rpmText +
        '</td><td>' + qualifiedText +
        '</td><td>' + moneyText(v.estimated_rewards) + '</td><td>' + fmt(v.likes) + '</td><td>' + fmt(v.comments) +
        '</td><td>' + fmt(v.shares) + '</td><td>' + fmt(v.saves) + '</td></tr>';
    }).join("") || '<tr><td colspan="14" class="hint">暂无单条视频收益数据</td></tr>') + '</tbody></table></div></section>';
  box.innerHTML = html;
  box.querySelectorAll('.revenue-owner-link').forEach(function (link) {
    link.addEventListener('click', function (event) {
      event.preventDefault();
      state.revenueOwner = link.getAttribute('data-owner') || '';
      state.revenueAccount = '';
      state.revenueScrollToAccounts = true;
      void loadRevenueView();
    });
  });
  box.querySelectorAll('.revenue-account-link').forEach(function (link) {
    link.addEventListener('click', function (event) {
      event.preventDefault();
      state.revenueAccount = link.getAttribute('data-username') || '';
      state.revenueScrollToVideos = true;
      void loadRevenueView();
    });
  });
  var clearOwner = document.getElementById('revenueClearOwner');
  if (clearOwner) {
    clearOwner.addEventListener('click', function (event) {
      event.preventDefault();
      state.revenueOwner = '';
      state.revenueAccount = '';
      state.revenueScrollToAccounts = true;
      void loadRevenueView();
    });
  }
  var clearAccount = document.getElementById('revenueClearAccount');
  if (clearAccount) {
    clearAccount.addEventListener('click', function (event) {
      event.preventDefault();
      state.revenueAccount = '';
      state.revenueScrollToAccounts = true;
      void loadRevenueView();
    });
  }
  if (state.revenueScrollToVideos) {
    state.revenueScrollToVideos = false;
    var videosCard = document.getElementById('revenueVideosCard');
    if (videosCard) videosCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } else if (state.revenueScrollToAccounts) {
    state.revenueScrollToAccounts = false;
    var accountsCard = document.getElementById('revenueAccountsCard');
    if (accountsCard) accountsCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
}

async function showRevenue() {
  var box = document.getElementById("detailView");
  document.getElementById("overviewView").classList.add("hidden");
  box.classList.remove("hidden");
  state.revenueOwner = state.revenueOwner || "";
  state.revenueAccount = state.revenueAccount || "";
  box.innerHTML = '<a class="back link-btn" href="#/">← 返回总览</a>' +
    '<div class="detail-head"><div><h2>收益</h2><p>来自 TikTok Studio Creator Rewards 只读快照</p></div>' +
    '<div class="detail-actions"><button id="reloadRevenue" class="btn ghost small">刷新</button></div></div>' +
    '<div id="revenueContent" class="hint">加载中…</div>';
  document.getElementById("reloadRevenue").addEventListener("click", function () { void loadRevenueView(); });
  await loadRevenueView();
}

function showOverview() {
  document.getElementById("detailView").classList.add("hidden");
  document.getElementById("overviewView").classList.remove("hidden");
  load();
}

function route() {
  var hash = location.hash || "#/";
  if (!state.data) load();
  if (hash.indexOf("#/owner/") === 0) {
    showOwner(decodeURIComponent(hash.slice(8)));
  } else if (hash.indexOf("#/account/") === 0) {
    showAccount(decodeURIComponent(hash.slice(10)));
  } else if (hash.indexOf("#/funnel") === 0) {
    showFunnel();
  } else if (hash.indexOf("#/low-followers") === 0) {
    showLowFollowers();
  } else if (hash.indexOf("#/revenue") === 0) {
    showRevenue();
  } else if (hash.indexOf("#/logs") === 0) {
    showLogs();
  } else {
    showOverview();
  }
}

async function loadUsers() {
  var res = await fetch("/api/users", { credentials: "include" });
  var data = await res.json();
  if (!data.ok) {
    alert(data.error || "加载账号失败");
    return;
  }
  data.current = state.user ? state.user.username : "";
  renderUserList(data);
}

function renderUserList(data) {
  document.getElementById("userList").innerHTML = data.users.map(function (user) {
    var role = user.role === "admin"
      ? "管理员"
      : user.role === "leader"
        ? "组长"
        : user.role === "viewer"
          ? "公司大屏"
          : "负责人";
    var owner = user.role === "admin"
      ? "全部负责人"
      : user.role === "viewer"
        ? "全公司汇总"
      : user.role === "leader"
        ? (user.owners || []).join("、") || "--"
        : user.owner || "--";
    var ownersJson = JSON.stringify(user.owners || []);
    var active = user.active ? "启用" : "已停用";
    return '<div class="user-row" data-username="' + esc(user.username) +
      '" data-active="' + (user.active ? "1" : "0") +
      '" data-role="' + esc(user.role) + '" data-owner="' + esc(user.owner || "") +
      '" data-owners="' + esc(ownersJson) + '">' +
      "<div><b>" + esc(user.username) + "</b>" +
      (user.username === data.current ? ' <span class="hint">当前</span>' : "") +
      '</div><div>' + role + " · " + active +
      (user.must_change_password ? ' · <span class="hint">待改密</span>' : "") +
      "</div><div>" + esc(owner) +
      '</div><div class="actions"><button type="button" class="btn ghost small" data-action="toggle">' +
      (user.active ? "停用" : "启用") +
      '</button><button type="button" class="btn ghost small" data-action="edit">编辑</button>' +
      '<button type="button" class="btn ghost small" data-action="reset">重置密码</button>' +
      '<button type="button" class="btn ghost small danger" data-action="delete">删除</button></div></div>';
  }).join("") || '<div class="hint">暂无账号</div>';
  var ownerOptions = (data.owners || []).map(function (owner) {
    return '<option value="' + esc(owner) + '">' + esc(owner) + "</option>";
  }).join("");
  document.getElementById("newOwner").innerHTML =
    '<option value="">选择负责人</option>' + ownerOptions;
  document.getElementById("newOwners").innerHTML =
    (data.owners || []).map(function (owner) {
      return '<label class="owner-check"><input type="checkbox" value="' +
        esc(owner) + '"> <span>' + esc(owner) + "</span></label>";
    }).join("");
}

async function userPost(payload) {
  var res = await fetch("/api/users", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  var data = await res.json();
  if (!data.ok) {
    alert(data.error || "操作失败");
    return false;
  }
  data.current = state.user ? state.user.username : "";
  renderUserList(data);
  return true;
}

function openEditUser(username, role, owner, owners) {
  var modal = document.getElementById("editUserModal");
  modal.dataset.username = username;
  document.getElementById("editUsername").textContent = username;
  document.getElementById("editRole").value = role;
  var ownerSelect = document.getElementById("editOwner");
  ownerSelect.innerHTML = document.getElementById("newOwner").innerHTML;
  ownerSelect.value = owner || "";
  var ownersSelect = document.getElementById("editOwners");
  ownersSelect.innerHTML = document.getElementById("newOwners").innerHTML;
  var selected = owners || [];
  ownersSelect.querySelectorAll('input[type="checkbox"]').forEach(function (box) {
    box.checked = selected.indexOf(box.value) >= 0;
  });
  ownerSelect.classList.toggle("hidden", role !== "owner");
  ownerSelect.disabled = role !== "owner";
  document.getElementById("editOwnersField").classList.toggle("hidden", role !== "leader");
  modal.classList.remove("hidden");
}

document.getElementById("manageBtn").addEventListener("click", async function () {
  document.getElementById("userModal").classList.remove("hidden");
  await loadUsers();
});
document.getElementById("logsBtn").addEventListener("click", function () {
  if (location.hash === "#/logs") showLogs();
  else location.hash = "#/logs";
});
document.getElementById("funnelBtn").addEventListener("click", function () {
  if (location.hash === "#/funnel") showFunnel();
  else location.hash = "#/funnel";
});
document.getElementById("lowFollowersBtn").addEventListener("click", function () {
  if (location.hash === "#/low-followers") showLowFollowers();
  else location.hash = "#/low-followers";
});
document.getElementById("revenueBtn").addEventListener("click", function () {
  if (location.hash === "#/revenue") showRevenue();
  else location.hash = "#/revenue";
});

function setRouterMessage(text, isError) {
  var el = document.getElementById("routerMessage");
  el.textContent = text || "";
  el.style.color = isError ? "#c53030" : "";
}

function resetRouterPreview() {
  state.routerPreview = null;
  var box = document.getElementById("routerPreview");
  box.classList.add("hidden");
  box.innerHTML = "";
  document.getElementById("routerConfirmBtn").disabled = true;
}

function openRouterModal() {
  document.getElementById("routerPhoneId").value = "";
  resetRouterPreview();
  setRouterMessage("", false);
  document.getElementById("routerPreviewBtn").disabled = false;
  document.getElementById("routerModal").classList.remove("hidden");
  document.getElementById("routerPhoneId").focus();
}

async function routerPreviewRequest() {
  var phone = document.getElementById("routerPhoneId").value.trim();
  resetRouterPreview();
  if (!phone) {
    setRouterMessage("请输入手机编号", true);
    return;
  }
  setRouterMessage("正在查询 WPS 和路由器当前出口…", false);
  var previewBtn = document.getElementById("routerPreviewBtn");
  previewBtn.disabled = true;
  try {
    var res = await fetch("/api/router/exit?phone_id=" + encodeURIComponent(phone), {
      cache: "no-store",
      credentials: "include"
    });
    if (res.status === 401) { location.href = "/login"; return; }
    var data = await res.json();
    if (!data.ok) {
      setRouterMessage(data.error || "查询失败", true);
      return;
    }
    state.routerPreview = data;
    var box = document.getElementById("routerPreview");
    box.innerHTML =
      "<div>手机编号：<b>" + esc(data.phone_id) + "</b></div>" +
      "<div>目标出口：<b>" + esc(data.target) + "</b></div>" +
      "<div>当前出口：<b>" + esc(data.current || "未知") + "</b></div>" +
      "<div>" + (data.changed ? "点击「确认切换」后修改 .3 手动选择出口。" : "当前已经是目标出口，无需切换。") + "</div>";
    box.classList.remove("hidden");
    document.getElementById("routerConfirmBtn").disabled = !data.changed;
    setRouterMessage(data.changed ? "请确认后再执行切换。" : "无需切换。", false);
  } catch (err) {
    setRouterMessage("查询失败：" + String(err), true);
  } finally {
    previewBtn.disabled = false;
  }
}

async function routerConfirmRequest() {
  var data = state.routerPreview;
  if (!data) {
    setRouterMessage("请先查询当前出口", true);
    return;
  }
  var ok = confirm(
    "确认将 192.168.8.3 的「手动选择出口」从 " + (data.current || "未知") +
    " 切换到 " + data.target + "？\n\n只修改手动选择出口，不会校验手机实际出口。"
  );
  if (!ok) return;
  var confirmBtn = document.getElementById("routerConfirmBtn");
  confirmBtn.disabled = true;
  setRouterMessage("正在切换，请稍候…", false);
  try {
    var res = await fetch("/api/router/exit", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone_id: data.phone_id })
    });
    if (res.status === 401) { location.href = "/login"; return; }
    var result = await res.json();
    if (!result.ok) {
      setRouterMessage(result.error || "切换失败", true);
      confirmBtn.disabled = false;
      return;
    }
    state.routerPreview = null;
    var box = document.getElementById("routerPreview");
    box.innerHTML =
      "<div>手机编号：<b>" + esc(result.phone_id) + "</b></div>" +
      "<div>目标出口：<b>" + esc(result.target) + "</b></div>" +
      "<div>切换结果：<b>" + esc(result.previous || "未知") + " → " + esc(result.current || "未知") + "</b>" +
      (result.changed ? "" : "（未变化）") + "</div>" +
      '<div class="note">仅确认 .3 手动选择出口已切换，未校验手机实际出口。</div>';
    box.classList.remove("hidden");
    setRouterMessage("路由器手动出口已切换。", false);
  } catch (err) {
    setRouterMessage("切换失败：" + String(err), true);
    confirmBtn.disabled = false;
  }
}

document.getElementById("routerBtn").addEventListener("click", openRouterModal);
document.getElementById("closeRouterModal").addEventListener("click", function () {
  document.getElementById("routerModal").classList.add("hidden");
});
document.getElementById("routerPhoneId").addEventListener("input", function () {
  resetRouterPreview();
  setRouterMessage("", false);
});
document.getElementById("routerPhoneId").addEventListener("keydown", function (e) {
  if (e.key === "Enter") {
    e.preventDefault();
    routerPreviewRequest();
  }
});
document.getElementById("routerPreviewBtn").addEventListener("click", routerPreviewRequest);
document.getElementById("routerConfirmBtn").addEventListener("click", routerConfirmRequest);
document.getElementById("closeUserModal").addEventListener("click", function () {
  document.getElementById("userModal").classList.add("hidden");
});
document.getElementById("newRole").addEventListener("change", function (e) {
  var role = e.target.value;
  var owner = document.getElementById("newOwner");
  var owners = document.getElementById("newOwners");
  owner.classList.toggle("hidden", role !== "owner");
  owner.disabled = role !== "owner";
  owners.classList.toggle("hidden", role !== "leader");
});
document.getElementById("closeEditUser").addEventListener("click", function () {
  document.getElementById("editUserModal").classList.add("hidden");
});
document.getElementById("editRole").addEventListener("change", function (e) {
  var role = e.target.value;
  var owner = document.getElementById("editOwner");
  var ownersField = document.getElementById("editOwnersField");
  owner.classList.toggle("hidden", role !== "owner");
  owner.disabled = role !== "owner";
  ownersField.classList.toggle("hidden", role !== "leader");
});
document.getElementById("saveEditUser").addEventListener("click", async function () {
  var modal = document.getElementById("editUserModal");
  var username = modal.dataset.username;
  var role = document.getElementById("editRole").value;
  var owner = document.getElementById("editOwner").value;
  var owners = Array.from(
    document.querySelectorAll("#editOwners input[type='checkbox']:checked")
  ).map(function (input) { return input.value; });
  if (role === "owner" && !owner) {
    alert("负责人账号需要选择负责人");
    return;
  }
  if (role === "leader" && !owners.length) {
    alert("组长账号至少选择一个负责人");
    return;
  }
  if (!await userPost({
    action: "update", username: username, role: role, owner: owner, owners: owners
  })) return;
  modal.classList.add("hidden");
});
document.getElementById("createUserForm").addEventListener("submit", async function (e) {
  e.preventDefault();
  var role = document.getElementById("newRole").value;
  var owner = document.getElementById("newOwner").value;
  var owners = Array.from(
    document.querySelectorAll("#newOwners input[type='checkbox']:checked")
  ).map(function (input) { return input.value; });
  if (role === "owner" && !owner) {
    alert("负责人账号需要选择负责人");
    return;
  }
  if (role === "leader" && !owners.length) {
    alert("组长账号至少选择一个负责人");
    return;
  }
  if (!await userPost({
    action: "create",
    username: document.getElementById("newUsername").value.trim(),
    password: document.getElementById("newPassword").value,
    role: role,
    owner: owner,
    owners: owners
  })) return;
  e.target.reset();
  var newPassword = document.getElementById("newPassword");
  newPassword.type = "password";
  var newPasswordEye = newPassword.closest(".password-wrap").querySelector(".eye-btn");
  if (newPasswordEye) {
    newPasswordEye.classList.remove("is-visible");
    newPasswordEye.setAttribute("aria-label", "显示密码");
    newPasswordEye.title = "显示密码";
  }
  document.getElementById("newOwner").classList.remove("hidden");
  document.getElementById("newOwner").disabled = false;
  document.getElementById("newOwners").classList.add("hidden");
});
document.getElementById("userList").addEventListener("click", async function (e) {
  var btn = e.target.closest("button[data-action]");
  if (!btn) return;
  var row = btn.closest(".user-row");
  var username = row.getAttribute("data-username");
  if (btn.dataset.action === "toggle") {
    await userPost({
      action: row.getAttribute("data-active") === "1" ? "disable" : "enable",
      username: username
    });
  } else if (btn.dataset.action === "reset") {
    var resetModal = document.getElementById("resetPasswordModal");
    resetModal.dataset.username = username;
    document.getElementById("resetUsername").textContent = username;
    var resetInput = document.getElementById("resetPassword");
    resetInput.value = "";
    resetInput.type = "password";
    var resetEye = resetInput.closest(".password-wrap").querySelector(".eye-btn");
    if (resetEye) {
      resetEye.classList.remove("is-visible");
      resetEye.setAttribute("aria-label", "显示密码");
      resetEye.title = "显示密码";
    }
    resetModal.classList.remove("hidden");
  } else if (btn.dataset.action === "delete") {
    if (confirm("确定删除账号 " + username + "？删除后无法恢复。")) {
      await userPost({ action: "delete", username: username });
    }
  } else if (btn.dataset.action === "edit") {
    var owners = [];
    try {
      owners = JSON.parse(row.getAttribute("data-owners") || "[]");
    } catch (err) {
      owners = [];
    }
    openEditUser(
      username,
      row.getAttribute("data-role") || "owner",
      row.getAttribute("data-owner") || "",
      owners
    );
  }
});

document.getElementById("closeResetPassword").addEventListener("click", function () {
  document.getElementById("resetPasswordModal").classList.add("hidden");
});
document.getElementById("saveResetPassword").addEventListener("click", async function () {
  var modal = document.getElementById("resetPasswordModal");
  var username = modal.dataset.username;
  var input = document.getElementById("resetPassword");
  if (input.value.length < 6) {
    alert("密码至少 6 位");
    return;
  }
  if (await userPost({ action: "update", username: username, password: input.value })) {
    input.value = "";
    modal.classList.add("hidden");
  }
});

document.addEventListener("click", function (e) {
  var btn = e.target.closest(".eye-btn");
  if (!btn) return;
  var wrap = btn.closest(".password-wrap");
  var input = wrap ? wrap.querySelector("input") : null;
  if (!input) return;
  var show = input.type === "password";
  input.type = show ? "text" : "password";
  btn.classList.toggle("is-visible", show);
  btn.setAttribute("aria-label", show ? "隐藏密码" : "显示密码");
  btn.title = show ? "隐藏密码" : "显示密码";
});

function isoDate(value) {
  var year = value.getFullYear();
  var month = String(value.getMonth() + 1).padStart(2, "0");
  var day = String(value.getDate()).padStart(2, "0");
  return year + "-" + month + "-" + day;
}

function initDayPicker() {
  var input = document.getElementById("dayDate");
  var today = new Date();
  var min = new Date(today);
  min.setDate(today.getDate() - 59);
  input.max = isoDate(today);
  input.min = isoDate(min);
}

async function loadDay(date) {
  var card = document.getElementById("dayCard");
  try {
    var res = await fetch("/api/day?date=" + encodeURIComponent(date), {
      cache: "no-store",
      credentials: "include"
    });
    if (res.status === 401) {
      location.href = "/login";
      return;
    }
    var data = await res.json();
    if (!data.ok) {
      alert(data.error || "加载失败");
      return;
    }
    document.getElementById("dayLabel").textContent = date;
    document.getElementById("dayHint").textContent =
      data.rows.length + " 个账号 · " + data.totals.videos + " 条视频";
    document.querySelector("#dayTable tbody").innerHTML = data.rows.map(function (row) {
      return "<tr><td>" + esc(row.owner) + '</td><td class="acct"><a class="link" href="#/account/' +
        encodeURIComponent(row.username) + '">@' + esc(row.username) + "</a></td><td>" + profileLink(row.username) + "</td><td>" +
        esc(row.phone_id || "--") + "</td><td>" + row.videos + "</td><td>" +
        fmt(row.play) + "</td><td>" + fmt(row.like_count) + "</td><td>" +
        fmt(row.comment_count) + "</td><td>" + fmt(row.save_count) + "</td><td>" +
        fmt(row.share_count) + "</td><td>" + fmt(row.followers) + "</td></tr>";
    }).join("") || '<tr><td colspan="11" class="hint">这一天没有发布记录</td></tr>';
    card.classList.remove("hidden");
  } catch (err) {
    alert("加载失败：" + String(err));
  }
}

initDayPicker();

window.addEventListener("hashchange", route);
route();
setInterval(load, 30 * 60 * 1000);
