const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("jellyfish", {
  invoke: (method, params) => ipcRenderer.invoke("python:invoke", method, params || {}),
  openWindow: (name) => ipcRenderer.invoke("window:open", name),
  closeWindow: () => ipcRenderer.invoke("window:close"),
  openExternal: (url) => ipcRenderer.send("open-external", url),
  onLockShow: (cb) => ipcRenderer.on("lock:show", (_e, p) => cb(p)),
  onLockBg: (cb) => ipcRenderer.on("lock:bg", (_e, dataUrl) => cb(dataUrl)),
  onLockError: (cb) => ipcRenderer.on("lock:error", (_e, m) => cb(m)),
  onLockPinOk: (cb) => ipcRenderer.on("lock:pin-ok", () => cb()),
  pin: (pin) => ipcRenderer.send("lock:pin", { pin }),
  unlock: (pin, minutes) => ipcRenderer.send("lock:unlock", { pin, minutes }),
  power: (cmd) => ipcRenderer.send("system:power", cmd),
  winLock: () => ipcRenderer.send("system:winl"),
});
