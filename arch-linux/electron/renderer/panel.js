/* Panel JellyfishPC - pełny port panelu Tkinter: sekcje Panel / Dzieci /
   Ciekawostki / Urządzenia / Licencje, logo i ikony z assets/, paleta theme.py.
   Logika: ipc_backend.py przez window.jellyfish.invoke(). */

const $ = (s) => document.querySelector(s);
const DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];

let S = {};
let T = {};
let CH = { configured: false, children: [] };
let FACTS = { enabled: true, default_enabled: true, items: [] };
let DEV = {};
let LIC = { dependencies: [], sound: {} };
let PP = { fx: 0.5, fy: 0.9 };
let ppDraft = null;
let ppDragging = false;
let authed = false;
let pinActive = false;
let section = "panel";
let modalHandler = null;
const openCards = new Set();

/* ------------------------------ helpers ---------------------------- */
function esc(v) {
  return String(v == null ? "" : v).replace(/[&<>"']/g, (m) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]
  ));
}
function ph(name, cls) {
  const cp = window.PH && window.PH[name];
  if (cp == null) return `<span class="ph ${cls || ""}">•</span>`;
  return `<span class="ph ${cls || ""}">${String.fromCodePoint(cp)}</span>`;
}
function logo(cls) {
  return `<img class="logo-img ${cls || ""}" src="../assets/logo.png" alt="Jellyfish">`;
}
function invoke(method, params) { return window.jellyfish.invoke(method, params || {}); }
function label(key, vars) {
  let s = (T && T[key]) || key;
  if (vars) Object.keys(vars).forEach((k) => { s = s.split(`{${k}}`).join(vars[k]); });
  return s;
}
function fmtMin(n) {
  n = Math.max(0, Math.round(Number(n) || 0));
  const h = Math.floor(n / 60), m = n % 60;
  return h > 0 ? `${h} h ${m} min` : `${m} min`;
}
function roleLabel(r) {
  return label(r === "parent" ? "role_parent" : r === "skipped" ? "role_skipped" : "role_child");
}

/* ------------------------------ toast/modal ------------------------ */
let toastTimer = null;
function toast(msg, kind) {
  const old = document.querySelector(".toast");
  if (old) old.remove();
  const el = document.createElement("div");
  el.className = "toast " + (kind || "");
  el.textContent = msg;
  document.body.appendChild(el);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.remove(), 4200);
}

function openModal(title, bodyHtml, okLabel, onOk) {
  $("#modalTitle").textContent = title;
  $("#modalBody").innerHTML = bodyHtml;
  $("#modalOk").textContent = okLabel || label("confirm");
  $("#modalCancel").textContent = label("cancel");
  $("#modal").classList.remove("hidden");
  modalHandler = onOk;
  return $("#modalBody");
}
function closeModal() {
  $("#modal").classList.add("hidden");
  $("#modalBody").innerHTML = "";
  modalHandler = null;
}
function modalError(msg) {
  let box = $("#modalBody .modal-err");
  if (!box) {
    box = document.createElement("div");
    box.className = "notice err modal-err";
    $("#modalBody").appendChild(box);
  }
  box.textContent = msg;
}
function errText(e) {
  const key = e && e.message ? e.message : String(e);
  return label(key) !== key ? label(key) : key;
}

/* ------------------------------ boot ------------------------------- */
async function refreshState(withStrings) {
  S = await invoke("app.state");
  // Napisy pobieramy tylko przy starcie i po zmianie jezyka. Pobieranie
  // calego slownika przy kazdym takcie (1 s) bylo ciezkie i powodowalo
  // opoznienia/miganie panelu.
  if (withStrings || !T || !Object.keys(T).length || refreshState._lang !== S.lang) {
    T = await invoke("app.strings");
    refreshState._lang = S.lang;
  }
  document.body.dataset.theme = S.dark ? "dark" : "light";
}
async function loadChildren() {
  try { CH = await invoke("panel.children"); } catch (e) { CH = { configured: false, children: [] }; }
}
async function loadPopupPosition() {
  try { PP = await invoke("panel.popup_position"); }
  catch (e) { PP = { fx: 0.5, fy: 0.9 }; }
  ppDraft = null;
  ppDragging = false;
}

/* ------------------------------ PIN -------------------------------- */
function renderPin() {
  pinActive = true;
  $("#app").innerHTML = `
    <div class="pin-screen">
      ${logo()}
      <div class="pin-app">Jellyfish</div>
      <div class="pin-sub">${esc(label("admin_title"))}</div>
      <div class="pin-card">
        <label>${esc(label("admin_pin_label"))}</label>
        <input id="pinInput" class="pin-input" type="password" inputmode="numeric"
               maxlength="4" autocomplete="off" autofocus>
        <div id="pinErr" class="pin-err">${S.has_pin ? "" : esc(label("admin_first_pin"))}</div>
        <button id="pinBtn" class="btn accent wide" disabled>${esc(label("admin_enter"))}</button>
      </div>
    </div>`;

  const input = $("#pinInput");
  const btn = $("#pinBtn");
  const err = $("#pinErr");
  const sync = () => { btn.disabled = !/^\d{4}$/.test(input.value); };
  input.addEventListener("input", sync);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !btn.disabled) submit(); });
  btn.addEventListener("click", submit);

  async function submit() {
    try {
      const res = await invoke("app.verify_pin", { pin: input.value });
      if (res.ok) {
        authed = true;
        await refreshState();
        if (S.role !== "skipped") await loadChildren();
        if (S.role === "parent") await loadPopupPosition();
        render();
        return;
      }
      input.value = "";
      sync();
      input.focus();
      err.classList.add("bad");
      if (res.error === "admin_pin_locked") {
        err.textContent = label("admin_pin_locked", { s: res.locked });
      } else {
        err.textContent = label(res.error || "admin_wrong_pin");
      }
    } catch (e) {
      err.classList.add("bad");
      err.textContent = errText(e);
    }
  }
  input.focus();

  // Gdy kompozytor nie da oknu fokusu, kliknięcia i klawisze mogą nie
  // docierać do pola. Kliknięcie gdziekolwiek na ekranie PIN ustawia
  // kursor w polu, a cyfry/Enter działają nawet bez wcześniejszego
  // kliknięcia w sam input.
  const focusPin = () => {
    if (!pinActive) return;
    try { input.focus(); } catch (e) {}
  };
  const screen = $(".pin-screen");
  if (screen) screen.addEventListener("click", focusPin);
  window.addEventListener("focus", focusPin);
  document.addEventListener("keydown", (e) => {
    if (!pinActive || !document.body.contains(input)) return;
    if (document.activeElement === input) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (/^\d$/.test(e.key)) {
      input.value = (input.value + e.key).slice(0, 4);
      sync();
      focusPin();
      e.preventDefault();
    } else if (e.key === "Enter" && !btn.disabled) {
      submit();
      e.preventDefault();
    }
  });
}

/* ------------------------------ shell ------------------------------ */
function navItems() {
  const items = [["panel", "house", "nav_panel"]];
  // Wszystkie zakladki sa dostepne takze na koncie dziecka (po PIN-ie),
  // z wyjatkiem kont pominetych w konfiguratorze.
  if (S.role !== "skipped") {
    items.push(["children", "baby", "nav_children"]);
    items.push(["facts", "lightbulb", "nav_facts"]);
    items.push(["devices", "device-mobile", "nav_devices"]);
    items.push(["licenses", "scroll", "nav_licenses"]);
  }
  return items.map(([key, icon, text]) => `
    <button class="nav-item ${section === key ? "active" : ""}" data-sec="${key}">
      ${ph(icon)}<span>${esc(label(text))}</span></button>`).join("");
}

function render() {
  pinActive = false;
  $("#app").innerHTML = `
    <div class="shell">
      <aside class="sidebar">
        <div class="brand">
          ${logo()}
          <div>
            <div class="brand-name">Jellyfish</div>
            <div class="brand-sub">Parental Controls</div>
          </div>
        </div>
        <nav class="nav">${navItems()}</nav>
        <div class="side-foot">
          <button class="btn outline" id="btnWizard" style="width:100%;margin-bottom:12px">
            ${ph("sliders-horizontal")}Konfigurator</button>
          <div>Jellyfish Parental Controls</div>
          <div>${esc(label("version_label"))}</div>
        </div>
      </aside>
      <main class="content"><div class="scroll" id="scroll"></div></main>
    </div>`;

  document.querySelectorAll("[data-sec]").forEach((el) => {
    el.addEventListener("click", () => {
      const next = el.getAttribute("data-sec");
      section = next;
      render();
      if (next === "children") reloadChildren();
      if (next === "facts") { Promise.all([loadChildren(), loadFacts()]).then(() => { if (section === "facts") render(); }); }
      if (next === "devices") { Promise.all([loadChildren(), loadDevices()]).then(() => { if (section === "devices") render(); }); }
      if (next === "licenses") loadLicenses();
    });
  });

  const target = $("#scroll");
  target.innerHTML = sectionHtml();
  target.scrollTop = 0;
  bindSection();
}

function sectionHtml() {
  if (section === "children") return childrenSection();
  if (section === "facts") return factsSection();
  if (section === "devices") return devicesSection();
  if (section === "licenses") return licensesSection();
  return panelSection();
}

function heading(icon, title, sub) {
  return `<h1 class="page">${ph(icon)}${esc(title)}</h1><p class="page-sub">${esc(sub)}</p>`;
}

/* ------------------------------ panel ------------------------------ */
function panelSection() {
  if (S.role === "skipped") {
    return heading("skip-forward", label("panel_title"), label("panel_subtitle")) + `
      <section class="card">
        <div class="setting-row">
          <div class="row-left">${ph("family")}<span class="label">${esc(label("row_change_role"))}</span></div>
          <span class="value">${esc(label("role_skipped"))}</span>
          <button class="btn outline" data-set="role">${esc(label("btn_change"))}</button>
        </div>
      </section>
      <div class="notice info">${esc(label("role_change_desc"))}</div>`;
  }

  let html = heading("house", label("panel_title"), label("panel_subtitle"));

  if (S.role === "parent") {
    html += `<section class="card">
      <h2>${ph("users-three")}${esc(label("parent_panel_intro_title"))}</h2>
      <p class="desc">${esc(label("parent_panel_intro_body"))}</p>
    </section>`;
    html += popupPositionCard();
  } else {
    html += `<div class="grid2">
      <section class="card">
        <h2>${ph("clock")}${esc(label("card_remaining_title"))}</h2>
        <div class="big-value">${esc(fmtMin(S.remaining))}</div>
        <div class="big-unit">${esc(label("hm_unit"))}</div>
        <button class="btn accent wide" id="btnAddTime">${ph("plus")}${esc(label("btn_add_time"))}</button>
        <button class="btn red wide" id="btnLockNow" style="margin-top:8px">${ph("lock")}${esc(label("btn_lock_pill"))}</button>
        <p class="desc">${esc(label("remaining_caption"))}</p>
      </section>
      <section class="card">
        <h2>${ph("calendar-blank")}${esc(label("card_limit_title"))}</h2>
        <p class="desc">${esc(label("limit_desc"))}</p>
        <div class="limit-box">${esc(fmtMin(S.limit))}</div>
        <div class="big-unit">${esc(label("hm_unit"))}</div>
        <button class="btn accent wide" id="btnWeekly">${esc(label("btn_change_limit"))}</button>
      </section>
    </div>`;
  }

  html += `<section class="card" style="padding:0 18px">
    <div class="setting-row">
      <div class="row-left">${ph("globe")}<span class="label">${esc(label("row_change_lang"))}</span></div>
      <select class="inline" id="langSel">${langOptions()}</select>
    </div>
    <div class="setting-row">
      <div class="row-left">${ph("lock")}<span class="label">${esc(label("row_change_pin"))}</span></div>
      <button class="btn outline" data-set="pin">${esc(label("btn_change_pin"))}</button>
    </div>
    ${S.role !== "parent" ? `<div class="setting-row">
      <div class="row-left">${ph("desktop")}<span class="label">${esc(label("row_change_device"))}</span></div>
      <span class="value">${esc(S.device_id || S.username || "-")}</span>
      <button class="btn outline" data-set="device">${esc(label("btn_change"))}</button>
    </div>` : ""}
    <div class="setting-row">
      <div class="row-left">${ph("users-three")}<span class="label">${esc(label("row_change_role"))}</span></div>
      <span class="value">${esc(roleLabel(S.role))}</span>
      <button class="btn outline" data-set="role">${esc(label("btn_change"))}</button>
    </div>
  </section>`;
  return html;
}

/* ------------------------------ pozycja popupow -------------------- */
function ppValue() {
  if (ppDraft) return ppDraft;
  return {
    fx: PP && Number.isFinite(Number(PP.fx)) ? Number(PP.fx) : 0.5,
    fy: PP && Number.isFinite(Number(PP.fy)) ? Number(PP.fy) : 0.9,
  };
}
function ppCoordsText(p) {
  return label("popup_position_coords", {
    x: Math.round(p.fx * 100),
    y: Math.round(p.fy * 100),
  });
}
function ppApplyPreview() {
  const stage = $("#ppStage"), pop = $("#ppPopup");
  if (!stage || !pop) return;
  const p = ppValue();
  const sw = Math.max(1, stage.clientWidth), sh = Math.max(1, stage.clientHeight);
  const w = Math.max(1, pop.offsetWidth), h = Math.max(1, pop.offsetHeight);
  const m = 4;
  const maxX = Math.max(m, sw - w - m), maxY = Math.max(m, sh - h - m);
  let x = p.fx * sw - w / 2, y = p.fy * sh - h / 2;
  x = Math.max(m, Math.min(maxX, x));
  y = Math.max(m, Math.min(maxY, y));
  pop.style.left = `${Math.round(x)}px`;
  pop.style.top = `${Math.round(y)}px`;
  const val = $("#ppVal");
  if (val) val.textContent = ppCoordsText(p);
}
function popupPositionCard() {
  return `<section class="card pp-card">
      <h2>${ph("app-window")}${esc(label("popup_position_title"))}</h2>
      <p class="desc">${esc(label("popup_position_desc"))}</p>
      <div class="pp-stage" id="ppStage">
        <div class="pp-hint">${ph("arrows-out-cardinal")}${esc(label("popup_position_hint"))}</div>
        <div class="pp-popup" id="ppPopup" role="slider" tabindex="0"
             aria-label="${esc(label("popup_position_title"))}">
          ${ph("timer")}<span>${esc(label("popup_position_preview"))}</span>
        </div>
      </div>
      <div class="pp-foot">
        <span class="muted small" id="ppVal"></span>
        <div class="pp-actions">
          <button class="btn outline" id="btnPpReset">${ph("arrow-counter-clockwise")}${esc(label("popup_position_reset"))}</button>
          <button class="btn accent" id="btnPpSave">${ph("floppy-disk")}${esc(label("popup_position_save"))}</button>
        </div>
      </div>
    </section>`;
}

function langOptions() {
  const langs = (T && T.languages) || { pl: "Polski" };
  return Object.keys(langs).map((code) =>
    `<option value="${esc(code)}"${S.lang === code ? " selected" : ""}>${esc(langs[code])}</option>`).join("");
}

/* ------------------------------ children --------------------------- */
function childrenSection() {
  const items = CH.children.map(childCard).join("");
  return `
    ${heading("baby", label("children_title"), label("children_subtitle"))}
    ${CH.configured ? "" : `<div class="notice warn">${esc(label("children_no_appwrite"))}</div>`}
    ${items || `<p class="muted small">${esc(label("children_empty"))}</p>`}
    <button class="tile-add" id="btnAddChild" style="margin-top:10px">${ph("plus")}${esc(label("children_add_tile"))}</button>
    <div style="display:flex;justify-content:space-between;align-items:center">
      <button class="btn outline" id="btnRefresh">${ph("arrow-clockwise")}${esc(label("child_refresh"))}</button>
      <button class="link-btn" id="btnMerge">${esc(label("children_convert"))}</button>
    </div>`;
}

function childCard(c) {
  const open = openCards.has(c.key) ? " open" : "";
  const lockBtn = c.locked
    ? `<button class="btn green-outline" data-act="unlock" data-key="${esc(c.key)}">${ph("lock-open")}${esc(label("child_unlock"))}</button>`
    : `<button class="btn red-outline" data-act="lock" data-key="${esc(c.key)}">${ph("lock")}${esc(label("child_lock"))}</button>`;
  const devs = (c.devices || []).length > 1
    ? `<div class="child-devices">${esc(label("children_devices"))}: ${(c.devices || []).map((d) =>
        esc(d.name || d.device_id || "")).join(", ")}</div>` : "";
  const stats = c.in_db !== false || c.remaining || c.limit
    ? `<div class="child-stats">
        <div class="stat"><div class="label">${esc(label("stat_remaining"))}</div><div class="value">${esc(fmtMin(c.remaining))}</div></div>
        <div class="stat"><div class="label">${esc(label("stat_limit"))}</div><div class="value">${esc(fmtMin(c.limit))}</div></div>
        <div class="stat"><div class="label">${esc(label("stat_used"))}</div><div class="value">${esc(fmtMin(c.used))}</div></div>
      </div>`
    : `<p class="child-note">${esc(label("children_local_only"))}</p>`;

  return `
    <div class="child${open}" data-key="${esc(c.key)}">
      <div class="child-head" data-toggle="${esc(c.key)}">
        <span class="name">${ph("baby")}${esc(c.name)}</span>
        <span class="id">${esc(c.device_id)}</span>
        <span class="chev">${ph("caret-down")}</span>
      </div>
      <div class="child-body">
        ${stats}
        ${devs}
        <div class="child-actions">
          <button class="btn green-outline" data-act="add" data-key="${esc(c.key)}">${ph("plus")}${esc(label("child_add_time"))}</button>
          <button class="btn red-outline" data-act="sub" data-key="${esc(c.key)}">${ph("x")}${esc(label("child_remove_time"))}</button>
          <button class="btn outline" data-act="weekly" data-key="${esc(c.key)}">${ph("calendar-blank")}${esc(label("child_set_limit"))}</button>
          ${lockBtn}
        </div>
        <div class="child-actions" style="margin-top:8px">
          <button class="btn outline" data-act="display_name" data-key="${esc(c.key)}">${ph("pencil-simple")}${esc(label("btn_change_display_name"))}</button>
          ${c.sid ? `<button class="btn outline" data-act="rename" data-key="${esc(c.key)}">${ph("pencil-simple")}${esc(label("btn_rename"))}</button>` : ""}
          <button class="btn red-outline" data-act="delete" data-key="${esc(c.key)}">${ph("x")}${esc(label("btn_delete_child"))}</button>
        </div>
      </div>
    </div>`;
}

/* ------------------------------ ciekawostki ------------------------ */
function factsSection() {
  const items = (FACTS.items || []).map((f) => {
    const scope = f.child_id
      ? (CH.children.find((c) => c.device_id === f.child_id || c.child_id === f.child_id) || {}).name || f.child_id
      : label("facts_scope_global");
    return `<div class="fact-row">
      <div class="fact-text">${esc(f.text)}
        <div class="fact-scope">${ph("baby")}${esc(scope)}</div>
      </div>
      <button class="fact-remove" data-fact="${esc(f.text)}" data-child="${esc(f.child_id)}" title="${esc(label("btn_delete_child"))}">${ph("x")}</button>
    </div>`;
  }).join("");

  return `
    ${heading("lightbulb", label("facts_title"), label("facts_subtitle"))}
    <section class="card" style="padding:0 18px">
      <div class="setting-row">
        <div class="row-left">${ph("lightbulb")}<span class="label">${esc(label("facts_enable"))}</span></div>
        <button class="switch ${FACTS.enabled ? "on" : ""}" data-toggle-fact="enabled"></button>
      </div>
      <div class="setting-row">
        <div class="row-left">${ph("sparkle")}<span class="label">${esc(label("facts_enable_default"))}</span></div>
        <button class="switch ${FACTS.default_enabled ? "on" : ""}" data-toggle-fact="default_enabled"></button>
      </div>
    </section>
    <h1 class="page" style="font-size:14px">${esc(label("facts_parent_title"))}</h1>
    <p class="page-sub">${esc(label("facts_parent_subtitle"))}</p>
    <section class="card">${items || `<p class="muted small">${esc(label("facts_parent_empty"))}</p>`}</section>
    <button class="btn outline" id="btnAddFact">${ph("plus")}${esc(label("facts_add_btn"))}</button>`;
}

/* ------------------------------ urządzenia ------------------------- */
function devicesSection() {
  const stateText = {
    ok: label("conn_mode_auto"),
    expiring: label("conn_expiring", { days: DEV.days_left }),
    expired: label("conn_expired"),
    paused: label("conn_paused"),
    renewal_failed: label("conn_renewal_failed"),
    not_configured: label("devices_no_appwrite"),
  }[DEV.state] || (DEV.configured ? "" : label("devices_no_appwrite"));

  return `
    ${heading("device-mobile", label("devices_title"), label("devices_subtitle"))}
    <section class="card">
      <div class="setting-row" style="border:0">
        <div class="row-left">${ph(DEV.configured ? "check-circle" : "warning")}
          <span class="label">${esc(DEV.configured ? label("onb_db_connected") : label("devices_no_appwrite"))}</span></div>
        <button class="btn accent" id="btnConnect">${esc(label("sbw_change_btn"))}</button>
      </div>
      ${DEV.project_url ? `<div class="child-note">${esc(DEV.project_url)}${DEV.project_id ? " · " + esc(DEV.project_id) : ""}</div>` : ""}
      ${stateText ? `<div class="notice ${DEV.state === "ok" ? "info" : "warn"}">${esc(stateText)}</div>` : ""}
      <p class="desc">${esc(label("devices_appwrite_note"))}</p>
    </section>`;
}

/* ------------------------------ licencje --------------------------- */
function licensesSection() {
  const deps = (LIC.dependencies || []).map((d) => `
    <div class="lic-row">
      <div>
        <div class="lic-name">${esc(d.name)}</div>
        <div class="lic-kind">${esc(d.license)}</div>
      </div>
      <button class="btn outline" data-url="${esc(d.url)}">${esc(label("licenses_view_license"))}</button>
    </div>`).join("");

  return `
    ${heading("scroll", label("licenses_title"), label("licenses_subtitle"))}
    <section class="card">
      <h2>${ph("check-circle")}Phosphor Icons - MIT License</h2>
      <p class="desc">${esc(label("licenses_phosphor_details"))}</p>
      <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap">
        <button class="btn outline" id="btnBundledLicense">${esc(label("licenses_view_bundled_license"))}</button>
        <button class="btn outline" data-url="https://phosphoricons.com/">${esc(label("licenses_view_project"))}</button>
      </div>
    </section>
    <section class="card">
      <h2>${ph("scroll")}${esc(label("licenses_dependencies_title"))}</h2>
      <p class="desc">${esc(label("licenses_dependencies_details"))}</p>
      ${deps}
    </section>
    ${LIC.sound && LIC.sound.title ? `<section class="card">
      <h2>${ph("bell-ringing")}${esc(LIC.sound.title)} - Mixkit</h2>
      <p class="desc">${esc(label("licenses_sound_details", { license: LIC.sound.license || "" }))}</p>
      <div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap">
        <button class="btn outline" data-url="${esc(LIC.sound.source_url || "")}">${esc(label("licenses_view_source"))}</button>
        <button class="btn outline" data-url="${esc(LIC.sound.license_url || "")}">${esc(label("licenses_view_license"))}</button>
      </div>
    </section>` : ""}`;
}

/* ------------------------------ bind ------------------------------- */
function bindPopupPosition() {
  const stage = $("#ppStage"), pop = $("#ppPopup");
  if (!stage || !pop) return;
  ppApplyPreview();

  let drag = null;
  const setDraftFromPx = (x, y, w, h) => {
    const sw = Math.max(1, stage.clientWidth), sh = Math.max(1, stage.clientHeight);
    const m = 4;
    const maxX = Math.max(m, sw - w - m), maxY = Math.max(m, sh - h - m);
    x = Math.max(m, Math.min(maxX, x));
    y = Math.max(m, Math.min(maxY, y));
    pop.style.left = `${Math.round(x)}px`;
    pop.style.top = `${Math.round(y)}px`;
    ppDraft = {
      fx: Math.max(0, Math.min(1, (x + w / 2) / sw)),
      fy: Math.max(0, Math.min(1, (y + h / 2) / sh)),
    };
    const val = $("#ppVal");
    if (val) val.textContent = ppCoordsText(ppDraft);
  };

  pop.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0) return;
    const sr = stage.getBoundingClientRect();
    const mr = pop.getBoundingClientRect();
    drag = {
      dx: ev.clientX - mr.left,
      dy: ev.clientY - mr.top,
      left: sr.left,
      top: sr.top,
      w: pop.offsetWidth,
      h: pop.offsetHeight,
    };
    ppDragging = true;
    pop.classList.add("dragging");
    try { pop.setPointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
    ev.preventDefault();
  });
  pop.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    setDraftFromPx(ev.clientX - drag.left - drag.dx,
                   ev.clientY - drag.top - drag.dy, drag.w, drag.h);
  });
  const endDrag = (ev) => {
    if (!drag) return;
    try { pop.releasePointerCapture(ev.pointerId); } catch (e) { /* ignore */ }
    drag = null;
    ppDragging = false;
    pop.classList.remove("dragging");
  };
  pop.addEventListener("pointerup", endDrag);
  pop.addEventListener("pointercancel", endDrag);
  pop.addEventListener("keydown", (ev) => {
    const step = 0.02;
    const mr = pop.getBoundingClientRect(), sr = stage.getBoundingClientRect();
    let dx = 0, dy = 0;
    if (ev.key === "ArrowLeft") dx = -step * Math.max(1, stage.clientWidth);
    else if (ev.key === "ArrowRight") dx = step * Math.max(1, stage.clientWidth);
    else if (ev.key === "ArrowUp") dy = -step * Math.max(1, stage.clientHeight);
    else if (ev.key === "ArrowDown") dy = step * Math.max(1, stage.clientHeight);
    else return;
    ev.preventDefault();
    setDraftFromPx(mr.left - sr.left + dx, mr.top - sr.top + dy,
                   pop.offsetWidth, pop.offsetHeight);
  });

  const save = $("#btnPpSave");
  if (save) save.addEventListener("click", async () => {
    try {
      const p = ppValue();
      const res = await invoke("panel.set_popup_position", { fx: p.fx, fy: p.fy });
      PP = { fx: Number(res.fx), fy: Number(res.fy) };
      ppDraft = null;
      ppApplyPreview();
      toast(label("popup_position_saved"), "ok");
    } catch (e) { toast(errText(e), "err"); }
  });
  const reset = $("#btnPpReset");
  if (reset) reset.addEventListener("click", async () => {
    try {
      const res = await invoke("panel.set_popup_position", {});
      PP = { fx: Number(res.fx), fy: Number(res.fy) };
      ppDraft = null;
      ppApplyPreview();
      toast(label("popup_position_reset_done"), "ok");
    } catch (e) { toast(errText(e), "err"); }
  });
}

function bindSection() {
  bindPopupPosition();
  const wizard = $("#btnWizard");
  if (wizard) wizard.addEventListener("click", () => window.jellyfish.openWindow("onboarding"));
  document.querySelectorAll("[data-toggle]").forEach((el) => {
    el.addEventListener("click", () => {
      const key = el.getAttribute("data-toggle");
      const card = el.closest(".child");
      if (openCards.has(key)) { openCards.delete(key); card.classList.remove("open"); }
      else { openCards.add(key); card.classList.add("open"); }
    });
  });

  document.querySelectorAll("[data-act]").forEach((el) => {
    el.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const key = el.getAttribute("data-key");
      const item = CH.children.find((c) => c.key === key);
      if (item) handleAction(el.getAttribute("data-act"), item);
    });
  });

  document.querySelectorAll("[data-set]").forEach((el) => {
    el.addEventListener("click", () => {
      const what = el.getAttribute("data-set");
      if (what === "pin") openPin();
      if (what === "device") openDevice();
      if (what === "role") openRole();
    });
  });

  const langSel = $("#langSel");
  if (langSel) langSel.addEventListener("change", async () => {
    await invoke("account.set_language", { lang: langSel.value });
    await refreshState(true);
    render();
    toast(label("ok_lang"), "ok");
  });

  const addTime = $("#btnAddTime");
  if (addTime) addTime.addEventListener("click", openSelfTime);
  const lockNow = $("#btnLockNow");
  if (lockNow) lockNow.addEventListener("click", async () => {
    try { await invoke("account.lock_now"); toast(label("ok"), "ok"); } catch (e) { toast(errText(e), "err"); }
  });
  const weekly = $("#btnWeekly");
  if (weekly) weekly.addEventListener("click", openSelfWeekly);
  const addChild = $("#btnAddChild");
  if (addChild) addChild.addEventListener("click", openAddChild);
  const merge = $("#btnMerge");
  if (merge) merge.addEventListener("click", openMerge);
  const refresh = $("#btnRefresh");
  if (refresh) refresh.addEventListener("click", async () => { await loadChildren(); render(); });

  document.querySelectorAll("[data-toggle-fact]").forEach((el) => {
    el.addEventListener("click", async () => {
      const which = el.getAttribute("data-toggle-fact");
      try {
        FACTS = which === "enabled"
          ? await invoke("facts.set_enabled", { value: !FACTS.enabled })
          : await invoke("facts.set_default", { value: !FACTS.default_enabled });
        render();
      } catch (e) { toast(errText(e), "err"); }
    });
  });
  document.querySelectorAll("[data-fact]").forEach((el) => {
    el.addEventListener("click", async () => {
      try {
        FACTS = await invoke("facts.remove", { text: el.getAttribute("data-fact"), child_id: el.getAttribute("data-child") });
        render();
      } catch (e) { toast(errText(e), "err"); }
    });
  });
  const addFact = $("#btnAddFact");
  if (addFact) addFact.addEventListener("click", openAddFact);

  const connect = $("#btnConnect");
  if (connect) connect.addEventListener("click", openConnect);
  const bundled = $("#btnBundledLicense");
  if (bundled) bundled.addEventListener("click", () => invoke("app.open_bundled_license"));
  document.querySelectorAll("[data-url]").forEach((el) => {
    el.addEventListener("click", () => invoke("app.open_url", { url: el.getAttribute("data-url") }));
  });
}

/* ------------------------------ actions ---------------------------- */
async function handleAction(act, item) {
  try {
    if (act === "add") return openMinutes(item, "add");
    if (act === "sub") return openMinutes(item, "sub");
    if (act === "lock") { await invoke("panel.lock", { device_id: item.device_id }); return reloadChildren(); }
    if (act === "unlock") { await invoke("panel.unlock", { device_id: item.device_id }); return reloadChildren(); }
    if (act === "weekly") return openWeekly(item);
    if (act === "delete") return openDelete(item);
    if (act === "rename") return openRename(item);
    if (act === "display_name") return openDisplayName(item);
  } catch (e) {
    toast(errText(e), "err");
  }
}

async function refreshNow() {
  await refreshState();
  if (S.role !== "skipped" && ["children", "facts", "devices"].includes(section)) {
    await loadChildren();
  }
  _autoSnap = _panelSnap();
  render();
}

async function reloadChildren() {
  await refreshNow();
}

async function loadFacts() {
  try { FACTS = await invoke("facts.state"); } catch (e) { /* ignore */ }
  if (section === "facts") render();
}
async function loadDevices() {
  try { DEV = await invoke("devices.status"); } catch (e) { DEV = {}; }
  if (section === "devices") render();
}
async function loadLicenses() {
  try { LIC = await invoke("app.licenses"); } catch (e) { LIC = { dependencies: [], sound: {} }; }
  if (section === "licenses") render();
}

/* ------------------------------ modale ----------------------------- */
function openMinutes(item, mode) {
  const isAdd = mode === "add";
  openModal(label(isAdd ? "child_add_time" : "child_remove_time"), `
    <div class="field"><label>${esc(label(isAdd ? "add_min_label" : "remove_min_label"))}</label>
      <input id="minVal" type="number" min="1" step="5" value="30"></div>`,
    label(isAdd ? "child_add_time" : "child_remove_time"), async () => {
      const n = Math.max(1, parseInt($("#minVal").value, 10) || 0);
      const ok = await invoke(isAdd ? "panel.add_minutes" : "panel.remove_minutes",
                              { device_id: item.device_id, minutes: n });
      if (ok === false) throw new Error("err_send_failed");
      await reloadChildren();
    });
}

function openSelfTime() {
  openModal(label("card_remaining_title"), `
    <div class="field"><label>${esc(label("add_min_label"))}</label>
      <input id="selfAdd" type="number" min="0" step="5" value="0"></div>
    <div class="field"><label>${esc(label("remove_min_label"))}</label>
      <input id="selfSub" type="number" min="0" step="5" value="0"></div>`,
    label("confirm"), async () => {
      const add = Math.max(0, parseInt($("#selfAdd").value, 10) || 0);
      const sub = Math.max(0, parseInt($("#selfSub").value, 10) || 0);
      if (add <= 0 && sub <= 0) throw new Error(label("err_positive"));
      // Najpierw odejmij, potem dodaj - zeby przy wpisaniu obu pol w
      // jednym kroku wynik byl zgodny z tym, co widac w polach.
      if (sub > 0) await invoke("account.remove_minutes", { minutes: sub });
      if (add > 0) await invoke("account.add_minutes", { minutes: add });
      await refreshNow();
    });
}

function weekFields(weekly) {
  return DAYS.map((d) => `
    <div class="field"><label>${esc(label("day_" + d))}</label>
      <input type="number" min="0" step="15" id="w_${d}" value="${esc(weekly && weekly[d] != null ? weekly[d] : 120)}"></div>`).join("");
}
function readWeek() {
  const out = {};
  DAYS.forEach((d) => { out[d] = Math.max(0, parseInt($("#w_" + d).value, 10) || 0); });
  return out;
}

function openSelfWeekly() {
  const weekly = S.weekly || {};
  openModal(label("popup_weekly_limits"), `
    <p class="desc">${esc(label("weekly_limits_desc"))}</p>
    <div class="week-grid">${weekFields(weekly)}</div>`, label("confirm"), async () => {
    await invoke("account.set_weekly", { limits: readWeek() });
    await refreshNow();
  });
}

function openWeekly(item) {
  const weekly = {};
  DAYS.forEach((d) => { weekly[d] = (item.weekly && item.weekly[d] != null) ? item.weekly[d] : (item.limit || 120); });
  openModal(label("popup_weekly_limits"), `
    <p class="desc">${esc(label("weekly_limits_desc"))}</p>
    <div class="week-grid">${weekFields(weekly)}</div>`, label("child_set_limit"), async () => {
    await invoke("panel.set_weekly", { device_id: item.device_id, limits: readWeek() });
    await reloadChildren();
  });
}

function openPin() {
  const has = !!S.has_pin;
  openModal(label("popup_change_pin"), `
    ${has ? `<div class="field"><label>${esc(label("old_pin"))}</label>
      <input id="pin0" type="password" inputmode="numeric" maxlength="4"></div>`
      : `<p class="muted small" style="margin:0 0 8px">${esc(label("pin_not_set_hint"))}</p>`}
    <div class="field"><label>${esc(label("new_pin"))}</label>
      <input id="pin1" type="password" inputmode="numeric" maxlength="4"></div>
    <div class="field"><label>${esc(label("repeat_pin"))}</label>
      <input id="pin2" type="password" inputmode="numeric" maxlength="4"></div>`,
    label("btn_change_pin"), async () => {
      const a = $("#pin1").value.trim(), b = $("#pin2").value.trim();
      if (has) {
        const res = await invoke("app.verify_pin", { pin: $("#pin0").value.trim() });
        if (!res.ok) throw new Error("err_old_pin");
      }
      if (a !== b) throw new Error("err_pin_mismatch");
      if (!/^\d{4}$/.test(a)) throw new Error("err_pin_digits");
      await invoke("account.set_pin", { pin: a });
      await refreshState();
      toast(label("ok_pin_changed"), "ok");
    });
}

function openDevice() {
  openModal(label("popup_change_device"), `
    <div class="field"><label>${esc(label("device_name_field"))}</label>
      <input id="devName" type="text" value="${esc(S.device_id || S.username || "")}"></div>`,
    label("btn_change"), async () => {
      const name = $("#devName").value.trim();
      if (!name) throw new Error("err_device_empty");
      if (name.includes(" ")) throw new Error("err_device_space");
      S = await invoke("account.set_device_id", { device_id: name });
      render();
      toast(label("ok_child_renamed"), "ok");
    });
}

function openRole() {
  let chosen = S.role || "child";
  const body = `
    <p class="desc">${esc(label("role_change_desc"))}</p>
    <div class="roles">
      <div class="role-option" data-role="parent">${ph("users-three")}${esc(label("role_parent"))}</div>
      <div class="role-option" data-role="child">${ph("baby")}${esc(label("role_child"))}</div>
      <div class="role-option" data-role="skipped">${ph("skip-forward")}${esc(label("role_skipped"))}</div>
    </div>
    <div id="roleWarn" class="notice err hidden">${esc(label("child_cannot_be_admin"))}</div>
    <div class="field hidden" id="devField"><label>${esc(label("device_name_field"))}</label>
      <input id="roleDev" type="text" value="${esc(S.device_id || S.username || "")}"></div>
    <p class="muted small">${esc(label("role_change_restart_notice"))}</p>`;

  const bodyEl = openModal(label("popup_change_role"), body, label("confirm"), async () => {
    const el = $("#roleDev");
    const deviceId = chosen === "child" ? (el ? el.value.trim() : "") : "";
    if (chosen === "child" && !deviceId) throw new Error("err_device_empty");
    S = await invoke("account.set_role", { role: chosen, device_id: deviceId });
    await refreshState();
    if (S.role !== "skipped") await loadChildren();
    if (S.role === "parent") await loadPopupPosition();
    if (S.role === "skipped" && section !== "panel") section = "panel";
    render();
    toast(label("ok"), "ok");
  });

  const opts = bodyEl.querySelectorAll(".role-option");
  const devField = bodyEl.querySelector("#devField");
  const sync = () => {
    opts.forEach((o) => o.classList.toggle("selected", o.getAttribute("data-role") === chosen));
    if (devField) devField.classList.toggle("hidden", chosen !== "child");
  };
  opts.forEach((o) => o.addEventListener("click", () => { chosen = o.getAttribute("data-role"); sync(); }));
  sync();
}

function openDelete(item) {
  openModal(label("delete_child_title"), `
    <p class="small">${esc(label("delete_child_confirm", { name: item.name }))}</p>
    <p class="muted small">${esc(item.name)} · ${esc(item.device_id)}</p>`,
    label("btn_delete_child"), async () => {
      await invoke("panel.delete_child", { device_id: item.device_id });
      await reloadChildren();
    });
}

function openAddChild() {
  if (!CH.configured) { toast(label("children_no_appwrite"), "err"); return; }
  openModal(label("children_new_child"), `
    <div class="field"><label>${esc(label("children_name"))}</label>
      <input id="newChildName" type="text" autofocus></div>`,
    label("children_add_tile"), async () => {
      const name = $("#newChildName").value.trim();
      if (!name) throw new Error("err_positive");
      await invoke("panel.create_child", { name });
      await reloadChildren();
    });
}

function openMerge() {
  const list = CH.children.map((c) => `
    <label><input type="checkbox" value="${esc(c.child_id || c.key)}"> ${esc(c.name)}
      <span class="muted small">(${esc(c.device_id)})</span></label>`).join("");
  openModal(label("children_convert"), `
    <p class="desc">${esc(label("children_convert_hint"))}</p>
    <div class="check-list">${list || `<span class="muted small">${esc(label("children_empty"))}</span>`}</div>
    <div class="field"><label>${esc(label("children_name"))}</label><input id="mergeName" type="text"></div>`,
    label("children_convert_ok"), async () => {
      const ids = Array.from(document.querySelectorAll("#modalBody input[type=checkbox]:checked")).map((i) => i.value);
      if (ids.length < 2) throw new Error("children_convert_err");
      await invoke("panel.merge_children", { child_ids: ids, name: $("#mergeName").value.trim() });
      await reloadChildren();
    });
}

function openRename(item) {
  openModal(label("rename_child_title"), `
    <div class="field"><label>${esc(label("rename_child_label"))}</label>
      <input id="renId" type="text" value="${esc(item.device_id)}"></div>`,
    label("btn_rename"), async () => {
      const val = $("#renId").value.trim();
      if (!val) throw new Error("err_device_empty");
      if (val.includes(" ")) throw new Error("err_device_space");
      await invoke("panel.rename_child", { device_id: item.device_id, new_id: val, sid: item.sid || "" });
      openCards.delete(item.key);
      await reloadChildren();
      toast(label("ok_child_renamed"), "ok");
    });
}

function openDisplayName(item) {
  openModal(label("display_name_title"), `
    <div class="field"><label>${esc(label("display_name_label"))}</label>
      <input id="dispName" type="text" value="${esc(item.name)}"></div>`,
    label("btn_change_display_name"), async () => {
      const name = $("#dispName").value.trim();
      if (!name) throw new Error("err_positive");
      await invoke("panel.set_display_name", { device_id: item.device_id, name });
      await reloadChildren();
    });
}

function openAddFact() {
  const options = [`<option value="">${esc(label("facts_scope_global"))}</option>`]
    .concat(CH.children.filter((c) => c.device_id).map((c) =>
      `<option value="${esc(c.device_id)}">${esc(c.name)}</option>`)).join("");
  openModal(label("facts_add_btn"), `
    <div class="field"><label>${esc(label("facts_scope_label"))}</label>
      <select id="factScope">${options}</select></div>
    <div class="field"><label>${esc(label("facts_add_label"))}</label>
      <textarea id="factText"></textarea></div>`,
    label("facts_add_btn"), async () => {
      const text = $("#factText").value.trim();
      if (!text) throw new Error("err_positive");
      FACTS = await invoke("facts.add", { text, child_id: $("#factScope").value });
      render();
    });
}

/* ------------------------------ Appwrite connect ------------------- */
function openConnect() {
  let polling = null;
  const body = openModal(label("sbw_title"), `
    <p class="desc">${esc(label("sbw_sub"))}</p>
    <div id="connStatus" class="notice info">${esc(label("sbw_status_working"))}</div>
    <div id="connError" class="notice err hidden"></div>
    <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap">
      <button class="btn accent" id="btnOauth">${esc(label("sbw_connect_btn"))}</button>
      <button class="btn outline" id="btnManual">${esc(label("sbw_manual_toggle"))}</button>
    </div>
    <div id="manualBox" class="hidden" style="margin-top:10px">
      <div class="field"><label>${esc(label("sbw_field_url"))}</label><input id="awUrl" placeholder="https://cloud.appwrite.io/v1"></div>
      <div class="field"><label>${esc(label("sbw_field_project_id"))}</label><input id="awPid"></div>
      <div class="field"><label>${esc(label("sbw_field_email"))}</label><input id="awEmail" type="email"></div>
      <div class="field"><label>${esc(label("sbw_field_password"))}</label><input id="awPass" type="password"></div>
      <button class="btn accent wide" id="btnManualSave">${esc(label("sbw_manual_save_btn"))}</button>
    </div>`,
    label("close"), async () => {
      if (polling) clearInterval(polling);
      await invoke("appwrite.connect_cancel");
    });

  const statusEl = body.querySelector("#connStatus");
  const errEl = body.querySelector("#connError");
  const setStatus = (txt) => { statusEl.textContent = txt; statusEl.classList.remove("hidden"); };

  function startPolling() {
    if (polling) clearInterval(polling);
    polling = setInterval(async () => {
      try {
        const st = await invoke("appwrite.connect_status");
        if (st.status === "done") {
          clearInterval(polling);
          polling = null;
          setStatus(label("sbw_status_done"));
          await loadDevices();
          await refreshState();
          render();
          setTimeout(closeModal, 1200);
        } else if (st.status === "error") {
          clearInterval(polling);
          polling = null;
          errEl.textContent = st.error || label("sbw_err_generic");
          errEl.classList.remove("hidden");
        } else if (st.status) {
          setStatus(label("sbw_status_" + st.status) !== "sbw_status_" + st.status
            ? label("sbw_status_" + st.status) : label("sbw_status_working"));
        }
      } catch (e) { /* ignore */ }
    }, 1200);
  }

  body.querySelector("#btnOauth").addEventListener("click", async () => {
    errEl.classList.add("hidden");
    setStatus(label("sbw_status_opening"));
    try {
      await invoke("appwrite.connect", {});
      startPolling();
    } catch (e) {
      errEl.textContent = errText(e);
      errEl.classList.remove("hidden");
    }
  });
  body.querySelector("#btnManual").addEventListener("click", () => {
    body.querySelector("#manualBox").classList.toggle("hidden");
  });
  body.querySelector("#btnManualSave").addEventListener("click", async () => {
    const url = body.querySelector("#awUrl").value.trim();
    const pid = body.querySelector("#awPid").value.trim();
    const email = body.querySelector("#awEmail").value.trim();
    const pass = body.querySelector("#awPass").value;
    if (!url || !pid || !email || !pass) {
      errEl.textContent = label("sbw_manual_incomplete");
      errEl.classList.remove("hidden");
      return;
    }
    errEl.classList.add("hidden");
    setStatus(label("saving"));
    try {
      await invoke("appwrite.connect_manual", { project_url: url, project_id: pid, email, password: pass });
      startPolling();
    } catch (e) {
      errEl.textContent = errText(e);
      errEl.classList.remove("hidden");
    }
  });
}

/* ------------------------------ modal wiring ----------------------- */
$("#modalCancel").addEventListener("click", closeModal);
// Tlo zamyka modal tylko wtedy, gdy i wcisniecie, i puszczenie myszy bylo
// na tle. Inaczej zaznaczanie tekstu w polu (przeciagniecie poza okienko)
// konczylo sie "kliknieciem" w tlo i zamykalo prompt.
let modalBackdropDown = false;
$("#modal").addEventListener("pointerdown", (e) => {
  modalBackdropDown = e.target.id === "modal";
});
$("#modal").addEventListener("click", (e) => {
  const onBackdrop = e.target.id === "modal" && modalBackdropDown;
  modalBackdropDown = false;
  if (onBackdrop) closeModal();
});
$("#modalOk").addEventListener("click", async () => {
  if (!modalHandler) return;
  const btn = $("#modalOk");
  const box = $("#modalBody .modal-err");
  if (box) box.remove();
  btn.disabled = true;
  try {
    const keep = await modalHandler();
    if (keep !== false) closeModal();
  } catch (e) {
    modalError(errText(e));
  } finally {
    btn.disabled = false;
  }
});

/* ------------------------------ auto-refresh ----------------------- */
// Panel odświeża się sam, gdy zmienią się dane (np. rodzic doda czas na
// innym urządzeniu albo zmieni rolę/dzieci w Appwrite). Porównujemy
// migawki stanu i przerysowujemy tylko przy realnej zmianie, zachowując
// pozycję przewinięcia. Gdy otwarte jest modalne okno albo użytkownik
// pisze w polu, pomijamy odświeżenie, żeby nie przerwać mu edycji.
let _autoTimer = null;
let _autoBusy = false;
let _autoSnap = "";

// Migawka liczona na wartosciach POKAZYWANYCH w UI (fmtMin zaokragla do
// pelnych minut). Dzieki temu licznik zmieniajacy sie co sekunde nie
// przerysowuje calej strony, a panel odswieza sie dopiero, gdy naprawde
// widac inna wartosc.
function _panelSnap() {
  const s = {
    sid: S.sid, username: S.username, role: S.role, lang: S.lang,
    display_name: S.display_name, device_id: S.device_id, child_id: S.child_id,
    configured: S.configured, is_parent: S.is_parent, has_pin: S.has_pin, dark: S.dark,
    remaining: fmtMin(S.remaining), limit: fmtMin(S.limit), used: fmtMin(S.used),
    weekly: S.weekly || {},
  };
  const children = (CH.children || []).map((c) => ({
    ...c,
    remaining: fmtMin(c.remaining), limit: fmtMin(c.limit), used: fmtMin(c.used),
  }));
  return JSON.stringify({ S: s, configured: CH.configured, children });
}

function _autoPaused() {
  if (ppDragging) return true;
  const modal = $("#modal");
  if (modal && !modal.classList.contains("hidden")) return true;
  const el = document.activeElement;
  if (el && ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)) return true;
  return false;
}

async function _autoTick() {
  if (_autoBusy || !authed || _autoPaused()) return;
  _autoBusy = true;
  try {
    await refreshState();
    const usesChildren = S.role !== "skipped" &&
      ["children", "facts", "devices"].includes(section);
    if (usesChildren) {
      await loadChildren();
    }
    const snap = _panelSnap();
    if (_autoSnap === "") { _autoSnap = snap; return; }
    if (snap === _autoSnap) return;
    _autoSnap = snap;
    const sc = $("#scroll");
    const top = sc ? sc.scrollTop : 0;
    render();
    const sc2 = $("#scroll");
    if (sc2) sc2.scrollTop = top;
  } catch (e) {
    // chwilowy błąd (np. backend zajęty) - próbujemy przy następnym takcie
  } finally {
    _autoBusy = false;
  }
}

function startAutoRefresh(ms) {
  if (_autoTimer) return;
  _autoTimer = setInterval(_autoTick, ms || 1000);
}

/* ------------------------------ start ------------------------------ */
async function boot() {
  try {
    await refreshState(true);
    if (S.role === "skipped") {
      authed = true;
      render();
      startAutoRefresh(1000);
      return;
    }
    await loadChildren();
    if (S.role === "parent") await loadPopupPosition();
    renderPin();
    startAutoRefresh(1000);
  } catch (e) {
    $("#app").innerHTML = `<div class="notice err" style="margin:24px">${esc(errText(e))}</div>`;
  }
}

boot();
