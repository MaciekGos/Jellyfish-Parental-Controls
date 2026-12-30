/* Konfigurator JellyfishPC - 4 kroki jak w Tkinterze:
   1. język, 2. Appwrite, 3. konta Windows, 4. PIN rodzica. */

const $ = (s) => document.querySelector(s);
let T = {};
let ST = { users: [], configured: false, has_pin: false, languages: { pl: "Polski" }, children: [] };
let step = 1;
let lang = "pl";
let rows = {};          // sid -> {role, device_id}
let requiresPin = false;
let wizardPoll = null;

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
function invoke(method, params) { return window.jellyfish.invoke(method, params || {}); }
function label(key, vars) {
  let s = (T && T[key]) || key;
  if (vars) Object.keys(vars).forEach((k) => { s = s.split(`{${k}}`).join(vars[k]); });
  return s;
}

async function refreshStrings() {
  T = await invoke("app.strings");
}
function setTheme() {
  document.body.dataset.theme = "light";
}

/* ------------------------------ shell ------------------------------ */
function header() {
  const dots = [1, 2, 3, 4].map((i) => {
    const cls = i < step ? "done" : i === step ? "current" : "";
    return `<div class="wiz-dot ${cls}">${i < step ? ph("check", "bold") : i}</div>`;
  }).join("");
  return `
    <div class="wiz-head">
      <img class="logo-img" src="../assets/logo.png" alt="Jellyfish">
      <div>
        <div class="wiz-title">${esc(label("app_name"))}</div>
        <div class="wiz-sub">${esc(label("onboarding_role_sub"))}</div>
      </div>
      <button class="btn wiz-exit" id="btnExit">${esc(label("onboarding_exit"))}</button>
    </div>
    <div class="wiz-progress">
      ${dots}
      <div class="wiz-bar"><div style="width:${(step - 1) * 25 + 20}%"></div></div>
    </div>`;
}

function render() {
  const body = step === 1 ? stepLanguage()
    : step === 2 ? stepAppwrite()
    : step === 3 ? stepAccounts()
    : stepPin();
  $("#app").innerHTML = header() + body.html;
  if (body.bind) body.bind();
  $("#btnExit").addEventListener("click", async () => {
    if (wizardPoll) clearInterval(wizardPoll);
    await invoke("appwrite.connect_cancel");
    window.jellyfish.closeWindow();
  });
}

/* ------------------------------ krok 1 ----------------------------- */
function stepLanguage() {
  const langs = ST.languages || { pl: "Polski" };
  const tiles = Object.keys(langs).map((code) => `
    <div class="lang-tile ${lang === code ? "selected" : ""}" data-lang="${esc(code)}">
      <span>${esc(langs[code])}</span>
      ${lang === code ? ph("check", "bold") : ""}
    </div>`).join("");
  return {
    html: `
      <div class="wiz-body">
        <h1 class="wiz-h1">${esc(label("lang_title"))}</h1>
        <p class="wiz-p">${esc(label("lang_welcome"))} Jellyfish PC</p>
        <div class="lang-grid">${tiles}</div>
      </div>
      <div class="wiz-foot">
        <div class="grow"></div>
        <button class="btn accent" id="btnNext">${esc(label("lang_btn"))}</button>
      </div>`,
    bind() {
      document.querySelectorAll("[data-lang]").forEach((el) => {
        el.addEventListener("click", async () => {
          lang = el.getAttribute("data-lang");
          await invoke("onboarding.set_language", { lang });
          await refreshStrings();
          render();
        });
      });
      $("#btnNext").addEventListener("click", async () => {
        await invoke("onboarding.set_language", { lang });
        await refreshStrings();
        step = 2;
        render();
      });
    },
  };
}

/* ------------------------------ krok 2 ----------------------------- */
function stepAppwrite() {
  const connected = ST.configured;
  return {
    html: `
      <div class="wiz-body">
        <h1 class="wiz-h1">${esc(label("sbw_title"))}</h1>
        <p class="wiz-p">${esc(label("sbw_sub"))}</p>
        <div class="notice ${connected ? "ok" : "warn"}">
          ${ph(connected ? "check-circle" : "warning")}
          ${esc(connected ? label("onb_db_connected") : label("devices_no_appwrite"))}
        </div>
        <div id="awStatus" class="notice info hidden"></div>
        <div id="awError" class="notice err hidden"></div>

        <div class="card" style="margin-top:14px">
          <h2>${ph("cloud")}${esc(label("sbw_current_conn"))}</h2>
          <div class="setting-row" style="border:0;padding-bottom:0">
            <div class="row-left">${ph("database")}<span class="label">${esc(label("sbw_connect_btn"))}</span></div>
            <button class="btn accent" id="btnOauth">${esc(label("sbw_connect_btn"))}</button>
          </div>
          <div class="setting-row" style="border:0;padding-top:8px">
            <div class="row-left">${ph("keyboard")}<span class="label">${esc(label("sbw_manual_toggle"))}</span></div>
            <button class="btn outline" id="btnManual">${esc(label("sbw_manual_toggle"))}</button>
          </div>
          <div id="manualBox" class="hidden">
            <div class="field"><label>${esc(label("sbw_field_url"))}</label><input id="awUrl" placeholder="https://cloud.appwrite.io/v1"></div>
            <div class="field"><label>${esc(label("sbw_field_project_id"))}</label><input id="awPid"></div>
            <div class="field"><label>${esc(label("sbw_field_email"))}</label><input id="awEmail" type="email"></div>
            <div class="field"><label>${esc(label("sbw_field_password"))}</label><input id="awPass" type="password"></div>
            <button class="btn accent wide" id="btnManualSave">${esc(label("sbw_manual_save_btn"))}</button>
          </div>
        </div>
      </div>
      <div class="wiz-foot">
        <button class="btn" id="btnBack">${esc(label("cancel"))}</button>
        <div class="grow"></div>
        <button class="btn" id="btnSkip">${esc(label("sbw_skip_btn"))}</button>
        <button class="btn accent" id="btnNext">${esc(label("confirm"))}</button>
      </div>`,
    bind() {
      const st = $("#awStatus"), er = $("#awError");
      const setStatus = (txt) => { st.textContent = txt; st.classList.remove("hidden"); };
      const setError = (txt) => { er.textContent = txt; er.classList.remove("hidden"); };

      function startPolling() {
        if (wizardPoll) clearInterval(wizardPoll);
        wizardPoll = setInterval(async () => {
          try {
            const s = await invoke("appwrite.connect_status");
            if (s.status === "done") {
              clearInterval(wizardPoll); wizardPoll = null;
              ST.configured = true;
              setStatus(label("sbw_status_done"));
              render();
            } else if (s.status === "error") {
              clearInterval(wizardPoll); wizardPoll = null;
              setError(s.error || label("sbw_err_generic"));
            } else if (s.status) {
              setStatus(label("sbw_status_" + s.status) !== "sbw_status_" + s.status
                ? label("sbw_status_" + s.status) : label("sbw_status_working"));
            }
          } catch (e) { /* ignore */ }
        }, 1200);
      }

      $("#btnOauth").addEventListener("click", async () => {
        er.classList.add("hidden");
        setStatus(label("sbw_status_opening"));
        try { await invoke("appwrite.connect", {}); startPolling(); }
        catch (e) { setError(e.message || String(e)); }
      });
      $("#btnManual").addEventListener("click", () => $("#manualBox").classList.toggle("hidden"));
      $("#btnManualSave").addEventListener("click", async () => {
        const url = $("#awUrl").value.trim(), pid = $("#awPid").value.trim();
        const email = $("#awEmail").value.trim(), pass = $("#awPass").value;
        if (!url || !pid || !email || !pass) { setError(label("sbw_manual_incomplete")); return; }
        er.classList.add("hidden");
        setStatus(label("saving"));
        try {
          await invoke("appwrite.connect_manual", { project_url: url, project_id: pid, email, password: pass });
          startPolling();
        } catch (e) { setError(e.message || String(e)); }
      });
      $("#btnBack").addEventListener("click", () => { step = 1; render(); });
      $("#btnSkip").addEventListener("click", () => { step = 3; render(); });
      $("#btnNext").addEventListener("click", async () => {
        if (wizardPoll) { clearInterval(wizardPoll); wizardPoll = null; }
        ST.configured = await invoke("appwrite.is_configured").catch(() => ST.configured);
        step = 3;
        render();
      });
    },
  };
}

/* ------------------------------ krok 3 ----------------------------- */
function stepAccounts() {
  rows = {};
  (ST.users || []).forEach((u) => {
    const role = u.role === "parent" || u.role === "child" || u.role === "skipped" ? u.role : "";
    rows[u.sid] = { role, device_id: u.device_id || u.username || "", admin_ack: false };
  });

  const list = (ST.users || []).map((u) => `
    <div class="acct-row" data-sid="${esc(u.sid)}">
      <div class="acct-top">
        ${ph(u.current ? "user-check" : "user")}
        <span class="acct-name">${esc(u.username)}</span>
        <div class="acct-badges">
          ${u.current ? `<span class="badge">${esc(label("this_is_you"))}</span>` : ""}
          ${u.admin ? `<span class="badge admin">${esc(label("is_admin_badge"))}</span>` : ""}
        </div>
      </div>
      <div class="role-pills">
        <button class="role-pill role-parent" data-role="parent">${ph("users-three")}${esc(label("role_parent"))}</button>
        <button class="role-pill role-child" data-role="child">${ph("baby")}${esc(label("role_child"))}</button>
        <button class="role-pill role-skip" data-role="skipped">${ph("skip-forward")}${esc(label("role_skipped"))}</button>
      </div>
      <div class="acct-device hidden">
        <div class="field"><label>${esc(label("device_name_field"))}</label>
          <input type="text" value="${esc(u.device_id || u.username || "")}"></div>
      </div>
      ${u.admin ? `<div class="notice warn small" style="margin-top:8px">${esc(label("child_cannot_be_admin"))}</div>
        <label class="small" style="display:flex;gap:8px;align-items:flex-start;margin-top:6px">
          <input type="checkbox" class="admin-ack" data-sid="${esc(u.sid)}">
          <span>${esc(label("child_is_admin_ack"))}</span>
        </label>` : ""}
    </div>`).join("");

  function syncRow(el, sid) {
    const st = rows[sid];
    el.querySelectorAll(".role-pill").forEach((b) => {
      b.classList.toggle("selected", b.getAttribute("data-role") === st.role);
    });
    el.querySelector(".acct-device").classList.toggle("hidden", st.role !== "child");
  }

  return {
    html: `
      <div class="wiz-body">
        <h1 class="wiz-h1">${esc(label("onboarding_accounts_title"))}</h1>
        <p class="wiz-p">${esc(label("onboarding_accounts_sub"))}</p>
        <div class="notice ${ST.configured ? "info" : "warn"}">
          ${ph(ST.configured ? "check-circle" : "warning")}
          ${esc(ST.configured ? label("onb_db_connected") : label("devices_no_appwrite"))}
        </div>
        <div style="margin-top:14px">
          ${list || `<p class="muted small">${esc(label("no_accounts_found"))}</p>`}
        </div>
        <div id="acctErr" class="notice err hidden"></div>
      </div>
      <div class="wiz-foot">
        <button class="btn" id="btnBack">${esc(label("cancel"))}</button>
        <div class="grow"></div>
        <button class="btn accent" id="btnNext">${esc(label("confirm"))}</button>
      </div>`,
    bind() {
      document.querySelectorAll(".acct-row").forEach((el) => {
        const sid = el.getAttribute("data-sid");
        syncRow(el, sid);
        el.querySelectorAll(".role-pill").forEach((btn) => {
          btn.addEventListener("click", () => {
            if (btn.disabled) return;
            rows[sid].role = btn.getAttribute("data-role");
            syncRow(el, sid);
          });
        });
        const input = el.querySelector(".acct-device input");
        if (input) input.addEventListener("input", () => { rows[sid].device_id = input.value; });
        const ack = el.querySelector(".admin-ack");
        if (ack) ack.addEventListener("change", () => { rows[sid].admin_ack = !!ack.checked; });
      });

      $("#btnBack").addEventListener("click", () => { step = 2; render(); });
      $("#btnNext").addEventListener("click", async () => {
        const err = $("#acctErr");
        err.classList.add("hidden");
        const assignments = [];
        for (const u of ST.users || []) {
          const st = rows[u.sid] || {};
          if (!st.role) {
            err.textContent = label("role_change_desc");
            err.classList.remove("hidden");
            return;
          }
          if (st.role === "child") {
            if (u.admin && !st.admin_ack) {
              err.textContent = label("err_child_is_admin", { u: u.username });
              err.classList.remove("hidden");
              return;
            }
            const did = (st.device_id || "").trim();
            if (!did) { err.textContent = label("err_device_empty"); err.classList.remove("hidden"); return; }
            if (did.includes(" ")) { err.textContent = label("err_device_space"); err.classList.remove("hidden"); return; }
            assignments.push({ sid: u.sid, username: u.username, role: "child", device_id: did });
          } else {
            assignments.push({ sid: u.sid, username: u.username, role: st.role, device_id: "" });
          }
        }
        try {
          const res = await invoke("onboarding.apply", { assignments });
          requiresPin = !!res.requires_pin;
          step = 4;
          render();
        } catch (e) {
          err.textContent = e.message || String(e);
          err.classList.remove("hidden");
        }
      });
    },
  };
}

/* ------------------------------ krok 4 ----------------------------- */
function stepPin() {
  return {
    html: `
      <div class="wiz-body">
        <h1 class="wiz-h1">${esc(label("pin_section"))}</h1>
        <p class="wiz-p">${esc(label("new_pin"))}</p>
        <div class="card" style="max-width:420px">
          <div class="field"><label>${esc(label("new_pin"))}</label>
            <input id="pin1" type="password" inputmode="numeric" maxlength="4" autofocus></div>
          <div class="field"><label>${esc(label("repeat_pin"))}</label>
            <input id="pin2" type="password" inputmode="numeric" maxlength="4"></div>
        </div>
        <div id="pinErr" class="notice err hidden"></div>
        ${requiresPin ? `<div class="notice warn">${esc(label("pin_required_note"))}</div>` : ""}
      </div>
      <div class="wiz-foot">
        ${requiresPin ? "" : `<button class="btn" id="btnSkipPin">${esc(label("skip_pin_btn"))}</button>`}
        <div class="grow"></div>
        <button class="btn accent" id="btnFinish">${esc(label("confirm"))}</button>
      </div>`,
    bind() {
      const err = $("#pinErr");
      const fail = (msg) => { err.textContent = msg; err.classList.remove("hidden"); };
      $("#btnFinish").addEventListener("click", async () => {
        const a = $("#pin1").value.trim(), b = $("#pin2").value.trim();
        if (!/^\d{4}$/.test(a)) return fail(label("err_pin_digits"));
        if (a !== b) return fail(label("err_pin_mismatch"));
        try { await invoke("onboarding.set_pin", { pin: a }); await finish(); }
        catch (e) { fail(e.message || String(e)); }
      });
      const skip = $("#btnSkipPin");
      if (skip) skip.addEventListener("click", async () => { try { await finish(); } catch (e) { fail(e.message || String(e)); } });
    },
  };
}

async function finish() {
  if (wizardPoll) clearInterval(wizardPoll);
  // Zapisuje flagę ukończenia konfiguracji - bez tego aplikacja przy
  // każdym starcie uznawała kreator za niezakończony i otwierała go ponownie.
  await invoke("onboarding.finish");
  $("#app").innerHTML = `
    <div class="wiz-body" style="display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center">
      <img class="logo-img" src="../assets/logo.png" style="width:64px;height:64px" alt="">
      <h1 class="wiz-h1" style="margin-top:14px">${esc(label("onboarding_role_title"))}</h1>
      <p class="wiz-p">${esc(label("onboarding_accounts_sub"))}</p>
      <div class="notice ok" style="max-width:420px">${esc(label("saving"))}</div>
    </div>`;
  setTimeout(() => window.jellyfish.closeWindow(), 1200);
}

/* ------------------------------ start ------------------------------ */
async function boot() {
  setTheme();
  await refreshStrings();
  try { ST = await invoke("onboarding.state"); } catch (e) { /* keep defaults */ }
  lang = ST.lang || "pl";
  if (lang) await invoke("onboarding.set_language", { lang });
  await refreshStrings();
  render();
}

boot();
