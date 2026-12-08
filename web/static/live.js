(function () {
  "use strict";

  var params = new URLSearchParams(location.search);
  if (params.get("live") !== "1") return;

  var gid = (params.get("gid") || "").toUpperCase();
  var NOMINAL_HZ = 1.126;

  function el(id) { return document.getElementById(id); }
  function num(v) { var n = Number(v); return isFinite(n) ? n : 0; }
  function fmt(v, d) {
    return num(v).toLocaleString("zh-CN", {
      minimumFractionDigits: d, maximumFractionDigits: d
    });
  }
  function hms(seconds) {
    var s = Math.max(0, Math.floor(num(seconds)));
    var h = Math.floor(s / 3600);
    var m = Math.floor((s % 3600) / 60);
    var r = s % 60;
    return [h, m, r].map(function (x) { return String(x).padStart(2, "0"); }).join(":");
  }
  function snap(obj) {
    if (obj && obj.asof) return obj;
    return obj && obj.state ? obj.state : { asof: {}, state: {} };
  }

  if (gid !== "L1-13") {
    var warn = document.createElement("div");
    warn.className = "lv-error";
    warn.textContent = "在线模式当前只支持 L1-13。请从入口选择 L1-13 后进入在线监测。";
    document.body.appendChild(warn);
    return;
  }

  var root = document.createElement("section");
  root.id = "shm-live";
  root.innerHTML =
    '<div class="lv-head">' +
      '<div><div class="lv-kicker">ONLINE MONITORING · RAW DTA</div>' +
        '<h1>L1-13 原始 AE 流</h1>' +
        '<p>服务端从当前文件位置增量读取，每次只返回已读过的秒。页面不读预计算包。</p></div>' +
      '<div class="lv-actions">' +
        '<button id="lv-restart">重新开始</button>' +
        '<a href="?ds=c3&gid=L1-13&assistant=1">退回回放</a>' +
      '</div>' +
    '</div>' +
    '<div class="lv-status" id="lv-status"><i></i><b>建立会话…</b></div>' +
    '<div class="lv-grid">' +
      '<div class="lv-stat"><label>当前循环</label><b id="lv-cycle">0</b><i>cycle · 时间乘名义频率</i></div>' +
      '<div class="lv-stat"><label>累计 hits</label><b id="lv-cum">0</b><i>本次会话已摄入</i></div>' +
      '<div class="lv-stat"><label>本秒 hits</label><b id="lv-last">0</b><i>最近一个 1 s 帧</i></div>' +
      '<div class="lv-stat"><label>hit rate</label><b id="lv-rate">0</b><i>次每小时</i></div>' +
    '</div>' +
    '<div class="lv-chart"><div class="lv-chart-head"><span>每秒 hits · 最近批次</span>' +
      '<span id="lv-window">0 点</span></div><canvas id="lv-spark"></canvas></div>' +
    '<div class="lv-controls">' +
      '<button id="lv-pause">暂停</button>' +
      '<button id="lv-resume">继续</button>' +
      '<button id="lv-reset">复位</button>' +
      '<span class="lv-speed">速度</span>' +
      '<button data-sp="1" class="on">1×</button>' +
      '<button data-sp="10">10×</button>' +
      '<button data-sp="60">60×</button>' +
    '</div>' +
    '<div class="lv-note"><span>已读 <b id="lv-elapsed">00:00:00</b> · 更新 <b id="lv-updated">--:--:--</b></span>' +
      '<span>cycle = 秒 × 1.126 Hz，不是载荷感知 cycle，也不是编码器实测。在线不返回 t85 或 n_f。</span></div>';
  document.body.appendChild(root);
  document.body.classList.add("shm-live-on");
  system("在线", "run");

  var state = {
    session: null, running: false, busy: false, timer: null,
    gen: 0, speed: 1, points: [], cycle: 0, n: 0
  };

  function status(text, cls) {
    var box = el("lv-status");
    if (!box) return;
    box.className = "lv-status" + (cls ? " " + cls : "");
    var b = box.querySelector("b");
    if (b) b.textContent = text;
  }

  function system(text, mode) {
    var box = el("sysState");
    var b = el("sysStateText");
    if (box) box.className = "sys-state" + (mode ? " " + mode : "");
    if (b) b.textContent = text;
  }

  function post(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    }).then(function (r) {
      return r.json().then(function (obj) {
        if (!r.ok) throw new Error(obj.detail || obj.message || ("HTTP " + r.status));
        return obj;
      });
    });
  }

  function drawSpark() {
    var c = el("lv-spark");
    if (!c) return;
    var w = c.clientWidth || 800;
    var h = 210;
    var dpr = window.devicePixelRatio || 1;
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
    var g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);

    g.strokeStyle = "#123142";
    g.lineWidth = 1;
    for (var i = 1; i < 4; i++) {
      var y = (h - 18) * i / 4 + 12;
      g.beginPath();
      g.moveTo(0, y);
      g.lineTo(w, y);
      g.stroke();
    }

    var pts = state.points.slice(-180);
    if (pts.length < 2) return;
    var max = 1;
    pts.forEach(function (p) { if (p > max) max = p; });
    var step = w / Math.max(1, pts.length - 1);
    g.beginPath();
    pts.forEach(function (p, j) {
      var x = j * step;
      var y = 12 + (h - 24) * (1 - p / max);
      if (j === 0) g.moveTo(x, y); else g.lineTo(x, y);
    });
    g.strokeStyle = "#00e39a";
    g.lineWidth = 2;
    g.stroke();
    g.lineTo(w, h);
    g.lineTo(0, h);
    g.closePath();
    g.fillStyle = "rgba(0,227,154,.08)";
    g.fill();
  }

  function render(obj, accepted) {
    var s = snap(obj);
    var a = s.asof || {};
    var st = s.state || {};
    state.cycle = num(a.cycle);
    state.n = num(a.n_frames);

    el("lv-cycle").textContent = fmt(state.cycle, 1);
    el("lv-cum").textContent = fmt(a.cum_hits, 0);
    el("lv-last").textContent = fmt(st.last_hits, 0);
    el("lv-rate").textContent = fmt(st.hit_rate_h, 0);
    el("lv-elapsed").textContent = hms(state.n);
    el("lv-updated").textContent = new Date().toLocaleTimeString("zh-CN", { hour12: false });

    if (accepted > 0) {
      state.points.push(num(st.last_hits));
      if (state.points.length > 180) state.points.shift();
      el("lv-window").textContent = state.points.length + " 点";
      drawSpark();
    }

    if (state.running) {
      system("在线", "run");
      status("在线 · 已读 " + hms(state.n) + " · " + fmt(state.cycle, 1) + " cycle", "ok");
    }
  }

  function schedule(ms) {
    if (state.timer) clearTimeout(state.timer);
    state.timer = setTimeout(tick, ms);
  }

  function tick() {
    if (!state.running || state.busy || !state.session) return;
    var gen = state.gen;
    state.busy = true;
    post("/api/sessions/" + encodeURIComponent(state.session) + "/source",
      { frames: state.speed }).then(function (obj) {
      if (gen !== state.gen) return;
      render(obj, num(obj.accepted));
      state.busy = false;
      if (state.points.length) drawSpark();
      if (state.running) schedule(1000);
    }).catch(function (err) {
      if (gen !== state.gen) return;
      state.running = false;
      state.busy = false;
      system("连接中断", "alarm");
      status("读取失败 · " + err.message, "err");
    });
  }

  function start() {
    if (state.session) return;
    var gen = ++state.gen;
    status("建立会话…", "");
    post("/api/sessions", { gid: gid, source: "raw" }).then(function (obj) {
      if (gen !== state.gen) return;
      state.session = obj.session;
      state.running = true;
      state.points = [];
      render(obj, 0);
      status("在线 · 已建立会话", "ok");
      tick();
    }).catch(function (err) {
      if (gen !== state.gen) return;
      system("连接失败", "alarm");
      status("会话建立失败 · " + err.message, "err");
    });
  }

  function pause() {
    if (!state.session) return;
    var gen = ++state.gen;
    state.running = false;
    state.busy = false;
    if (state.timer) clearTimeout(state.timer);
    post("/api/sessions/" + encodeURIComponent(state.session) + "/pause", {})
      .then(function (obj) {
        if (gen !== state.gen) return;
        render(obj, 0);
        system("在线暂停", "pause");
        status("已暂停 · " + hms(state.n), "");
      }).catch(function (err) { status("暂停失败 · " + err.message, "err"); });
  }

  function resume() {
    if (!state.session) return;
    var gen = ++state.gen;
    state.busy = false;
    post("/api/sessions/" + encodeURIComponent(state.session) + "/resume", {})
      .then(function (obj) {
        if (gen !== state.gen) return;
        state.running = true;
        render(obj, 0);
        system("在线", "run");
        status("在线 · 继续", "ok");
        tick();
      }).catch(function (err) { status("继续失败 · " + err.message, "err"); });
  }

  function reset() {
    if (!state.session) return;
    var wasRunning = state.running;
    var gen = ++state.gen;
    state.running = false;
    state.busy = false;
    if (state.timer) clearTimeout(state.timer);
    post("/api/sessions/" + encodeURIComponent(state.session) + "/reset", {})
      .then(function (obj) {
        if (gen !== state.gen) return;
        state.points = [];
        render(obj, 0);
        drawSpark();
        if (wasRunning) {
          state.running = true;
          system("在线", "run");
          tick();
        } else {
          system("在线暂停", "pause");
          status("已复位 · 等待继续", "");
        }
      }).catch(function (err) { status("复位失败 · " + err.message, "err"); });
  }

  el("lv-pause").addEventListener("click", pause);
  el("lv-resume").addEventListener("click", resume);
  el("lv-reset").addEventListener("click", reset);
  el("lv-restart").addEventListener("click", function () {
    state.session = null;
    state.points = [];
    state.running = false;
    state.busy = false;
    state.gen++;
    if (state.timer) clearTimeout(state.timer);
    start();
  });

  Array.prototype.forEach.call(root.querySelectorAll("[data-sp]"), function (b) {
    b.addEventListener("click", function () {
      state.speed = Number(b.getAttribute("data-sp")) || 1;
      Array.prototype.forEach.call(root.querySelectorAll("[data-sp]"), function (x) {
        x.classList.toggle("on", x === b);
      });
    });
  });

  window.addEventListener("resize", drawSpark);
  window.SHM_LIVE_STATE = state;
  start();
})();
