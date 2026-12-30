/* Ekran blokady - logika (przeniesiona z inline <script>, bo CSP script-src 'self'
   blokował cały skrypt i ekran nie reagował na show/PIN/logo). */

const $ = (s) => document.querySelector(s);
const pinEl = $("#pin");
const minsEl = $("#mins");
const msgEl = $("#msg");
const msg2 = $("#msg2");
let facts = [];
let payload = {};

function phInto(el, name) {
  const cp = window.PH && window.PH[name];
  if (cp != null) el.textContent = String.fromCodePoint(cp);
  el.className = "ph";
}
phInto($("#pwShutdown"), "power");
phInto($("#pwRestart"), "arrow-counter-clockwise");
phInto($("#pwSleep"), "moon");
phInto($("#pwCancel"), "x");

function reset() {
  $("#phase1").classList.remove("hidden");
  $("#phase2").classList.add("hidden");
  msgEl.textContent = "";
  msg2.textContent = "";
  pinEl.value = "";
  pinEl.disabled = false;
  minsEl.value = "30";
  $("#factBubble").classList.add("hidden");
  $("#powerMenu").classList.add("hidden");
  setTimeout(() => pinEl.focus(), 60);
}

window.jellyfish.onLockShow((p) => {
  payload = p || {};
  facts = payload.facts || [];
  reset();
  const manual = !!payload.manual;
  const s = payload.strings || {};
  $("#lockTitle").textContent = manual
    ? (s.manual_title || s.title || "Zablokowano komputer")
    : (s.title || "Czas się skończył");
  $("#lockSub").textContent = manual
    ? (s.manual_subtitle || "Blokada ręczna - wpisz PIN rodzica")
    : (s.subtitle || "Wpisz PIN rodzica, aby odblokować");
  $("#cardTitle").textContent = s.title || "Czas się skończył";
  $("#cardSub").textContent = s.pin_prompt || "PIN rodzica";
  $("#unlock").textContent = s.confirm_pin || "Odblokuj";
  $("#p2title").textContent = s.how_many || "Ile minut dodać?";
  $("#confirmMins").textContent = s.unlock || "Dodaj czas i odblokuj";
  $("#winl").textContent = s.winl || "Zablokuj komputer (Windows + L)";
  $("#footnote").textContent = s.fact_hint || "kliknij logo, aby zobaczyć pomysł";
  $("#pwShutdownTxt").textContent = s.power_shutdown || "Wyłącz";
  $("#pwRestartTxt").textContent = s.power_restart || "Uruchom ponownie";
  $("#pwSleepTxt").textContent = s.power_sleep || "Uśpij";
  $("#pwCancelTxt").textContent = s.power_cancel || "Anuluj";
  if (payload.screenshot) $("#lockBg").style.backgroundImage = `url("${payload.screenshot}")`;
  $("#footnote").style.visibility = facts.length ? "visible" : "hidden";
});

// Tło (zrzut pulpitu) przychodzi osobno, już po pokazaniu okna - nie
// resetujemy tu formularza, bo rodzic mógł zacząć wpisywać PIN.
window.jellyfish.onLockBg((shot) => {
  if (shot) $("#lockBg").style.backgroundImage = `url("${shot}")`;
});

window.jellyfish.onLockPinOk(() => {
  if (payload.manual) return;
  $("#phase1").classList.add("hidden");
  $("#phase2").classList.remove("hidden");
  minsEl.focus();
  minsEl.select();
});

window.jellyfish.onLockError((m) => {
  msgEl.textContent = m || "Błędny PIN";
  pinEl.disabled = false;
  pinEl.value = "";
  pinEl.focus();
});

function submitPin() {
  const pin = pinEl.value.trim();
  if (!pin) { msgEl.textContent = "Wpisz PIN"; return; }
  pinEl.disabled = true;
  window.jellyfish.pin(pin);
}

$("#unlock").addEventListener("click", submitPin);
pinEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter") submitPin();
  if (!/^[0-9]$/.test(e.key) && !["Backspace", "Tab", "Enter", "ArrowLeft", "ArrowRight", "Delete"].includes(e.key)) e.preventDefault();
});

$("#confirmMins").addEventListener("click", () => {
  const mins = parseInt(minsEl.value, 10) || 0;
  if (mins <= 0) { msg2.textContent = "Podaj liczbę większą od zera"; return; }
  window.jellyfish.unlock(pinEl.value.trim(), mins);
});
minsEl.addEventListener("keydown", (e) => { if (e.key === "Enter") $("#confirmMins").click(); });

$("#winl").addEventListener("click", () => window.jellyfish.winLock());
$("#powerBtn").addEventListener("click", () => $("#powerMenu").classList.toggle("hidden"));
document.querySelectorAll("[data-power]").forEach((b) => {
  b.addEventListener("click", () => {
    const cmd = b.getAttribute("data-power");
    $("#powerMenu").classList.add("hidden");
    if (cmd !== "cancel") window.jellyfish.power(cmd);
  });
});

$("#lockLogo").addEventListener("click", () => {
  if (!facts.length) return;
  const fact = facts[Math.floor(Math.random() * facts.length)];
  const s = payload.strings || {};
  $("#factLabel").textContent = s.fact_label || "Pomysł";
  $("#factText").textContent = fact;
  $("#factBubble").classList.remove("hidden");
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    $("#factBubble").classList.add("hidden");
    $("#powerMenu").classList.add("hidden");
  }
});
