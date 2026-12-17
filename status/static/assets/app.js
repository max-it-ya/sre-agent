"use strict";

const STATE_LABEL = {
  ok: "Работает",
  problems: "Проблемы",
  down: "Недоступен",
  maintenance: "Техработы",
  unknown: "Проверяем",
};
const OVERALL = {
  ok: "Все системы работают",
  problems: "Есть проблемы",
  down: "Есть недоступные системы",
  maintenance: "Идут технические работы",
  unknown: "Проверяем системы",
};
const THEMES = ["auto", "light", "dark"];
const THEME_LABEL = { auto: "Тема: авто", light: "Тема: светлая", dark: "Тема: тёмная" };
const PERIODS = [
  ["1h", "1 ч"], ["3h", "3 ч"], ["5h", "5 ч"], ["24h", "24 ч"], ["40h", "40 ч"], ["72h", "72 ч"],
  ["7d", "7 дн"], ["30d", "30 дн"], ["90d", "90 дн"],
];
const PERIOD_TITLE = {
  "1h": "час", "3h": "3 часа", "5h": "5 часов", "24h": "24 часа", "40h": "40 часов", "72h": "72 часа",
  "7d": "7 дней", "30d": "30 дней", "90d": "90 дней",
};
const DEFAULT_PERIOD = "7d";
let period = DEFAULT_PERIOD;

const $ = (sel) => document.querySelector(sel);

function fmtTime(ts) {
  if (!ts) return "";
  return new Date(ts * 1000).toLocaleString("ru-RU", {
    timeZone: "Europe/Moscow", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit",
  });
}

function fmtDuration(seconds) {
  if (!seconds || seconds < 60) return `${Math.max(1, Math.round(seconds || 0))} с`;
  const m = Math.round(seconds / 60);
  if (m < 60) return `${m} мин`;
  const h = Math.floor(m / 60);
  return `${h} ч ${m % 60} мин`;
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function getJSON(path) {
  const r = await fetch(path, { headers: { Accept: "application/json" }, credentials: "omit" });
  if (!r.ok) throw new Error(String(r.status));
  return r.json();
}

function setSummary(data) {
  const signal = $("#signal");
  signal.dataset.state = data.overall || "unknown";
  $("#overall").textContent = OVERALL[data.overall] || OVERALL.unknown;
  $("#updated").textContent = data.updated_at ? `проверено ${fmtTime(data.updated_at)} МСК` : "данных пока нет";

  const box = $("#components");
  box.replaceChildren();
  for (const c of [...(data.components || []), ...(data.categories || [])]) {
    const row = el("article", "component");
    row.dataset.state = c.state || "unknown";
    const name = el("div", "name");
    name.append(el("b", "", c.title), el("span", "state", STATE_LABEL[c.state] || STATE_LABEL.unknown));
    const latency = el("span", "latency", c.latency_ms == null ? "" : `${c.latency_ms} мс`);
    row.append(name, latency, el("span", "muted", c.checked_at ? fmtTime(c.checked_at) : ""));
    box.append(row);
  }
}

function fmtCell(ts, size) {
  const opts = size >= 86400
    ? { day: "numeric", month: "long" }
    : { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" };
  return new Date(ts * 1000).toLocaleString("ru-RU", { timeZone: "Europe/Moscow", ...opts });
}

function renderBars(data) {
  const box = $("#history");
  box.replaceChildren();
  $("#history-title").textContent = `Доступность за ${PERIOD_TITLE[data.period] || data.period}`;
  for (const r of data.rows || []) {
    const row = el("div", "history-row");
    const counted = r.cells.filter((c) => c.uptime != null);
    const avg = counted.length ? counted.reduce((sum, c) => sum + c.uptime, 0) / counted.length : null;
    const label = el("div", "history-label");
    label.append(el("b", "", r.title), el("span", "", avg == null ? "" : `${avg.toFixed(avg >= 99.95 ? 0 : 2)}%`));
    const bars = el("div", "bars");
    r.cells.forEach((c, i) => {
      const bar = el("span", "bar");
      if (c.state === "none") bar.classList.add("empty");
      else bar.dataset.state = c.state;
      const at = fmtCell(data.start + i * data.bucket_seconds, data.bucket_seconds);
      bar.title = c.state === "none" ? `${at}: нет данных`
        : c.uptime != null ? `${at}: ${c.uptime.toFixed(2)}% доступности`
        : `${at}: ${STATE_LABEL[c.state] || ""}`;
      bars.append(bar);
    });
    row.append(label, bars);
    box.append(row);
  }
  if (!(data.rows || []).length) box.append(el("p", "empty-note", "История появится после первых проверок."));
}

function setupPeriods() {
  const box = $("#periods");
  try {
    const saved = localStorage.getItem("status-period");
    if (PERIODS.some(([id]) => id === saved)) period = saved;
  } catch (e) { /* без хранилища остаётся период по умолчанию */ }
  const buttons = PERIODS.map(([id, label]) => {
    const b = el("button", "period", label);
    b.type = "button";
    b.dataset.period = id;
    b.addEventListener("click", () => {
      period = id;
      try { localStorage.setItem("status-period", id); } catch (e) { /* не страшно */ }
      mark();
      loadBars();
    });
    box.append(b);
    return b;
  });
  const mark = () => buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.period === period)));
  mark();
}

async function loadBars() {
  try {
    renderBars(await getJSON(`/api/bars?period=${encodeURIComponent(period)}`));
  } catch (e) { /* история не должна скрывать текущий статус */ }
}

function renderIncidents(items) {
  const box = $("#incidents");
  box.replaceChildren();
  if (!items.length) {
    box.append(el("li", "empty-note", "За последнее время сбоев не записано."));
    return;
  }
  for (const it of items) {
    const li = el("li");
    const when = el("span", "when", it.ended ? fmtTime(it.started) : `${fmtTime(it.started)} — сейчас`);
    const name = el("span", "", it.count > 1 ? `${it.title} ×${it.count}` : it.title);
    if (!it.ended) name.classList.add("open");
    li.append(when, name, el("span", "when", it.ended ? fmtDuration(it.duration_seconds) : "идёт"));
    if (it.reason_state === "published" && it.reason) li.append(el("p", "reason", it.reason));
    else if (it.reason_state === "pending") li.append(el("p", "reason pending", "Выясняем причину."));
    else li.append(el("p", "reason", "Причина не указана: сбой зафиксирован."));
    box.append(li);
  }
}

function setupTheme() {
  const button = $("#theme");
  const saved = localStorage.getItem("status-theme");
  let pref = THEMES.includes(saved) ? saved : "auto";
  const apply = () => {
    if (pref === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.dataset.theme = pref;
    button.textContent = THEME_LABEL[pref];
  };
  button.addEventListener("click", () => {
    pref = THEMES[(THEMES.indexOf(pref) + 1) % THEMES.length];
    localStorage.setItem("status-theme", pref);
    apply();
  });
  apply();
}

function showError(on) {
  $("#error").classList.toggle("show", on);
  if (on) $("#error").textContent = "Не удалось обновить данные. Страница повторит попытку через минуту.";
}

async function refresh() {
  try {
    const data = await getJSON("/api/summary");
    setSummary(data);
    showError(false);
    $("#domain").textContent = location.host;
  } catch (e) {
    showError(true);
    return;
  }
  await loadBars();
  try {
    renderIncidents((await getJSON("/api/incidents?limit=50")).items || []);
  } catch (e) { /* то же */ }
}

setupTheme();
setupPeriods();
refresh();
setInterval(refresh, 10000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
