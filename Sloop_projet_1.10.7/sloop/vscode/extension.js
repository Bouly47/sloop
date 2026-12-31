// Sloop pour Visual Studio Code — Nordily
// Lance Sloop (sloop.py, fourni avec l'extension) et l'affiche dans un onglet de VS Code, sur le dossier ouvert.
"use strict";
const vscode = require("vscode");
const cp = require("child_process");
const net = require("net");
const http = require("http");
const path = require("path");
const fs = require("fs");
const crypto = require("crypto");
const vm = require("vm");

const TXT = {
  fr: {
    aideTitre: "Aide de Sloop pour VS Code",
    introuvable: "Ce fichier n'est plus sur votre ordinateur :",
    ouvrir: "Ouvrir Sloop",
    tip: "Sloop : enregistrer et envoyer vos fichiers sur GitHub (Ctrl + Alt + S)",
    demarre: "Sloop démarre…",
    choisir: "Quel dossier ouvrir dans Sloop ?",
    pasPython: "Sloop a besoin de Python 3, introuvable sur cet ordinateur. Installez Python (cochez « Add python.exe to PATH »), ou indiquez le programme Sloop-Windows.exe.",
    installer: "Télécharger Python",
    choisirProg: "Choisir le programme Sloop…",
    reglages: "Réglages",
    progFiltre: "Programme Sloop",
    pasDemarre: "Sloop n'a pas démarré.",
    arrete: "Sloop est arrêté.",
    ferme: "Sloop s'est fermé. Cliquez sur « Sloop » dans la barre du bas pour le rouvrir.",
    rouvrir: "Rouvrir",
    details: "Détails",
    gitQ: "Sloop a maintenant sa propre liste dans « Contrôle de code source », avec ses lettres à côté des fichiers. Voulez-vous cacher le Git intégré de VS Code pour ne pas avoir deux listes ?",
    gitOui: "Oui, laisser Sloop s'en occuper",
    gitNon: "Non, garder les deux",
    gitFait: "Le Git de VS Code est caché : « Contrôle de code source » montre maintenant seulement Sloop. Pour le remettre : commande « Sloop : Remettre le Git de VS Code ».",
    gitRemis: "Le Git de VS Code est de nouveau actif.",
  },
  en: {
    aideTitre: "Sloop help for VS Code",
    introuvable: "This file is no longer on your computer:",
    ouvrir: "Open Sloop",
    tip: "Sloop: save and push your files to GitHub (Ctrl + Alt + S)",
    demarre: "Sloop is starting…",
    choisir: "Which folder do you want to open in Sloop?",
    pasPython: "Sloop needs Python 3, which was not found on this computer. Install Python (tick “Add python.exe to PATH”), or choose the Sloop-Windows.exe program.",
    installer: "Download Python",
    choisirProg: "Choose the Sloop program…",
    reglages: "Settings",
    progFiltre: "Sloop program",
    pasDemarre: "Sloop did not start.",
    arrete: "Sloop is stopped.",
    ferme: "Sloop has closed. Click “Sloop” in the status bar to open it again.",
    rouvrir: "Reopen",
    details: "Details",
    gitQ: "Sloop now has its own list in “Source Control”, with its letters next to files. Do you want to hide VS Code's built-in Git so you don't have two lists?",
    gitOui: "Yes, let Sloop handle it",
    gitNon: "No, keep both",
    gitFait: "VS Code's Git is hidden: “Source Control” now shows only Sloop. To bring it back: the command “Sloop: Restore VS Code Git”.",
    gitRemis: "VS Code's Git is active again.",
  },
  es: {
    aideTitre: "Ayuda de Sloop para VS Code",
    introuvable: "Este archivo ya no está en su ordenador:",
    ouvrir: "Abrir Sloop",
    tip: "Sloop: guardar y enviar sus archivos a GitHub (Ctrl + Alt + S)",
    demarre: "Sloop se está iniciando…",
    choisir: "¿Qué carpeta quiere abrir en Sloop?",
    pasPython: "Sloop necesita Python 3, que no se encuentra en este ordenador. Instale Python (marque «Add python.exe to PATH») o elija el programa Sloop-Windows.exe.",
    installer: "Descargar Python",
    choisirProg: "Elegir el programa Sloop…",
    reglages: "Ajustes",
    progFiltre: "Programa Sloop",
    pasDemarre: "Sloop no se inició.",
    arrete: "Sloop está detenido.",
    ferme: "Sloop se cerró. Pulse «Sloop» en la barra inferior para abrirlo de nuevo.",
    rouvrir: "Volver a abrir",
    details: "Detalles",
    gitQ: "Sloop ahora tiene su propia lista en «Control de código fuente», con sus letras junto a los archivos. ¿Quiere ocultar el Git integrado de VS Code para no tener dos listas?",
    gitOui: "Sí, que Sloop se encargue",
    gitNon: "No, conservar los dos",
    gitFait: "El Git de VS Code está oculto: «Control de código fuente» muestra ahora solo Sloop. Para recuperarlo: el comando «Sloop: Restaurar el Git de VS Code».",
    gitRemis: "El Git de VS Code vuelve a estar activo.",
  },
};
const LANGUE = (() => {
  const l = (vscode.env.language || "fr").toLowerCase();
  return l.startsWith("es") ? "es" : l.startsWith("en") ? "en" : "fr";
})();
const t = (k) => TXT[LANGUE][k] || TXT.fr[k];

let CTX = null;        // contexte de l'extension
let SRV = null;        // { proc, port, sortie }
let PANEL = null;      // onglet Sloop
let DOSSIER = "";      // dossier affiché dans l'onglet
let BARRE = null;      // bouton de la barre du bas
let ARRET_VOULU = false;
let SCM = null;        // contrôle de code source de Sloop

function reglage(nom) {
  return vscode.workspace.getConfiguration("sloop").get(nom);
}

// ---------- Trouver de quoi lancer Sloop ----------

function essayer(cmd, args) {
  return new Promise((ok) => {
    cp.execFile(cmd, [...args, "-c", "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)"],
      { timeout: 10000, windowsHide: true }, (err) => ok(!err));
  });
}

function pythonsCaches() {
  const out = [];
  const voir = (dossier, test) => {
    try {
      for (const n of fs.readdirSync(dossier)) if (test(n)) out.push(path.join(dossier, n));
    } catch (e) { /* dossier absent */ }
  };
  const ordre = (a, b) => b.localeCompare(a, undefined, { numeric: true });
  const maison = process.env.USERPROFILE || process.env.HOME || "";
  if (process.platform === "win32") {
    const loc = process.env.LOCALAPPDATA || path.join(maison, "AppData", "Local");
    const progs = [];
    for (const base of [path.join(loc, "Programs", "Python"), process.env.ProgramFiles || "C:\\Program Files", "C:\\"]) {
      try {
        for (const n of fs.readdirSync(base)) if (/^Python3\d+/i.test(n)) progs.push(path.join(base, n, "python.exe"));
      } catch (e) { /* rien */ }
    }
    progs.sort(ordre);
    out.push(...progs.filter((p) => fs.existsSync(p)));
    voir(path.join(maison, ".local", "bin"), (n) => /^python3(\.\d+)?\.exe$/i.test(n));
  } else {
    voir(path.join(maison, ".local", "bin"), (n) => /^python3(\.\d+)?$/.test(n));
    for (const p of ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]) if (fs.existsSync(p)) out.push(p);
  }
  return out;
}

// Le Python que VS Code utilise déjà (celui affiché en bas à droite), par l'extension Python de Microsoft.
async function pythonDeVSCode() {
  const res = (vscode.workspace.workspaceFolders || [])[0];
  const scope = res ? res.uri : undefined;
  const trouves = [];
  const ajout = (p) => { if (p && typeof p === "string" && !trouves.includes(p)) trouves.push(p); };
  // Extension « Python Environments » (récente)
  try {
    const e = vscode.extensions.getExtension("ms-python.vscode-python-envs");
    if (e) {
      const api = e.isActive ? e.exports : await e.activate();
      const env = api && api.getEnvironment ? await api.getEnvironment(scope) : null;
      const run = env && env.execInfo && (env.execInfo.activatedRun || env.execInfo.run);
      if (run && run.executable && !(run.args || []).length) ajout(run.executable);
      if (env && env.environmentPath && env.environmentPath.fsPath && /python(3[\d.]*)?(\.exe)?$/i.test(env.environmentPath.fsPath)) ajout(env.environmentPath.fsPath);
    }
  } catch (x) { /* pas disponible */ }
  // Extension « Python »
  try {
    const e = vscode.extensions.getExtension("ms-python.python");
    if (e) {
      const api = e.isActive ? e.exports : await e.activate();
      if (api && api.environments) {
        const actif = api.environments.getActiveEnvironmentPath(scope);
        const env = actif && await api.environments.resolveEnvironment(actif);
        if (env && env.executable && env.executable.uri) ajout(env.executable.uri.fsPath);
        if (actif && actif.path) ajout(actif.path);
      }
      if (api && api.settings && api.settings.getExecutionDetails) {
        const d = api.settings.getExecutionDetails(scope);
        if (d && d.execCommand && d.execCommand.length === 1) ajout(d.execCommand[0]);
      }
    }
  } catch (x) { /* pas disponible */ }
  ajout((vscode.workspace.getConfiguration("python", scope).get("defaultInterpreterPath") || "").trim());
  for (const p of trouves) {
    if (p !== "python" && await essayer(p, [])) return { cmd: p, args: [] };
  }
  return null;
}

async function trouverPython() {
  const choisi = (reglage("cheminPython") || "").trim();
  if (choisi && await essayer(choisi, [])) return { cmd: choisi, args: [] };
  const vs = await pythonDeVSCode();
  if (vs) return vs;
  const liste = process.platform === "win32"
    ? [["py", ["-3"]], ["python", []], ["python3", []]]
    : [["python3", []], ["python", []]];
  for (const [cmd, args] of liste) {
    if (await essayer(cmd, args)) return { cmd, args };
  }
  // Python installé mais absent du PATH (installateur de python.org sans la case cochée, ou « uv »)
  for (const exe of pythonsCaches()) {
    if (await essayer(exe, [])) return { cmd: exe, args: [] };
  }
  return null;
}

async function commandeSloop() {
  const prog = (reglage("programme") || "").trim();
  if (prog && fs.existsSync(prog)) return { cmd: prog, args: ["--sans-navigateur"] };
  const py = await trouverPython();
  if (py) return { cmd: py.cmd, args: [...py.args, "-u", path.join(CTX.extensionPath, "sloop.py"), "--sans-navigateur"] };
  return null;
}

function portLibre() {
  return new Promise((ok, ko) => {
    const s = net.createServer();
    s.unref();
    s.on("error", ko);
    s.listen(0, "127.0.0.1", () => {
      const p = s.address().port;
      s.close(() => ok(p));
    });
  });
}

function pret(port, delai) {
  const fin = Date.now() + delai;
  return new Promise((ok) => {
    const essai = () => {
      const req = http.get({ host: "127.0.0.1", port, path: "/", timeout: 2000 }, (res) => {
        res.resume();
        ok(res.statusCode === 200);
      });
      req.on("error", () => (Date.now() > fin ? ok(false) : setTimeout(essai, 300)));
      req.on("timeout", () => req.destroy());
    };
    essai();
  });
}

// ---------- Démarrer et arrêter ----------

let DEMARRAGE = null;
function demarrer(discret) {
  if (SRV && SRV.proc.exitCode === null) return Promise.resolve(SRV);
  if (!DEMARRAGE) DEMARRAGE = demarrer1(discret).finally(() => { DEMARRAGE = null; });
  return DEMARRAGE;
}

async function demarrer1(discret) {
  const c = await commandeSloop();
  if (!c) {
    const r = await vscode.window.showErrorMessage(t("pasPython"), t("installer"), t("choisirProg"), t("reglages"));
    if (r === t("installer")) vscode.env.openExternal(vscode.Uri.parse("https://www.python.org/downloads/"));
    if (r === t("choisirProg")) {
      const f = await vscode.window.showOpenDialog({ canSelectMany: false, openLabel: t("choisirProg"),
        filters: process.platform === "win32" ? { [t("progFiltre")]: ["exe"] } : undefined });
      if (f && f[0]) {
        await vscode.workspace.getConfiguration("sloop").update("programme", f[0].fsPath, vscode.ConfigurationTarget.Global);
        return demarrer();
      }
    }
    if (r === t("reglages")) vscode.commands.executeCommand("workbench.action.openSettings", "sloop");
    return null;
  }
  const port = await portLibre();
  const jeton = crypto.randomBytes(32).toString("hex");
  const env = { ...process.env, DEPOT_GIT_PORT: String(port), DEPOT_GIT_JETON: jeton, PYTHONIOENCODING: "utf-8", PYTHONUTF8: "1" };
  const proc = cp.spawn(c.cmd, c.args, { env, windowsHide: true, cwd: CTX.extensionPath });
  const srv = { proc, port, jeton, sortie: "" };
  const garder = (d) => { srv.sortie = (srv.sortie + d.toString()).slice(-4000); };
  proc.stdout.on("data", garder);
  proc.stderr.on("data", garder);
  proc.on("error", (e) => garder(String(e)));
  proc.on("exit", () => {
    if (SRV === srv) SRV = null;
    if (SCM) SCM.serveurArrete();
    if (!ARRET_VOULU && (PANEL || SCM)) {
      vscode.window.showInformationMessage(t("ferme"), t("rouvrir")).then((r) => { if (r) ouvrir(DOSSIER); });
    }
  });
  ARRET_VOULU = false;
  SRV = srv;
  const ok = discret ? await pret(port, 30000) : await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: t("demarre") },
    () => pret(port, 30000));
  if (ok && proc.exitCode === null) garderEnVie(srv);
  if (!ok || proc.exitCode !== null) {
    arreter(true);
    const r = await vscode.window.showErrorMessage(t("pasDemarre"), t("details"));
    if (r) {
      const doc = await vscode.workspace.openTextDocument({ content: srv.sortie || t("pasDemarre"), language: "log" });
      vscode.window.showTextDocument(doc);
    }
    return null;
  }
  return srv;
}

// Garde Sloop ouvert tant que VS Code l'est (Sloop s'arrête tout seul quand plus personne ne l'utilise).
function garderEnVie(srv) {
  if (SRV !== srv || srv.proc.exitCode !== null) return;
  const req = http.request({ host: "127.0.0.1", port: srv.port, path: "/vie", method: "POST",
    headers: { "X-Token": srv.jeton, "X-Page": "vscode", "Content-Length": 0 } }, (res) => {
    res.on("data", () => {});
    res.on("end", () => setTimeout(() => garderEnVie(srv), 2000));
  });
  req.on("error", () => setTimeout(() => garderEnVie(srv), 3000));
  req.end();
}

function arreter(silencieux) {
  ARRET_VOULU = true;
  const s = SRV;
  SRV = null;
  if (s && s.proc.exitCode === null) {
    try {
      if (process.platform === "win32") cp.execFile("taskkill", ["/PID", String(s.proc.pid), "/T", "/F"], { windowsHide: true }, () => {});
      else s.proc.kill();
    } catch (e) { /* déjà arrêté */ }
  }
  if (PANEL) PANEL.dispose();
  if (!silencieux && s) vscode.window.setStatusBarMessage(t("arrete"), 4000);
}

// ---------- Choisir le dossier ----------

async function dossierActuel(uri) {
  if (uri && uri.fsPath) return uri.fsPath;
  const dossiers = vscode.workspace.workspaceFolders || [];
  const ed = vscode.window.activeTextEditor;
  if (ed) {
    const w = vscode.workspace.getWorkspaceFolder(ed.document.uri);
    if (w) return w.uri.fsPath;
  }
  if (dossiers.length === 1) return dossiers[0].uri.fsPath;
  if (dossiers.length > 1) {
    const c = await vscode.window.showWorkspaceFolderPick({ placeHolder: t("choisir") });
    return c ? c.uri.fsPath : null;
  }
  return "";      // aucun dossier : l'accueil de Sloop
}

async function adresse(srv, dossier, aide) {
  const base = await vscode.env.asExternalUri(vscode.Uri.parse("http://127.0.0.1:" + srv.port + "/"));
  const k = vscode.window.activeColorTheme.kind;
  const theme = k === vscode.ColorThemeKind.Dark || k === vscode.ColorThemeKind.HighContrast ? "dark" : "light";
  const q = ["vscode=1", "theme=" + theme];
  if (dossier) q.push("ouvrir=" + encodeURIComponent(dossier));
  if (aide) q.push("aide=" + encodeURIComponent(aide));
  return base.toString(true).replace(/\/?$/, "/") + "?" + q.join("&");
}

// ---------- L'onglet Sloop ----------

function page(url, origine) {
  const n = Math.random().toString(36).slice(2);
  return `<!DOCTYPE html><html lang="${LANGUE}"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; frame-src ${origine} http://127.0.0.1:* http://localhost:*; style-src 'unsafe-inline'; script-src 'nonce-${n}';">
<style>html,body{margin:0;padding:0;height:100%;overflow:hidden;background:var(--vscode-editor-background)}iframe{display:block;border:0;width:100%;height:100vh}</style>
</head><body><iframe id="s" src="${url.replace(/"/g, "&quot;")}" title="Sloop" allow="clipboard-read; clipboard-write"></iframe>
<script nonce="${n}">const v=acquireVsCodeApi();const f=document.getElementById("s");
window.addEventListener("message",e=>{if(!e.data||!e.data.sloop)return;if(e.source===f.contentWindow)v.postMessage(e.data);else if(e.data.sloop==="aide")f.contentWindow.postMessage(e.data,"*")});
window.addEventListener("focus",()=>{try{f.focus()}catch(x){}});</script></body></html>`;
}

async function ouvrir(dossier, aide) {
  const srv = await demarrer();
  if (!srv) return;
  DOSSIER = dossier || "";
  const url = await adresse(srv, DOSSIER, aide);
  if (!reglage("dansVSCode")) {
    vscode.env.openExternal(vscode.Uri.parse(url, true));
    return;
  }
  const origine = new URL(url).origin;
  const titre = DOSSIER ? "Sloop · " + path.basename(DOSSIER) : "Sloop";
  if (!PANEL) {
    PANEL = vscode.window.createWebviewPanel("sloop", titre, vscode.ViewColumn.Active,
      { enableScripts: true, retainContextWhenHidden: true });
    PANEL.iconPath = vscode.Uri.file(path.join(CTX.extensionPath, "media", "icon.png"));
    PANEL.onDidDispose(() => { PANEL = null; });
    PANEL.webview.onDidReceiveMessage((m) => {
      if (m && m.sloop === "open" && /^https?:\/\//i.test(m.url || "")) vscode.env.openExternal(vscode.Uri.parse(m.url, true));
      // « Ouvrir dans mon éditeur » : le fichier du dépôt s'ouvre dans un onglet de VS Code
      if (m && m.sloop === "edit" && typeof m.repo === "string" && typeof m.path === "string") {
        const racine = path.resolve(m.repo), f = path.resolve(racine, m.path);
        if ((f + path.sep).startsWith(racine + path.sep) && fs.existsSync(f) && fs.statSync(f).isFile())
          vscode.commands.executeCommand("vscode.open", vscode.Uri.file(f), { preview: false, viewColumn: vscode.ViewColumn.One });
        else vscode.window.showWarningMessage(t("introuvable") + " " + m.path);
      }
    });
  } else {
    PANEL.reveal(vscode.ViewColumn.Active);
  }
  PANEL.title = titre;
  PANEL.webview.html = page(url, origine);
}

// ---------- Activation ----------

function barre() {
  const montrer = reglage("barreDuBas");
  if (!montrer) { if (BARRE) BARRE.hide(); return; }
  if (!BARRE) {
    BARRE = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 50);
    BARRE.text = "$(cloud-upload) Sloop";
    BARRE.tooltip = t("tip");
    BARRE.command = "sloop.ouvrir";
    CTX.subscriptions.push(BARRE);
  }
  BARRE.show();
}

// Une seule fois, après l'installation : proposer de cacher le Git intégré de VS Code.
async function proposerCacherGit() {
  if (CTX.globalState.get("sloop.gitPropose2")) return;
  await CTX.globalState.update("sloop.gitPropose2", true);
  const g = vscode.workspace.getConfiguration("git");
  if (g.get("enabled") === false) return;
  const r = await vscode.window.showInformationMessage(t("gitQ"), t("gitOui"), t("gitNon"));
  if (r === t("gitOui")) {
    await g.update("enabled", false, vscode.ConfigurationTarget.Global);
    vscode.window.showInformationMessage(t("gitFait"));
  }
}

async function remettreGit() {
  await vscode.workspace.getConfiguration("git").update("enabled", undefined, vscode.ConfigurationTarget.Global);
  vscode.window.showInformationMessage(t("gitRemis"));
}

// L'aide : la partie « Sloop dans VS Code » de l'aide F1 de Sloop (dans la langue choisie), ou l'aide de l'écran affiché
async function aide(section) {
  if (PANEL) {
    PANEL.reveal(vscode.ViewColumn.Active);
    PANEL.webview.postMessage({ sloop: "aide", section });
    return;
  }
  const d = await dossierActuel();
  if (d !== null) await ouvrir(d, section);
}

// Le guide illustré complet, dans un onglet, ouvert à la partie liée au bouton « ? » choisi
function guide(partie) {
  require("./aide").ouvrirAide(CTX, partie || "", t("aideTitre"));
}

function activate(context) {
  CTX = context;
  context.subscriptions.push(
    vscode.commands.registerCommand("sloop.ouvrir", async () => {
      const d = await dossierActuel();
      if (d !== null) await ouvrir(d);
    }),
    vscode.commands.registerCommand("sloop.ouvrirDossier", async (uri) => {
      const d = await dossierActuel(uri);
      if (d !== null) await ouvrir(d);
    }),
    vscode.commands.registerCommand("sloop.navigateur", async () => {
      const d = await dossierActuel();
      if (d === null) return;
      const srv = await demarrer();
      if (srv) vscode.env.openExternal(vscode.Uri.parse(await adresse(srv, d), true));
    }),
    vscode.commands.registerCommand("sloop.arreter", () => arreter(false)),
    vscode.commands.registerCommand("sloop.remettreGit", () => remettreGit()),
    vscode.commands.registerCommand("sloop.aide", () => guide("")),
    vscode.commands.registerCommand("sloop.guide", () => guide("")),
    vscode.commands.registerCommand("sloop.aideSloop", () => aide("vscode")),
    vscode.commands.registerCommand("sloop.aideEcran", () => aide("contexte")),
    ...["changements", "derniers", "enregistrer", "ouvrir", "couleurs", "installer", "reglages", "problemes"].map((k) =>
      vscode.commands.registerCommand("sloop.aide." + k, () => guide(k))),
    vscode.workspace.onDidChangeConfiguration((e) => { if (e.affectsConfiguration("sloop.barreDuBas")) barre(); }),
    { dispose: () => arreter(true) }
  );
  const vue = vscode.window.createTreeView("sloop.accueil", { treeDataProvider: { getChildren: () => [], getTreeItem: (x) => x } });
  context.subscriptions.push(vue, vue.onDidChangeVisibility((e) => {
    if (e.visible && !PANEL) vscode.commands.executeCommand("sloop.ouvrir");
  }));
  barre();
  if (reglage("controleSource") !== false) {
    const { ControleSloop } = require("./scm");
    SCM = new ControleSloop(context, { demarrer, langue: LANGUE, texte: t });
    const c = (n, f) => context.subscriptions.push(vscode.commands.registerCommand(n, f));
    c("sloop.scm.enregistrerEnvoyer", (a) => SCM.enregistrer(a, true));
    c("sloop.scm.enregistrer", (a) => SCM.enregistrer(a, false));
    c("sloop.scm.envoyer", (a) => SCM.simple(a, "push", SCM.t("envoi"), SCM.t("okPush")));
    c("sloop.scm.recuperer", (a) => SCM.simple(a, "pull", SCM.t("recup"), SCM.t("okPull")));
    c("sloop.scm.actualiser", () => SCM.actualiser());
    c("sloop.scm.annuler", (...r) => SCM.annuler(...r));
    c("sloop.scm.ouvrirFichier", (...r) => SCM.ouvrirFichier(...r));
    c("sloop.scm.allerLigne", (u, n) => SCM.allerLigne(u, n));
    c("sloop.scm.remettre", (u, v, i) => SCM.remettre(u, v, i));
    c("sloop.scm.remettreIci", (u, n) => SCM.remettreIci(u, n));
    c("sloop.scm.remettreLigne", (el) => SCM.remettreLigne(el));
    c("sloop.hist.nombre", () => SCM.choisirNombre());
    c("sloop.scm.toutCocher", () => { SCM.off.clear(); SCM.evArbre.fire(); for (const d of SCM.depots.values()) SCM.proposer(d).catch(() => {}); });
    SCM.depart().catch(() => {});
  }
  setTimeout(() => { proposerCacherGit().catch(() => {}); }, 3000);
}

function deactivate() {
  arreter(true);
}

module.exports = { activate, deactivate };
