"use strict";
const el = id => document.getElementById(id);
let tasks = [], selected = "", session = "", view = null, stopped = false;
const rows = new Map();

const prefs = {};
try { Object.assign(prefs, JSON.parse(localStorage.getItem("autopilot.console"))); } catch {}
function save() {
    try { localStorage.setItem("autopilot.console", JSON.stringify(prefs)); } catch {}
}
const media = matchMedia("(prefers-color-scheme: dark)");
const palettes = {
    dark:{background:"#12141c",foreground:"#e6e7f0",cursor:"#c3bfff",selectionBackground:"#444360",
        black:"#1a1b24",red:"#ef858c",green:"#98c99e",yellow:"#e1bc83",blue:"#8eace9",magenta:"#c89cd9",cyan:"#83cbca",white:"#dadce5",
        brightBlack:"#7f8599",brightRed:"#ff9da5",brightGreen:"#b4e2b8",brightYellow:"#f5d8a3",brightBlue:"#afc7ff",brightMagenta:"#e0bae9",brightCyan:"#a4e4df",brightWhite:"#ffffff"},
    light:{background:"#fdfdfd",foreground:"#242634",cursor:"#544788",selectionBackground:"#dcd9ee",
        black:"#212331",red:"#a63343",green:"#2e653d",yellow:"#805b19",blue:"#3559a0",magenta:"#824583",cyan:"#196a73",white:"#767985",
        brightBlack:"#565a69",brightRed:"#bb3847",brightGreen:"#377449",brightYellow:"#90641b",brightBlue:"#476abd",brightMagenta:"#925999",brightCyan:"#27757c",brightWhite:"#9295a2"}
};
function theme() {
    const mode = prefs.theme;
    const name = mode === "system" ? (media.matches ? "dark" : "light") : mode;
    document.documentElement.dataset.theme = name;
    if (view) view.term.options.theme = palettes[name];
    if (view?.history?.term) view.history.term.options.theme = palettes[name];
}
prefs.theme = ["light","dark"].includes(prefs.theme) ? prefs.theme : "system";
for (const mode of ["system","light","dark"]) {
    const input = el("theme-" + mode);
    input.checked = prefs.theme === mode;
    input.onchange = () => { if (input.checked) { prefs.theme = mode; save(); theme(); } };
}
media.addEventListener("change", () => { if (prefs.theme === "system") theme(); });
theme();

const clamp = (n, min, max) => Math.max(min, Math.min(n, max));
const preferred = (key, fallback) => Number.isFinite(prefs[key]) ? prefs[key] : fallback;
function separatorRange(id, min, max, now) {
    for (const [key, value] of Object.entries({min,max,now}))
        el(id).setAttribute("aria-value" + key, String(value));
}
function layout() {
    const width = window.innerWidth;
    const collapsed = prefs.collapsed === true, open = prefs.reportOpen === true;
    const docked = open && width > 960;
    // Reserve 400px for the workspace and 6px per visible separator.
    const leftMax = clamp(width - 406 - (docked ? 266 : 48), 180, 460);
    const left = clamp(preferred("width",248), 180, leftMax);
    const rightMax = docked ? Math.min(720, width - (collapsed ? 52 : left + 6) - 406)
        : clamp(width - 72, 260, 720);
    const right = clamp(preferred("reportWidth",360), 260, rightMax);
    const body = document.body;
    body.style.setProperty("--sidebar-width", (collapsed ? 52 : left) + "px");
    body.style.setProperty("--report-width", right + "px");
    body.dataset.collapsed = String(collapsed);
    body.dataset.docked = String(docked);
    el("report-panel").hidden = !open;
    el("report").hidden = open;
    el("report-divider").hidden = !docked;
    el("report").setAttribute("aria-expanded", String(open));
    el("toggle").setAttribute("aria-expanded", String(!collapsed));
    el("toggle").title = collapsed ? "Expand sidebar" : "Collapse sidebar";
    el("toggle").setAttribute("aria-label", el("toggle").title);
    separatorRange("divider",180,leftMax,left);
    separatorRange("report-divider",260,rightMax,right);
}
layout();
window.addEventListener("resize", layout);
el("toggle").onclick = () => { prefs.collapsed = prefs.collapsed !== true; layout(); save(); };
el("system-expand").onclick = () => { el("toggle").onclick(); el("toggle").focus(); };
function resizePanel(id, pref, direction) {
    const bar = el(id);
    function set(value) {
        prefs[pref] = clamp(Math.round(value), Number(bar.getAttribute("aria-valuemin")), Number(bar.getAttribute("aria-valuemax")));
        layout();
    }
    bar.onpointerdown = e => {
        if (e.button === 0) bar.setPointerCapture(e.pointerId);
    };
    bar.onpointermove = e => {
        if (bar.hasPointerCapture(e.pointerId)) set(direction === 1 ? e.clientX : window.innerWidth - e.clientX);
    };
    bar.onlostpointercapture = save;
    bar.onkeydown = e => {
        const value = Number(bar.getAttribute("aria-valuenow"));
        const next = {ArrowLeft:value-16*direction,ArrowRight:value+16*direction,Home:-Infinity,End:Infinity}[e.key];
        if (next !== undefined) { e.preventDefault(); set(next); save(); }
    };
}
resizePanel("divider","width",1);
resizePanel("report-divider","reportWidth",-1);

let reportKey = "", reportRequest = null;
function clearReport() {
    reportRequest?.abort();
    reportRequest = null;
    el("report-frame").replaceChildren();
}
async function loadReport(task) {
    const request = new AbortController();
    reportRequest = request;
    const message = el("report-message");
    const url = "/reports/" + encodeURIComponent(task.id);
    message.textContent = "Loading report…";
    try {
        const response = await fetch(url, {method:"HEAD",cache:"no-store",signal:request.signal});
        if (request.signal.aborted) return;
        if (!response.ok) throw Error();
        if (response.headers.get("Content-Length") === "0") {
            message.textContent = "This report is empty.";
            return;
        }
        const frame = document.createElement("iframe");
        frame.setAttribute("sandbox","");
        frame.referrerPolicy = "no-referrer";
        frame.title = "Task report · " + task.title;
        frame.onload = () => { if (!request.signal.aborted) message.textContent = ""; };
        frame.onerror = () => {
            if (!request.signal.aborted) { frame.remove(); message.textContent = "Report unavailable. Refresh to retry."; }
        };
        frame.src = url;
        el("report-frame").append(frame);
    } catch {
        if (!request.signal.aborted) message.textContent = "Report unavailable. Refresh to retry.";
    }
}
function syncReport(task, refresh = false) {
    const key = task?.report ? JSON.stringify([task.id,task.report_version]) : "";
    if (refresh || key !== reportKey) { clearReport(); reportKey = key; }
    el("report-refresh").disabled = !key;
    if (!key) el("report-message").textContent = task ? "No report for this task." : "No active task.";
    else if (prefs.reportOpen === true && !reportRequest) loadReport(task);
}
function toggleReport(open) {
    prefs.reportOpen = open;
    layout();
    syncReport(tasks.find(t => t.id === selected));
    save();
    el(open ? "report-close" : "report").focus();
}
el("report").onclick = () => toggleReport(prefs.reportOpen !== true);
el("report-close").onclick = () => toggleReport(false);
el("report-refresh").onclick = () => syncReport(tasks.find(t => t.id === selected),true);

function status(text, state, message = "") {
    if (el("status-text").textContent !== text) el("status-text").textContent = text;
    el("status").title = text;
    el("status").dataset.state = state;
    el("empty").textContent = message;
    el("empty").hidden = !message;
    el("retry").hidden = state !== "lost" || !session;
}

function dispose() {
    if (!view) return;
    leaveHistory(false);
    const {socket, observer, term, cleanupFit} = view;
    view = null;
    observer.disconnect();
    cleanupFit();
    socket.onopen = socket.onmessage = socket.onerror = socket.onclose = null;
    socket.close();
    term.dispose();
    el("terminal").replaceChildren();
}

function leaveHistory(focus = true) {
    const history = view?.history;
    if (!history) return;
    view.history = null;
    history.abort.abort();
    history.term?.dispose();
    el("history").replaceChildren();
    el("history").hidden = el("history-tools").hidden = true;
    el("terminal").dataset.covered = "false";
    if (focus) el("viewport").focus({preventScroll:true});
}

async function showHistory(owner) {
    if (owner.history || owner.gesture >= 0) return;
    const history = {abort:new AbortController(), offset:owner.gesture};
    owner.history = history;
    el("history-tools").hidden = false;
    el("history-info").textContent = "Loading pane history…";
    try {
        const response = await fetch("/api/history/" + encodeURIComponent(selected),
            {cache:"no-store",signal:history.abort.signal});
        if (!response.ok) throw Error();
        const capture = await response.json();
        if (view !== owner || owner.history !== history) return;
        const term = new Terminal({...owner.options,cols:owner.term.cols,rows:owner.term.rows,
            convertEol:true,scrollback:8000,theme:palettes[document.documentElement.dataset.theme]});
        history.term = term;
        el("history").hidden = false;
        el("terminal").dataset.covered = "true";
        term.open(el("history"));
        term.write(capture.text, () => {
            if (view !== owner || owner.history !== history) return;
            term.scrollToBottom();
            term.scrollLines(history.offset);
            el("history-info").textContent = capture.retained ? "Pane history · frozen" : "No earlier lines retained";
        });
    } catch {
        if (view === owner && owner.history === history) el("history-info").textContent = "Pane history unavailable";
    }
}
el("live").onclick = () => leaveHistory();

function scrollIntent(lines) {
    if (!view || view.socket.readyState !== WebSocket.OPEN) return;
    if (view.history) {
        view.history.offset += lines;
        view.history.term?.scrollLines(lines);
    } else {
        const now = performance.now();
        if (now < view.nextPage) return;
        view.nextPage = now + 160;
        view.gesture = lines;
        view.socket.send(lines < 0 ? "page-up" : "page-down");
    }
}
const viewport = el("viewport");
viewport.addEventListener("keydown", event => {
    if (!view || event.ctrlKey || event.altKey || event.metaKey) return;
    if (event.key === "Escape" && view.history) {
        event.preventDefault(); event.stopPropagation(); leaveHistory();
    } else if (event.key === "PageUp" || event.key === "PageDown") {
        event.preventDefault(); event.stopPropagation();
        scrollIntent((event.key === "PageUp" ? -1 : 1) * Math.max(1,view.term.rows - 1));
    }
}, true);
viewport.addEventListener("wheel", event => {
    if (!view || event.ctrlKey || !event.deltaY || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
    event.preventDefault(); event.stopPropagation();
    const amount = event.deltaY * (event.deltaMode === 1 ? 1 : event.deltaMode === 2 ? view.term.rows : 1 / 16);
    if (Math.sign(amount) !== Math.sign(view.wheel)) view.wheel = 0;
    view.wheel += amount;
    const threshold = view.history ? 1 : 3;
    if (Math.abs(view.wheel) >= threshold) {
        const lines = Math.trunc(view.wheel);
        view.wheel -= lines;
        scrollIntent(lines);
    }
}, {capture:true,passive:false});

function fittedGrid(term, fit, host) {
    const proposed = fit.proposeDimensions();
    if (!proposed) return;
    let cols = proposed.cols;
    const screen = host.querySelector(".xterm-screen")?.getBoundingClientRect();
    if (screen?.width && term.cols) {
        const bounds = host.getBoundingClientRect();
        const visual = window.visualViewport;
        const screenRight = visual ? visual.offsetLeft + visual.width : document.documentElement.clientWidth;
        const right = Math.min(bounds.left + host.clientWidth, bounds.right, screenRight,
            document.documentElement.clientWidth);
        // DOM text uses fractional CSS pixels; allow one layout unit per glyph
        // beyond the rounded canvas metric so the last glyph keeps its full width.
        const cell = (Math.ceil(screen.width / term.cols * 64) + 1) / 64;
        const scroller = host.querySelector(".xterm-viewport");
        const nativeGutter = scroller ? scroller.offsetWidth - scroller.clientWidth : 0;
        const available = right - bounds.left - Math.max(0,nativeGutter) - 1;
        cols = Math.floor(available / cell);
        host.dataset.fit = Math.round(available) + "px available / " + cell.toFixed(2) + "px per cell";
    }
    cols = Math.max(2, Math.min(512,cols));
    const rows = Math.max(1, Math.min(256,proposed.rows));
    if (term.cols !== cols || term.rows !== rows) term.resize(cols,rows);
    host.dataset.grid = cols + "×" + rows;
}

function attach() {
    dispose();
    const options = {
        disableStdin:true, cursorBlink:false, fontSize:13, fontFamily:'Source Code Pro for Powerline, Menlo, Consolas, monospace',
        theme:palettes[document.documentElement.dataset.theme], scrollback:2000,
        linkHandler:{activate() {}}
    };
    const term = new Terminal(options);
    const fit = new FitAddon.FitAddon();
    term.loadAddon(fit);
    term.open(el("terminal"));
    function fitGrid() {
        fittedGrid(term, fit, el("terminal"));
    }
    fitGrid();
    const socket = new WebSocket("ws://" + location.host + "/terminal/" + encodeURIComponent(selected)
        + "?cols=" + term.cols + "&rows=" + term.rows);
    socket.binaryType = "arraybuffer";
    let dimensions = "";
    function adjust() {
        if (view?.socket !== socket) return;
        fitGrid();
        view.history?.term?.resize(term.cols,term.rows);
        const size = term.cols + " " + term.rows;
        if (socket.readyState === WebSocket.OPEN && dimensions !== size) {
            socket.send("resize " + size);
            dimensions = size;
        }
    }
    function lost() {
        if (view?.socket !== socket) return;
        dispose();
        status("Disconnected", "lost", "Terminal disconnected.");
    }
    const observer = new ResizeObserver(adjust);
    const cleanupFit = () => {
        document.fonts?.removeEventListener("loadingdone", adjust);
        window.visualViewport?.removeEventListener("resize", adjust);
        window.removeEventListener("resize", adjust);
    };
    view = {socket, observer, term, options, cleanupFit, nextPage:0, wheel:0};
    document.fonts?.ready.then(adjust);
    requestAnimationFrame(adjust);
    document.fonts?.addEventListener("loadingdone", adjust);
    window.visualViewport?.addEventListener("resize", adjust);
    observer.observe(el("terminal"));
    observer.observe(el("viewport"));
    const screen = el("terminal").querySelector(".xterm-screen");
    if (screen) observer.observe(screen);
    window.addEventListener("resize", adjust);
    socket.onopen = adjust;
    socket.onclose = socket.onerror = lost;
    socket.onmessage = event => {
        if (view?.socket !== socket) return;
        if (typeof event.data === "string") {
            if (event.data === "history") showHistory(view);
            return;
        }
        term.write(new Uint8Array(event.data));
        status("Attached", "attached");
    };
    status("Connecting", "connecting", "Attaching to session…");
}

// Whether a session is alive is what the server found in tmux for this frame
// (task.liveness). What the session was last seen doing is history: it is only
// ever shown as "last seen", with its age, and never for a task that runs.
const standings = {
    ended:"Session ended · not closed",
    unknown:"Session state unknown",
    "not launched":"Not launched"
};
function age(seconds) {
    const s = Math.max(0, Math.floor(seconds));
    if (s < 60) return s + "s";
    if (s < 3600) return Math.floor(s / 60) + "m";
    if (s < 86400) return Math.floor(s / 3600) + "h " + String(Math.floor(s % 3600 / 60)).padStart(2,"0") + "m";
    return Math.floor(s / 86400) + "d " + Math.floor(s % 86400 / 3600) + "h";
}
function lastSeen(task) {
    const seen = task.last_seen;
    if (!seen) return "";
    return "Last seen " + seen.state + (Number.isFinite(seen.at) ? ", " + age(Date.now() / 1000 - seen.at) + " ago" : "");
}
function explain(task) {
    const seen = lastSeen(task);
    if (task.liveness === "ended") return ["This task's session has ended, but the task was never closed.",
        seen && seen + ".", "Next: " + task.next + "."].filter(Boolean).join("\n");
    if (task.liveness === "unknown") return ["Could not tell whether this task's session is alive (" + task.detail + ").",
        seen && seen + "."].filter(Boolean).join("\n");
    if (task.liveness === "not launched") return "No session has been launched for this task yet.";
    return "This task has no live terminal.";
}

function select(id, force = false) {
    const task = tasks.find(t => t.id === id);
    const next = task?.session || "";
    const changed = selected !== id || session !== next;
    selected = id;
    session = next;
    for (const [key, button] of rows) button.setAttribute("aria-current", String(key === id));
    el("title").textContent = task?.title || "Terminal";
    syncReport(task);
    el("empty").dataset.selectable = String(task?.liveness === "ended");
    if (session) {
        if (changed || force) attach();
    } else {
        dispose();
        const state = task?.liveness === "ended" || task?.liveness === "unknown" ? task.liveness : "idle";
        status(task ? standings[task.liveness] || "Unavailable" : "Idle", state,
            task ? explain(task) : "No active tasks");
    }
}

function reconcile(list) {
    tasks = list.filter(t => t.status !== "closed" && t.group !== "Closed");
    // Two lists: the sessions that are alive now, then the open tasks without one,
    // so a task whose session ended never stands among the work in progress.
    const navs = [el("sessions"), el("other")];
    const groups = [tasks.filter(t => t.liveness === "running"), tasks.filter(t => t.liveness !== "running")];
    const focused = document.activeElement;
    const hadNavFocus = navs.some(nav => nav.contains(focused));
    for (const [id, button] of rows) if (!tasks.some(t => t.id === id)) {
        button.remove();
        rows.delete(id);
    }
    el("count").textContent = String(groups[0].length);
    el("other-count").textContent = String(groups[1].length);
    el("other-title").hidden = !groups[1].length;
    groups.forEach((group, which) => group.forEach((task, index) => {
        const nav = navs[which];
        let button = rows.get(task.id);
        if (!button) {
            button = document.createElement("button");
            button.append(document.createElement("strong"), document.createElement("small"));
            const icon = document.createElementNS("http://www.w3.org/2000/svg","svg");
            const use = document.createElementNS(icon.namespaceURI,"use");
            use.setAttribute("href","#i-terminal");
            icon.setAttribute("aria-hidden","true");
            icon.append(use);
            button.append(icon);
            button.onclick = () => select(task.id);
            rows.set(task.id, button);
        }
        button.children[0].textContent = task.title;
        button.dataset.state = task.liveness;
        const opened = Number.isFinite(task.created) ? "Opened " +
            new Date(task.created * 1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"}) : "";
        const live = which ? standings[task.liveness] || "No live pane"
            : task.attention ? "Needs attention" : task.session ? "Live pane" : "No live pane";
        // An open time says nothing about a session that is gone: its last sighting does.
        const detail = which && task.liveness !== "not launched" ? lastSeen(task) : opened;
        button.children[1].textContent = [live, detail].filter(Boolean).join(" · ");
        button.title = which ? task.title + " · " + live : task.title;
        button.setAttribute("aria-label",button.title);
        if (nav.children[index] !== button) nav.insertBefore(button, nav.children[index] || null);
    }));
    select(tasks.some(t => t.id === selected) ? selected : tasks[0]?.id || "");
    if (hadNavFocus) {
        const target = navs.some(nav => nav.contains(focused)) ? focused : rows.get(selected) || el("toggle");
        if (target !== document.activeElement) target.focus({preventScroll:true});
    }
}

function bytes(value) {
    const units = ["B","KiB","MiB","GiB","TiB"];
    let index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index++; }
    return value.toFixed(index && value < 10 ? 1 : 0) + " " + units[index];
}
function utilization(meter, value) {
    meter.hidden = !Number.isFinite(value);
    if (meter.hidden) {
        meter.removeAttribute("aria-valuenow");
        return;
    }
    const percent = Math.max(0, Math.min(100, value));
    meter.setAttribute("aria-valuenow", String(Math.round(percent * 10) / 10));
    meter.dataset.level = percent >= 90 ? "high" : percent >= 75 ? "elevated" : "normal";
    meter.style.setProperty("--fill", Math.round(percent / 5) * 5 + "%");
}

const coreRows = new Map();
function processors(cpu) {
    const cores = cpu?.cores || [];
    for (const [id, row] of coreRows) if (!cores.some(core => core.id === id)) {
        row.remove();
        coreRows.delete(id);
    }
    const list = el("cores");
    list.hidden = !cores.length;
    el("cpu").textContent = cores.length ? cores.length + (cores.length === 1 ? " core" : " cores") : "Unavailable";
    cores.forEach((core, index) => {
        let row = coreRows.get(core.id);
        if (!row) {
            row = document.createElement("div");
            row.className = "core";
            const label = document.createElement("span");
            label.textContent = String(core.id);
            const meter = document.createElement("div");
            meter.className = "meter";
            meter.setAttribute("role","progressbar");
            meter.setAttribute("aria-label","Logical core " + core.id);
            meter.setAttribute("aria-valuemin","0");
            meter.setAttribute("aria-valuemax","100");
            meter.append(document.createElement("i"));
            row.append(label, meter, document.createElement("span"));
            coreRows.set(core.id, row);
        }
        const value = core.state === "ready" ? core.percent : null;
        utilization(row.children[1], value);
        row.children[2].textContent = Number.isFinite(value) ? Math.round(Math.min(100, Math.max(0,value))) + "%" : "Pending";
        if (list.children[index] !== row) list.insertBefore(row,list.children[index] || null);
    });
}

function meters(system = {}) {
    const {cpu, memory, disk, network} = system;
    processors(cpu);
    utilization(el("memory-meter"), memory ? 100 * memory.used / memory.total : null);
    utilization(el("disk-meter"), disk ? 100 * disk.used / disk.total : null);
    const fallback = sample => sample?.state === "pending" ? "Sampling…" : "Unavailable";
    el("memory").textContent = memory ? Math.round(100 * memory.used / memory.total) + "% · " +
        bytes(memory.used) + " / " + bytes(memory.total) : "Unavailable";
    el("disk").textContent = disk ? Math.round(100 * disk.used / disk.total) + "% · " + bytes(disk.free) + " free" : "Unavailable";
    el("network").textContent = network?.state === "ready" ?
        "↑ " + bytes(network.up) + "/s  ↓ " + bytes(network.down) + "/s" : fallback(network);
}

async function poll() {
    try {
        const response = await fetch("/api/tasks", {cache:"no-store"});
        if (!response.ok) throw Error();
        const frame = await response.json();
        if (stopped) return;
        reconcile(frame.tasks);
        meters(frame.system);
        el("warning").textContent = [frame.warning, frame.skipped ? "Some task records are unavailable." : ""].filter(Boolean).join(" ");
    } catch {
        meters();
        if (!stopped) el("warning").textContent = "Session list unavailable. Retrying…";
    } finally {
        if (!stopped) setTimeout(poll, 1500);
    }
}
el("retry").onclick = () => select(selected, true);
window.addEventListener("pagehide", () => { stopped = true; dispose(); });
window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
poll();
