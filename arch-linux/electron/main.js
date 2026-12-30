const { app, BrowserWindow, ipcMain, desktopCapturer, screen, shell } = require("electron");
const path = require("path");
const fs = require("fs");
const net = require("net");
const { spawn } = require("child_process");
const readline = require("readline");

const PROJECT_ROOT = path.resolve(__dirname, "..");
const BACKEND_SCRIPT = path.join(PROJECT_ROOT, "ipc_backend.py");
const LOCK_HOST = process.argv.includes("--lock-host");
const ONBOARDING_ONLY = process.argv.includes("--onboarding");
const APP_ICON = path.join(__dirname, "assets", "icon.ico");

// Panel, konfigurator i ekran blokady to OSOBNE procesy Electrona. Domyślnie
// miałyby ten sam userData i ten sam single-instance lock, więc otwarcie
// panelu podczas aktywnej blokady (albo drugi panel) kończyło się app.quit()
// bez okna. Rozdzielamy je już przed requestSingleInstanceLock().
const MODE = LOCK_HOST ? "lock" : ONBOARDING_ONLY ? "wizard" : "panel";
app.setName("JellyfishPC" + (MODE === "lock" ? "Lock" : MODE === "wizard" ? "Wizard" : "Panel"));
try {
  app.setPath("userData", path.join(app.getPath("appData"), "JellyfishPC", MODE));
} catch (e) {}
if (process.platform === "win32") {
  app.setAppUserModelId(MODE === "lock" ? "Jellyfish.PCLock" : "Jellyfish.PCPanel");
}

// Linux/Electron: domyślnie włącza „overlay scrollbars”, które są
// przezroczyste, chowają się same i nachodzą na treść. Wyglądało to jak
// zepsuty pasek przewijania w panelu rodzica (nie dało się go złapać ani
// zobaczyć, gdzie jesteś). Wymuszamy klasyczny pasek systemowy.
if (process.platform !== "win32") {
  try {
    app.commandLine.appendSwitch("disable-features", "OverlayScrollbar");
  } catch (e) {}
}

let backend = null;
const pending = new Map();
let nextId = 1;

// W paczce obok folderu electron/ leży JellyfishPC.exe (PyInstaller) - to
// on obsługuje --ipc-backend. Dzięki temu zainstalowana aplikacja nie
// wymaga Pythona w systemie. W repo (dev) używamy systemowego Pythona.
function backendSpec() {
  const exeName = process.platform === "win32" ? "JellyfishPC.exe" : "JellyfishPC";
  const bundled = path.join(PROJECT_ROOT, exeName);
  if (fs.existsSync(bundled)) {
    return { cmd: bundled, args: ["--ipc-backend"] };
  }
  if (process.env.JELLYFISH_PYTHON) {
    return { cmd: process.env.JELLYFISH_PYTHON, args: [BACKEND_SCRIPT] };
  }
  return {
    cmd: process.platform === "win32" ? "python" : "python3",
    args: [BACKEND_SCRIPT],
  };
}

function startBackend() {
  const spec = backendSpec();
  backend = spawn(spec.cmd, spec.args, {
    cwd: PROJECT_ROOT,
    stdio: ["pipe", "pipe", "pipe"],
    env: { ...process.env, PYTHONIOENCODING: "utf-8", PYTHONUTF8: "1" },
    windowsHide: true,
  });

  const rl = readline.createInterface({ input: backend.stdout });
  rl.on("line", (line) => {
    let msg;
    try { msg = JSON.parse(line); } catch (e) { console.error("Bad JSON from backend:", line); return; }
    if (msg.event) { console.log("EVENT", msg.event, msg.payload); return; }
    const cb = pending.get(msg.id);
    if (!cb) return;
    pending.delete(msg.id);
    if (msg.error) cb.reject(new Error(msg.error));
    else cb.resolve(msg.result);
  });

  backend.stderr.on("data", (d) => console.error("[py]", d.toString()));
  backend.on("exit", (code) => {
    console.error("Backend exited", code);
    backend = null;
  });
}

function invokePython(method, params) {
  return new Promise((resolve, reject) => {
    if (!backend) { reject(new Error("Backend nie działa")); return; }
    const id = nextId++;
    pending.set(id, { resolve, reject });
    backend.stdin.write(JSON.stringify({ id, method, params: params || {} }) + "\n");
    setTimeout(() => {
      if (pending.has(id)) { pending.delete(id); reject(new Error("Timeout backendu")); }
    }, 30000);
  });
}

// ---------------------- okna ---------------------------------------
let panelWindow = null;
let onboardingWindow = null;

function createPanelWindow() {
  panelWindow = new BrowserWindow({
    width: 1020,
    height: 680,
    minWidth: 860,
    minHeight: 560,
    title: "JellyfishPC",
    icon: APP_ICON,
    backgroundColor: "#0f1620",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  panelWindow.loadFile(path.join(__dirname, "renderer", "panel.html"));
  // Okno uruchamiane z zasobnika nie dostaje fokusu od kompozytora (KWin
  // blokuje „kradzież fokusu”), a wtedy pole PIN-u jest widoczne, ale
  // nieklikalne. Po pierwszym pokazaniu wymuszamy fokus i podniesienie.
  panelWindow.once("ready-to-show", () => {
    if (!panelWindow) return;
    try { panelWindow.show(); } catch (e) {}
    try { panelWindow.focus(); } catch (e) {}
    try { panelWindow.moveTop(); } catch (e) {}
    try {
      panelWindow.setAlwaysOnTop(true);
      setTimeout(() => {
        try { if (panelWindow && !panelWindow.isDestroyed()) panelWindow.setAlwaysOnTop(false); } catch (e) {}
      }, 300);
    } catch (e) {}
  });
  panelWindow.on("closed", () => { panelWindow = null; });
}

function createOnboardingWindow() {
  onboardingWindow = new BrowserWindow({
    width: 1020,
    height: 760,
    minWidth: 820,
    minHeight: 620,
    title: "Konfigurator - JellyfishPC",
    icon: APP_ICON,
    backgroundColor: "#f1f5f9",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  onboardingWindow.loadFile(path.join(__dirname, "renderer", "onboarding.html"));
  onboardingWindow.on("closed", () => {
    onboardingWindow = null;
    if (ONBOARDING_ONLY) app.quit();
  });
}

// ---------------------- tryb lock host ------------------------------
let lockWindow = null;
let lastLockPayload = null;

// Log diagnostyczny (ten sam plik co log Electrona z Pythona):
// %TEMP%\JellyfishPC_electron.log. Bez niego nie da się ustalić, czy
// przyszedł "show" i czy okno zdążyło się pokazać.
function dlog(msg) {
  try {
    fs.appendFileSync(path.join(require("os").tmpdir(), "JellyfishPC_electron.log"),
      new Date().toISOString() + " [electron-" + MODE + "] " + msg + "\n");
  } catch (e) {}
}

async function captureScreen() {
  try {
    const display = screen.getPrimaryDisplay();
    const size = display.size;
    const sources = await desktopCapturer.getSources({
      types: ["screen"],
      thumbnailSize: { width: Math.min(size.width, 2560), height: Math.min(size.height, 1600) },
    });
    const src = sources && sources[0];
    if (src && src.thumbnail && !src.thumbnail.isEmpty()) {
      const data = src.thumbnail.toDataURL();
      dlog("screenshot ok, len=" + data.length);
      return data;
    }
  } catch (e) {
    dlog("screenshot failed: " + (e && e.message));
  }
  return "";
}

function createLockWindow() {
  lockWindow = new BrowserWindow({
    fullscreen: true,
    frame: false,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    closable: false,
    focusable: true,
    icon: APP_ICON,
    backgroundColor: "#0a0d18",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  lockWindow.setAlwaysOnTop(true, "screen-saver");
  lockWindow.loadFile(path.join(__dirname, "lock.html"));
  // Panel blokady startuje razem z Pythonem - "show" potrafi przyjść,
  // zanim renderer zdąży zarejestrować onLockShow. Wtedy komunikat ginął
  // i ekran zostawał na domyślnych napisach bez tła i ciekawostek.
  lockWindow.webContents.on("did-finish-load", () => {
    dlog("did-finish-load");
    if (lastLockPayload) sendToLock("lock:show", lastLockPayload);
  });
  lockWindow.on("close", (e) => { e.preventDefault(); lockWindow.hide(); });
  lockWindow.hide();
  return lockWindow;
}

async function showLock(payload) {
  // Okno MUSI pojawić się natychmiast. Wcześniej `show()` czekało na
  // zrzut pulpitu (desktopCapturer), a gdy zrzut się nie udał albo trwał
  // zbyt długo, ekran blokady w ogóle się nie pokazywał - zostawał ukryty.
  if (!lockWindow) createLockWindow();
  lastLockPayload = { ...(payload || {}), screenshot: "" };
  lockWindow.show();
  lockWindow.focus();
  lockWindow.setAlwaysOnTop(true, "screen-saver");
  sendToLock("lock:show", lastLockPayload);
  captureScreen().then((shot) => {
    if (!shot || !lockWindow) return;
    lastLockPayload.screenshot = shot;
    // Osobny komunikat: nie resetuje formularza, jeśli rodzic już wpisuje PIN.
    sendToLock("lock:bg", shot);
  }).catch((e) => dlog("captureScreen error: " + (e && e.message)));
}

function sendToLock(channel, data) {
  if (!lockWindow) return;
  try {
    if (lockWindow.webContents.isLoading()) return;
    lockWindow.webContents.send(channel, data);
    dlog("send " + channel);
  } catch (e) {
    dlog("send " + channel + " failed: " + (e && e.message));
  }
}

function hideLock() {
  if (lockWindow) lockWindow.hide();
}

if (LOCK_HOST) {
  // Komunikacja z Pythonem przez gniazdo TCP na 127.0.0.1.
  //
  // stdin/stdout NIE DZIAŁA: electron.exe jest zbudowany jako aplikacja GUI
  // (podsystem WINDOWS), więc nie dostaje rur od procesu-rodzica. Python
  // czekał 8 s na "ready", nigdy go nie dostał i przechodził na fallback,
  // a polecenia "show"/"hide" znikały - ekran blokady się nie pokazywał.
  // Port przychodzi w zmiennej środowiskowej JELLYFISH_LOCK_PORT.
  const LOCK_PORT = parseInt(process.env.JELLYFISH_LOCK_PORT || "0", 10);
  let lockSocket = null;

  function sendEvent(obj) {
    const line = JSON.stringify(obj) + "\n";
    if (lockSocket && !lockSocket.destroyed) {
      try { lockSocket.write(line); return; } catch (e) {}
    }
    try { process.stdout.write(line); } catch (e) {}
  }

  function handleCommand(msg) {
    if (!msg || !msg.cmd) return;
    dlog("cmd " + msg.cmd);
    if (msg.cmd === "show") showLock(msg.payload).catch((e) => dlog("showLock error: " + (e && e.message)));
    else if (msg.cmd === "hide") hideLock();
    else if (msg.cmd === "pin_ok") {
      if (lockWindow) lockWindow.webContents.send("lock:pin-ok");
    } else if (msg.cmd === "error") {
      if (lockWindow) lockWindow.webContents.send("lock:error", msg.message);
    }
  }

  function connectLockChannel(tries) {
    if (!LOCK_PORT) { dlog("brak JELLYFISH_LOCK_PORT - zostaje stdio"); return; }
    const attempt = tries || 0;
    let buf = "";
    const sock = net.connect({ host: "127.0.0.1", port: LOCK_PORT });
    sock.setEncoding("utf8");
    sock.on("connect", () => {
      lockSocket = sock;
      dlog("socket connected");
      sendEvent({ event: "ready", token: process.env.JELLYFISH_LOCK_TOKEN || "" });
    });
    sock.on("data", (chunk) => {
      buf += chunk;
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i);
        buf = buf.slice(i + 1);
        if (!line.trim()) continue;
        let msg;
        try { msg = JSON.parse(line); } catch (e) { continue; }
        handleCommand(msg);
      }
    });
    sock.on("error", (e) => {
      dlog("socket error: " + e.message);
      if (!lockSocket && attempt < 40) setTimeout(() => connectLockChannel(attempt + 1), 300);
    });
    sock.on("close", () => {
      dlog("socket closed");
      if (lockSocket === sock) lockSocket = null;
    });
  }

  app.whenReady().then(() => {
    createLockWindow();
    if (LOCK_PORT) connectLockChannel(0);
    // Fallback: stdio (działa w dev przy uruchomieniu z konsoli).
    const rl = readline.createInterface({ input: process.stdin });
    rl.on("line", (line) => {
      if (lockSocket) return; // kanał TCP aktywny - stdio ignorujemy
      let msg;
      try { msg = JSON.parse(line); } catch (e) { return; }
      handleCommand(msg);
    });
    if (!LOCK_PORT) sendEvent({ event: "ready" });
  });
  app.on("window-all-closed", (e) => { /* nie zamykaj */ });

  ipcMain.on("lock:pin", (_e, data) => {
    sendEvent({ event: "pin", pin: data.pin });
  });
  ipcMain.on("lock:unlock", (_e, data) => {
    sendEvent({ event: "unlock", pin: data.pin, minutes: data.minutes });
  });
  ipcMain.on("system:power", (_e, cmd) => {
    try {
      const { execFile } = require("child_process");
      if (cmd === "shutdown") execFile("shutdown", ["/s", "/t", "0"]);
      else if (cmd === "restart") execFile("shutdown", ["/r", "/t", "0"]);
      else if (cmd === "sleep") execFile("rundll32.exe", ["powrprof.dll,SetSuspendState", "0,1,0"]);
    } catch (e) { console.error("power action failed", e); }
  });
  ipcMain.on("system:winl", () => {
    try { require("child_process").execFile("rundll32.exe", ["user32.dll,LockWorkStation"]); } catch (e) {}
  });
} else {
  // Jedna instancja panelu/kreatora - drugie kliknięcie tylko pokazuje okno.
  const gotLock = app.requestSingleInstanceLock();
  if (!gotLock) {
    app.quit();
  } else {
    app.on("second-instance", () => {
      const win = panelWindow || onboardingWindow;
      if (win) {
        if (win.isMinimized()) win.restore();
        win.show();
        win.focus();
      }
    });

    app.whenReady().then(() => {
      startBackend();
      ipcMain.handle("python:invoke", (_e, method, params) => invokePython(method, params));
      ipcMain.handle("window:open", (_e, name) => {
        if (name === "panel" && !panelWindow) createPanelWindow();
        if (name === "onboarding" && !onboardingWindow) createOnboardingWindow();
        return true;
      });
      ipcMain.handle("window:close", (e) => {
        const win = BrowserWindow.fromWebContents(e.sender);
        if (win) win.close();
        return true;
      });
      ipcMain.on("open-external", (_e, url) => {
        if (/^https?:\/\//i.test(String(url || ""))) shell.openExternal(url);
      });
      if (ONBOARDING_ONLY) createOnboardingWindow();
      else createPanelWindow();
    });

    app.on("window-all-closed", () => {
      if (process.platform !== "darwin") app.quit();
    });
    app.on("before-quit", () => {
      if (backend) try { backend.stdin.end(); } catch (e) {}
    });
  }
}

app.on("before-quit", () => {
  if (lockWindow) try { lockWindow.destroy(); } catch (e) {}
});
