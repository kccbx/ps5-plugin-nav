(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const form = $("scan-form");
  const ipInput = $("ip");
  const startInput = $("start-port");
  const endInput = $("end-port");
  const scanButton = $("scan-button");
  const buttonText = scanButton.querySelector(".button-text");
  const statusBox = $("scan-status");
  const statusTitle = $("status-title");
  const statusDetail = $("status-detail");
  const elapsedEl = $("elapsed-seconds");
  const errorBox = $("scan-error");
  const idlePanel = $("idle");
  const results = $("results");
  const emptyState = $("empty-state");
  const grid = $("web-grid");
  const rescanButton = $("rescan-button");
  const fullRangeButton = $("full-range");
  let scanning = false;
  let elapsedTimer = null;
  let scanStarted = 0;
  let freshScanCompleted = false;
  // v1.0.2 uses a new key so values auto-saved by older versions that had a
  // prefilled default do not masquerade as a user-entered IP after upgrading.
  const IP_STORAGE_KEY = "ps5nav.ip.manual";
  try { localStorage.removeItem("ps5nav.ip"); } catch (_) { /* ignore */ }

  // The IP is entered manually. A valid value is saved locally and restored next time;
  // clearing the field removes the saved value.
  try {
    const savedIp = localStorage.getItem(IP_STORAGE_KEY);
    if (savedIp && validIPv4(savedIp)) ipInput.value = savedIp.trim();
  } catch (_) { /* storage can be disabled; harmless */ }

  const numberFormat = new Intl.NumberFormat("zh-CN");
  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
  }
  function clearError() {
    errorBox.textContent = "";
    errorBox.hidden = true;
  }
  function validIPv4(value) {
    const parts = value.trim().split(".");
    if (parts.length !== 4) return false;
    return parts.every((p) => /^(0|[1-9]\d{0,2})$/.test(p) && Number(p) <= 255);
  }
  function rememberIp(value) {
    try {
      const ip = value.trim();
      if (validIPv4(ip)) localStorage.setItem(IP_STORAGE_KEY, ip);
      else if (!ip) localStorage.removeItem(IP_STORAGE_KEY);
    } catch (_) { /* storage can be disabled; harmless */ }
  }
  function readTarget() {
    const ip = ipInput.value.trim();
    const start = Number(startInput.value);
    const end = Number(endInput.value);
    if (!validIPv4(ip)) return { error: "请输入有效的 IPv4 地址" };
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 1 || end > 65535 || start > end) {
      return { error: "端口范围无效：起始端口必须 ≤ 结束端口，且在 1–65535 之间。" };
    }
    return { ip, start, end };
  }

  function hueForPort(port) {
    const hues = [198, 185, 163, 220, 272, 333, 31, 253, 150, 45, 12];
    return hues[port % hues.length];
  }

  function addOtherChips(container, ports) {
    container.replaceChildren();
    ports.forEach((port) => {
      const chip = document.createElement("span");
      chip.className = "port-chip";
      chip.textContent = String(port);
      chip.title = `TCP 端口 ${port} 开放`;
      container.appendChild(chip);
    });
  }

  function makeCard(item, index) {
    const card = document.createElement("a");
    card.className = "service-card" + (item.recognized ? "" : " is-unknown");
    card.href = item.url;
    card.target = "_blank";
    card.rel = "noopener noreferrer";
    card.style.setProperty("--hue", String(hueForPort(item.port)));
    card.style.setProperty("--delay", `${Math.min(index, 10) * 42}ms`);
    card.title = `打开 ${item.name} · ${item.url}`;

    const top = document.createElement("div");
    top.className = "card-top";
    const icon = document.createElement("div");
    icon.className = "service-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = item.icon || "🌐";
    const tag = document.createElement("span");
    tag.className = "service-tag";
    tag.textContent = item.tag || "网页服务";
    top.append(icon, tag);

    const title = document.createElement("h3");
    title.textContent = item.name;
    if (item.version && !item.name.toLowerCase().includes(item.version.toLowerCase())) {
      const ver = document.createElement("span");
      ver.className = "version-pill";
      ver.textContent = item.version;
      title.appendChild(ver);
    }

    const desc = document.createElement("p");
    desc.className = "service-desc";
    desc.textContent = item.description;

    const foot = document.createElement("div");
    foot.className = "card-foot";
    const endpoint = document.createElement("span");
    endpoint.className = "endpoint";
    const strong = document.createElement("b");
    strong.textContent = `:${item.port}`;
    endpoint.append(document.createTextNode(item.url.replace(/^http:\/\//, "").replace(/\/$/, "").replace(`:${item.port}`, "")), strong);
    const open = document.createElement("span");
    open.className = "open-link";
    open.append("打开 ");
    const arrow = document.createElement("span");
    arrow.setAttribute("aria-hidden", "true");
    arrow.textContent = "↗";
    open.appendChild(arrow);
    foot.append(endpoint, open);

    card.append(top, title, desc, foot);
    return card;
  }

  function renderResults(data, restored = false) {
    idlePanel.hidden = true;
    results.hidden = false;
    emptyState.hidden = true;
    $("web-count").textContent = String(data.web_count);
    const seconds = (data.elapsed_ms / 1000).toFixed(1);
    $("result-summary").textContent = `在 ${data.ip} 扫描了 ${numberFormat.format(data.scanned_ports)} 个端口，用时 ${seconds} 秒；发现 ${data.web_count} 个网页入口。`;
    grid.replaceChildren();
    data.web.forEach((item, index) => grid.appendChild(makeCard(item, index)));

    const otherDetails = $("other-details");
    if (data.other_open_ports.length) {
      otherDetails.hidden = false;
      $("other-count").textContent = String(data.other_open_ports.length);
      addOtherChips($("other-chips"), data.other_open_ports);
    } else {
      otherDetails.hidden = true;
    }
    const finishedAt = new Date(data.finished_at).toLocaleString("zh-CN", { hour12: false });
    $("scan-meta").textContent = restored
      ? `已保留上次扫描结果 · 扫描完成于 ${finishedAt} · 本次打开未重新扫描，点「再扫一次」可刷新`
      : `扫描完成于 ${finishedAt} · 每个入口都在新标签页打开`;
    results.classList.toggle("is-restored", restored);
    if (!data.web.length) renderEmpty(data);
  }

  function renderEmpty(data) {
    results.hidden = true;
    emptyState.hidden = false;
    $("empty-detail").textContent = `在 ${data.ip} 的 ${data.start_port}–${data.end_port} 端口里没有找到网页后台（开放端口 ${data.open_port_count} 个）。`;
    const wrap = $("empty-other-wrap");
    if (data.other_open_ports.length) {
      wrap.hidden = false;
      addOtherChips($("empty-other-chips"), data.other_open_ports);
    } else {
      wrap.hidden = true;
    }
  }

  function beginTimer() {
    scanStarted = performance.now();
    elapsedEl.textContent = "0";
    clearInterval(elapsedTimer);
    elapsedTimer = setInterval(() => {
      elapsedEl.textContent = String(Math.floor((performance.now() - scanStarted) / 1000));
    }, 250);
  }

  async function startScan() {
    if (scanning) return;
    clearError();
    const target = readTarget();
    if (target.error) {
      showError(target.error);
      ipInput.focus();
      return;
    }
    rememberIp(target.ip);
    scanning = true;
    scanButton.disabled = true;
    scanButton.classList.add("is-scanning");
    buttonText.textContent = "扫描中…";
    rescanButton.disabled = true;
    results.hidden = true;
    emptyState.hidden = true;
    idlePanel.hidden = true;
    statusTitle.textContent = `正在扫描 ${target.ip} …`;
    statusDetail.textContent = `逐个检查 ${numberFormat.format(target.end - target.start + 1)} 个端口，再识别其中的网页后台。通常需要十几秒，请稍候。`;
    statusBox.hidden = false;
    beginTimer();
    try {
      const response = await fetch("/api/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ip: target.ip, start: target.start, end: target.end }),
        cache: "no-store"
      });
      let data;
      try { data = await response.json(); } catch (_) { throw new Error("本地服务返回了无法识别的内容"); }
      if (!response.ok || !data.ok) throw new Error(data.error || "扫描失败");
      freshScanCompleted = true;
      renderResults(data, false);
    } catch (err) {
      idlePanel.hidden = false;
      showError(err && err.message ? `扫描失败：${err.message}` : "扫描失败，请确认本地服务还在运行。");
    } finally {
      clearInterval(elapsedTimer);
      scanning = false;
      scanButton.disabled = false;
      scanButton.classList.remove("is-scanning");
      buttonText.textContent = "开始扫描";
      rescanButton.disabled = false;
      statusBox.hidden = true;
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    startScan();
  });
  rescanButton.addEventListener("click", startScan);
  fullRangeButton.addEventListener("click", () => {
    startInput.value = "1";
    endInput.value = "65535";
    clearError();
  });
  ipInput.addEventListener("input", () => rememberIp(ipInput.value));
  ipInput.addEventListener("blur", () => rememberIp(ipInput.value));
  [ipInput, startInput, endInput].forEach((el) => el.addEventListener("input", clearError));

  // Show the last successful scan saved by the local server, without touching
  // the network. Only an explicit button click starts a new scan.
  async function restoreLastScan() {
    try {
      const response = await fetch("/api/last-scan", { cache: "no-store" });
      if (!response.ok) return;
      const payload = await response.json();
      if (!scanning && !freshScanCompleted && payload && payload.ok && payload.result) {
        renderResults(payload.result, true);
      }
    } catch (_) { /* no saved result or local service temporarily unavailable */ }
  }
  restoreLastScan();
})();
