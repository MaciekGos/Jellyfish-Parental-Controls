// Generuje electron/renderer/icons.js z assets/fonts/phosphor_map.json.
// Uruchom: node electron/make_icons.js
const fs = require("fs");
const path = require("path");

const src = path.join(__dirname, "..", "assets", "fonts", "phosphor_map.json");
const dst = path.join(__dirname, "renderer", "icons.js");
const map = JSON.parse(fs.readFileSync(src, "utf8"));
const body = Object.keys(map).sort().map((k) => `${JSON.stringify(k)}:${map[k]}`).join(",");
fs.writeFileSync(dst, "/* Wygenerowane z assets/fonts/phosphor_map.json - nie edytuj ręcznie. */\nwindow.PH = {" + body + "};\n", "utf8");
console.log("icons.js:", Object.keys(map).length, "ikon");
