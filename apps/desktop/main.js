// FinSight AI desktop app: a secure window onto the FinSight website (the same account, data and updates as the web).
// The site address is baked in at build time (app-config.json, written by .github/workflows/build-apps.yml).
"use strict";
const { app, BrowserWindow, Menu, shell, session } = require("electron");
const path = require("node:path");
const fs = require("node:fs");

function appUrl() {
  if (process.env.FINSIGHT_URL) return process.env.FINSIGHT_URL;
  try {
    return JSON.parse(fs.readFileSync(path.join(__dirname, "app-config.json"), "utf8")).url;
  } catch {
    return null;
  }
}

const START = appUrl();
const ORIGIN = START ? new URL(START).origin : null;
const sameOrigin = (u) => {
  try { return ORIGIN !== null && new URL(u).origin === ORIGIN; } catch { return false; }
};
const openOutside = (u) => {
  try { if (["https:", "http:", "mailto:"].includes(new URL(u).protocol)) shell.openExternal(u); } catch { /* ignore */ }
};

let win = null;

function offlinePage(reason) {
  const q = new URLSearchParams({ target: START || "", reason: reason || "" });
  win.loadFile(path.join(__dirname, "offline.html"), { search: q.toString() });
}

function createWindow() {
  win = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 900,
    minHeight: 600,
    show: false,
    backgroundColor: "#0b1220",
    title: "FinSight AI",
    icon: path.join(__dirname, "build", "icon.png"),
    webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: true },
  });
  // lets the website know it runs inside the desktop app (it then hides "download the app" prompts)
  win.webContents.setUserAgent(`${win.webContents.getUserAgent()} FinSightDesktop/${app.getVersion()}`);
  win.once("ready-to-show", () => win.show());

  // Stay on the FinSight site; everything else (news articles, filings) opens in the normal browser.
  win.webContents.on("will-navigate", (e, url) => {
    if (!sameOrigin(url)) { e.preventDefault(); openOutside(url); }
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (sameOrigin(url)) return { action: "allow" };
    openOutside(url);
    return { action: "deny" };
  });
  win.webContents.on("did-fail-load", (_e, code, desc, url, isMainFrame) => {
    if (isMainFrame && code !== -3 && sameOrigin(url)) offlinePage(desc); // -3 = aborted by a newer navigation
  });

  if (START) win.loadURL(START);
  else offlinePage("This build has no server address. Rebuild it with APP_URL set.");
}

function buildMenu() {
  const isMac = process.platform === "darwin";
  const template = [
    ...(isMac ? [{ role: "appMenu" }] : []),
    { role: "fileMenu" },
    { role: "editMenu" },
    {
      label: "View",
      submenu: [
        { label: "Home", accelerator: "CmdOrCtrl+Shift+H", click: () => START && win?.loadURL(START) },
        { role: "reload" }, { role: "forceReload" },
        { type: "separator" }, { role: "resetZoom" }, { role: "zoomIn" }, { role: "zoomOut" },
        { type: "separator" }, { role: "togglefullscreen" },
      ],
    },
    { role: "windowMenu" },
    {
      role: "help",
      submenu: [
        { label: "Open FinSight in the browser", click: () => START && openOutside(START) },
        { label: "Source code and documentation", click: () => openOutside("https://github.com/kryptonite012/finsight-AI") },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (win) { if (win.isMinimized()) win.restore(); win.focus(); }
  });
  app.whenReady().then(() => {
    // Only the permissions the website actually uses.
    session.defaultSession.setPermissionRequestHandler((wc, permission, cb) => {
      cb(sameOrigin(wc.getURL()) && ["notifications", "clipboard-sanitized-write", "fullscreen"].includes(permission));
    });
    buildMenu();
    createWindow();
    app.on("activate", () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
  });
  app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
}
