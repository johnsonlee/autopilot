"use strict";
const el = id => document.getElementById(id);
let tasks = [], selected = "", conversation = null, stopped = false;
const rows = new Map();
// This inbox belongs to the shared supervisor, independent of any project or task.
const DIRECT = "@supervisor";
function chatLimit() {
    const capability = supervisor?.direct_capability;
    if (capability === "unavailable" || capability === "unverified") return capability;
    // Older APIs did not distinguish missing support from a failed probe.
    return supervisor?.state === "legacy" ? "unverified" : "";
}
let supervisor, directAttempt, directSending = false;

const prefs = {};
try { Object.assign(prefs, JSON.parse(localStorage.getItem("autopilot.console"))); } catch {}
function save() {
    try { localStorage.setItem("autopilot.console", JSON.stringify(prefs)); } catch {}
}
const media = matchMedia("(prefers-color-scheme: dark)");
function theme() {
    const mode = prefs.theme;
    const name = mode === "system" ? (media.matches ? "dark" : "light") : mode;
    document.documentElement.dataset.theme = name;
}
prefs.theme = ["system","light","dark"].includes(prefs.theme) ? prefs.theme : "dark";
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
const settings = el("settings"), mobileSettings = el("mobile-settings");
mobileSettings.hidden = true;
const settingsOpen = () => settings.open || !mobileSettings.hidden;
const taskPicker = el("task-picker");
const deleteDialog = el("delete-dialog");
const promptDialog = el("prompt-dialog");
const taskList = el("sidebar");
const inspector = el("inspector");
const details = el("details");
let phoneLayout = false, docked = false, section = "", opener = null;

// Keep the same message at the same height when a narrower column reflows.
function readingAnchor() {
    if (!conversation || activeTab !== "conversation") return null;
    const top = viewport.getBoundingClientRect().top;
    const row = [...messages.children].find(item => item.getBoundingClientRect().bottom > top);
    return {row, y:row?.getBoundingClientRect().top, bottom:nearBottom(), offset:viewport.scrollTop};
}
function restoreAnchor(anchor) {
    if (!anchor) return;
    if (anchor.bottom) viewport.scrollTop = viewport.scrollHeight;
    else if (anchor.row) viewport.scrollTop += anchor.row.getBoundingClientRect().top - anchor.y;
    else viewport.scrollTop = anchor.offset;
}
function layout() {
    const width = window.innerWidth;
    const collapsed = prefs.collapsed === true;
    const phone = width <= 700;
    const wide = width >= 1100;
    const side = wide && Boolean(section);
    if (conversation && docked !== wide) remember();
    const anchor = readingAnchor();
    const leftMax = clamp(width - (side ? 880 : 480), 210, 400);
    const left = clamp(preferred("width", Math.min(304,Math.round(width * .18))), 210, leftMax);
    const leftTrack = collapsed ? 52 : left;
    // Only the initial size has a cap. Reserve the visible separators and a
    // readable conversation when clamping a saved choice on smaller displays.
    const dividerWidth = 6, conversationMin = 500;
    const rightMax = width - leftTrack - (collapsed ? 1 : 2) * dividerWidth - conversationMin;
    const defaultRight = Math.min(620, Math.round(width * .24));
    const manual = preferred("detailsWidth." + selected, preferred("detailsWidth", defaultRight));
    const right = clamp(manual, 328, rightMax);
    const body = document.body;
    body.style.setProperty("--sidebar-width", leftTrack + "px");
    body.style.setProperty("--details-width", side ? right + "px" : "0px");
    body.dataset.collapsed = String(collapsed);
    body.dataset.docked = String(side);
    if (phoneLayout !== phone) {
        phoneLayout = phone;
        if (!phone && taskPicker.open) taskPicker.close();
        (phone ? taskPicker : el("conversation-list")).append(taskList);
    }
    const trigger = el("settings-toggle");
    trigger.setAttribute("aria-controls", phone ? "mobile-settings" : "settings");
    if (phone) trigger.removeAttribute("aria-haspopup");
    else trigger.setAttribute("aria-haspopup", "dialog");
    if (phone && settings.open) {
        settings.close();
        showSettings(settingsSection, true);
    }
    el("task-picker-toggle").hidden = !phone;
    el("inspector-divider").hidden = !side;
    details.setAttribute("aria-expanded", String(Boolean(section)));
    sidebarToggleState("toggle", "navigation", collapsed);
    for (const [id, label] of [["brief-link","Briefing"],["supervisor-link","Supervisor"],["settings-toggle","Settings"]])
        el(id).title = collapsed && !phone ? label : "";
    el("show-sidebar").checked = !collapsed;
    const showSystem = !(prefs.systemCollapsed ?? phone);
    el("show-system").checked = showSystem;
    el("system-toggle").setAttribute("aria-expanded", String(showSystem));
    el("system-panel").hidden = !showSystem;
    separatorRange("divider",210,leftMax,left);
    if (side) separatorRange("inspector-divider",328,rightMax,right);
    if (inspector.open && (!section || docked !== wide)) inspector.close();
    docked = wide;
    if (section && !inspector.open) {
        if (wide) inspector.show();
        else inspector.showModal();
    }
    fitConversations();
    restoreAnchor(anchor);
}
function sidebarToggleState(id, sidebar, collapsed) {
    const button = el(id);
    const title = (collapsed ? "Expand " : "Collapse ") + sidebar + " sidebar";
    button.setAttribute("aria-expanded", String(!collapsed));
    button.setAttribute("aria-label", title);
    button.title = title;
}

function showPanel(next, source = details) {
    if (!section) opener = source;
    section = next;
    queueAddress();
    const tracing = next === "activity";
    el("show-overview").setAttribute("aria-pressed", String(!tracing));
    el("show-activity").setAttribute("aria-pressed", String(tracing));
    el("overview").hidden = tracing;
    el("topic-bar").hidden = !tracing;
    activity.hidden = !tracing || Boolean(conversation.filter);
    el("topic-view").hidden = !tracing || !conversation.filter;
    layout();
    for (const row of conversation.rows.values())
        row.dataset.related = String(tracing && row.tags.includes(conversation.filter));
    if (tracing) el(conversation.filter ? "topic" : "show-activity").focus();
    else el("show-overview").focus();
    return tracing ? refreshActivity() : refreshDispatch();
}
function closePanel() {
    if (!section) return;
    section = "";
    queueAddress();
    for (const row of conversation.rows.values()) row.dataset.related = "false";
    layout();
    const target = opener?.isConnected && !opener.hidden ? opener : details;
    target.focus({preventScroll:true});
    opener = null;
}
details.onclick = () => section ? closePanel() : showPanel("overview");
el("close-details").onclick = closePanel;
el("show-overview").onclick = () => showPanel("overview");
el("show-activity").onclick = () => showPanel("activity");
for (const id of ["show-overview","show-activity"]) el(id).onkeydown = event => {
    if (!["ArrowLeft","ArrowRight","Home","End"].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === "Home" ? "overview" : event.key === "End" || id === "show-overview" ? "activity" : "overview";
    showPanel(next);
    el("show-" + next).focus();
};
inspector.oncancel = event => { event.preventDefault(); closePanel(); };
window.addEventListener("keydown", event => {
    if (event.key === "Escape" && section && docked && !settingsOpen() && !deleteDialog.open && !promptDialog.open && !event.defaultPrevented) closePanel();
});
window.addEventListener("resize", layout);
function preference(key, value) {
    prefs[key] = value;
    layout();
    save();
}
el("toggle").onclick = () => preference("collapsed", !prefs.collapsed);
el("system-toggle").onclick = () => preference("systemCollapsed", !el("system-panel").hidden);
el("show-sidebar").onchange = () => preference("collapsed", !el("show-sidebar").checked);
el("show-system").onchange = () => preference("systemCollapsed", !el("show-system").checked);
el("settings-close").onclick = el("done").onclick = () => settings.close();

const settingTitles = {appearance:"Appearance", layout:"Layout", account:"Telegram account", channels:"Channel posts"};
const settingPages = Object.keys(settingTitles);
let settingsSection = "";
function showSettings(page, restore = false) {
    const phone = !mobileSettings.hidden || phoneLayout;
    const open = settingsOpen();
    if (taskPicker.open) taskPicker.close();
    if (phone) {
        mobileSettings.hidden = false;
        el("settings-index").hidden = !!page;
        el("settings-heading").textContent = settingTitles[page] || "Settings";
        el("current-theme").textContent = prefs.theme[0].toUpperCase() + prefs.theme.slice(1);
        if (!open) mobileSettings.append(el("preferences"));
    } else {
        page ||= "appearance";
        if (!open) settings.showModal();
    }
    el("preferences").hidden = !page;
    for (const name of settingPages) {
        const selected = page === name;
        const tab = el("tab-" + name);
        tab.setAttribute("aria-selected", String(selected));
        tab.tabIndex = selected ? 0 : -1;
        const panel = el("settings-" + name);
        panel.hidden = !selected;
        if (phone) panel.removeAttribute("role");
        else panel.setAttribute("role", "tabpanel");
    }
    el("settings-location").textContent = page === "account" || page === "channels"
        ? "Saved on this computer" : "Saved in this browser";
    el("preferences").scrollTop = 0;
    if (!restore) {
        const replace = open && (!phone || Boolean(settingsSection));
        writeAddress(page ? "#settings/" + page : "#settings", replace, true);
    }
    settingsSection = page;
    (phone ? el("settings-heading") : el("tab-" + page)).focus();
    if (!open) return telegram.open();
}
function leaveSettings() {
    if (settings.open) settings.close();
    if (mobileSettings.hidden) return;
    mobileSettings.hidden = true;
    el("preferences").hidden = false;
    el("settings-body").append(el("preferences"));
    telegram.dismiss();
    el(phoneLayout ? "task-picker-toggle" : "settings-toggle").focus();
}
el("settings-toggle").onclick = () => showSettings("");
el("settings-back").onclick = () => {
    if (window.history.state?.settingsParent) return window.history.back();
    // The user may have followed a link directly to this section.
    if (settingsSection) {
        writeAddress("#settings", true);
        showSettings("", true);
    } else {
        leaveSettings();
        writeAddress(workspaceAddress(), true);
    }
};
window.addEventListener("keydown", event => {
    if (!mobileSettings.hidden && event.key === "Escape" && !event.defaultPrevented) {
        event.preventDefault();
        el("settings-back").onclick();
    }
});
settingPages.forEach((page, index) => {
    const tab = el("tab-" + page);
    tab.onclick = el("open-" + page).onclick = () => showSettings(page);
    tab.onkeydown = event => {
        const count = settingPages.length;
        const next = {Home:0, End:count - 1, ArrowDown:index + 1, ArrowUp:index - 1,
            ArrowLeft:index - 1, ArrowRight:index + 1}[event.key];
        if (next === undefined) return;
        event.preventDefault();
        showSettings(settingPages[(next + count) % count]);
    };
});

function telegramSettings() {
    const panel = el("telegram"), token = el("telegram-token"), link = el("telegram-link");
    const status = el("telegram-status"), error = el("telegram-error"), routing = el("telegram-routing");
    let ticket = "", timer, revision = 0;
    const channel = el("telegram-channel"), target = el("telegram-channel-target"), files = el("telegram-channel-files");
    const info = el("telegram-channel-info"), feedback = el("telegram-channel-result"), warning = el("telegram-channel-error");
    const project = el("telegram-channel-project"), assignment = el("telegram-channel-assignment");
    const mapping = el("telegram-channel-mapping"), actions = el("telegram-channel-active");
    let preview, destination, scope, channelData;

    async function post(body) {
        const response = await fetch("/api/telegram", {
            method:"POST", mode:"same-origin", redirect:"error", cache:"no-store",
            headers:{...headers, "Content-Type":"application/json"}, body:JSON.stringify(body),
            keepalive:body.action === "cancel",
            signal:typeof AbortSignal !== "undefined" ? AbortSignal.timeout?.(45000) : undefined
        });
        const data = await response.json();
        return response.ok ? data : {error:data.error || "Telegram request failed."};
    }
    function cancel(key) {
        if (key) post({action:"cancel", ticket:key}).catch(()=>{});
    }
    function busy(active) {
        panel.setAttribute("aria-busy", String(active));
        for (const name of ["token","continue","confirm","cancel","start","disconnect","retry"])
            el("telegram-" + name).disabled = active;
        for (const name of ["target","check","files","enable","cancel","test","disable","project","move","assignment","assign","back"])
            el("telegram-channel-" + name).disabled = active;
    }
    function option(value, label) {
        const item = node("option", label);
        item.value = value;
        return item;
    }
    function showChannel(data, paired) {
        channel.hidden = !paired;
        el("telegram-channel-unavailable").hidden = paired;
        el("telegram-channel-account").hidden = data.state === "loading";
        el("telegram-channel-hint").textContent = data.state === "loading" ? "Checking connection…"
            : data.error || "Connect a Telegram account to set up channel posts.";
        preview = destination = channelData = null;
        mapping.hidden = true;
        files.checked = false;
        target.value = feedback.textContent = "";
        warning.textContent = "";
        info.replaceChildren();
        project.replaceChildren();
        assignment.replaceChildren();
        const add = el("telegram-channel-add");
        add.removeAttribute("href");
        if (!paired) {
            scope = undefined;
            return;
        }
        const dedicated = data.project_channels || {};
        const bound = Object.keys(dedicated);
        const taken = new Set(bound.map(name => name.toLowerCase()));
        const free = (data.projects || []).filter(name => !taken.has(name.toLowerCase()));
        if (scope === undefined || scope && !bound.includes(scope) && !free.includes(scope))
            scope = data.channel ? "" : bound[0] || "";
        channelData = {...data, preview:undefined};
        project.append(option("", data.channel ? "Default · Enabled" : "Default"));
        for (const name of bound) project.append(option(name, name + " · Enabled"));
        for (const name of free) project.append(option(name, name));
        project.value = scope;
        destination = scope ? dedicated[scope] : data.channel;
        preview = data.preview;
        warning.textContent = destination?.detail || data.detail || "";
        el("telegram-channel-policy").textContent = (scope
            ? "Everyone in this channel can read this project’s task updates. No private or default channel copy."
            : "Everyone in this channel can read updates for tasks without a project channel. Private copies stay on.")
            + " Direct chats and RSI proposals stay private.";
        el("telegram-channel-move").hidden = !!scope || !free.length;
        assignment.append(option("", "Choose a project"));
        for (const name of free) assignment.append(option(name, name));
        assignment.value = "";
        if (/^[A-Za-z0-9_]{5,32}$/.test(data.username))
            add.href = "https://t.me/" + data.username + "?startchannel&admin=post_messages";
        const chat = destination || preview;
        el("telegram-channel-setup").hidden = !!chat;
        el("telegram-channel-preview").hidden = !preview;
        actions.hidden = !destination;
        if (!chat) return;
        info.append(node("bdi", chat.title));
        if (chat.username) info.append(document.createTextNode(" · "), node("bdi", "@" + chat.username));
        info.append(document.createTextNode(" · "), node("span", "ID " + chat.chat));
        feedback.textContent = preview ? "Verified · Bot can post" : "Enabled · " +
            (chat.files ? "Text, photos and files" : "Text only") + (chat.pending ? " · " + chat.pending + " queued" : "");
    }
    async function channelAction(action, params) {
        if (target.disabled) return;
        const request = ++revision;
        busy(true);
        warning.textContent = "";
        feedback.textContent = {check:"Checking channel…",enable:"Enabling…",test:"Sending…",disable:"Turning off…",move:"Moving…"}[action];
        const data = await post({action:"channel_" + action,...params}).catch(()=>({error:"Could not reach Autopilot."}));
        if (request !== revision || !settingsOpen()) return;
        busy(false);
        if (data?.error || !["connected","stopped","error"].includes(data?.state)) {
            feedback.textContent = "";
            warning.textContent = data?.error || "Reopen Settings to check the channel.";
            if (action === "enable") resetPreview();
            if (action === "check") target.focus();
        } else {
            if (action === "move") scope = params.project;
            render(data);
            if (action === "test") feedback.textContent = "Test post sent.";
            if (action === "disable") feedback.textContent = "Channel posts are off.";
            (action === "disable" ? target : info).focus();
        }
        channel.scrollIntoView?.({block:"nearest"});
    }
    function resetPreview() {
        preview = null;
        info.replaceChildren();
        files.checked = false;
        el("telegram-channel-setup").hidden = false;
        el("telegram-channel-preview").hidden = true;
        target.focus();
    }
    function render(data) {
        const {state, username, owner, topics} = data;
        const pairing = state === "pairing", confirm = state === "confirm";
        const stopped = state === "stopped" || state === "error";
        const connected = state === "connected" || stopped;
        const total = Object.keys(data.project_channels || {}).length + Number(!!data.channel);
        el("channel-count").textContent = connected ? total ? String(total) : "Off" : "";
        el("account-state").textContent = ({connected:"Connected",stopped:"Stopped",error:"Error",
            disconnected:"Not paired",pairing:"Pairing",confirm:"Pending"})[state] || "";
        showChannel(data, connected);
        panel.dataset.state = state;
        ticket = pairing || confirm ? data.ticket : "";
        el("telegram-pair").hidden = state !== "disconnected";
        el("telegram-confirm").hidden = !confirm;
        el("telegram-cancel").hidden = !ticket;
        el("telegram-start").hidden = !stopped;
        el("telegram-disconnect").hidden = !connected;
        el("telegram-retry").hidden = state !== "unavailable";
        el("telegram-access").hidden = !confirm;
        link.hidden = !pairing;
        if (pairing) link.href = data.link;
        else link.removeAttribute("href");
        routing.hidden = !confirm && !connected;
        routing.textContent = routing.hidden ? "" : topics
            ? "Each task has its own topic. Use the main chat for Supervisor."
            : "Reply to a task update to message that task. Other messages go to Supervisor.";
        if (!routing.hidden) routing.textContent += " Send photos and files up to 20 MB.";
        error.textContent = data.error || data.detail || "";
        if (connected) {
            const label = {error:"Connection error",stopped:"Stopped",connected:"Connected"}[state];
            status.textContent = label + " · @" + username + " · Account " + owner;
        } else if (confirm) {
            // Keep a right-to-left display name separate from the verified numerical ID.
            status.replaceChildren(document.createTextNode("Approve "), node("bdi", data.account),
                document.createTextNode(" (ID " + owner + ") for @" + username + "?"));
        } else if (pairing) status.textContent = "Tap Start in @" + username + ", then return here within 5 minutes.";
        else if (state === "disconnected") status.textContent = "Connect a bot to message Supervisor from Telegram.";
        else status.textContent = state === "loading" ? "Checking connection…" : "";
    }
    async function update(action) {
        const request = ++revision;
        window.clearTimeout(timer);
        const body = {action};
        if (action === "pair") {
            body.token = token.value.trim();
            token.value = "";
        } else if (ticket) body.ticket = ticket;
        if (action === "cancel" || action === "confirm") ticket = "";
        const polling = action === "poll";
        if (!polling) busy(true);
        if (action === "cancel") link.removeAttribute("href");
        const data = await post(body).catch(()=>({error:"Could not reach Autopilot. Try again."}));
        // A late response must never reopen pairing or approve a different account.
        if (request !== revision || !settingsOpen()) {
            if (action === "pair") cancel(data?.ticket);
            return;
        }
        if (!polling) busy(false);
        const match = /^https:\/\/t\.me\/([A-Za-z0-9_]{5,32})\?start=[A-Za-z0-9_-]{1,64}$/.exec(data?.link);
        const valid = polling || action === "pair"
            ? data?.ticket && (!polling || data.ticket === ticket) &&
                (data.state === "pairing" && match && match[1] === data.username ||
                polling && data.state === "confirm" && Number.isSafeInteger(data.owner) && data.owner > 0)
            : ["disconnected","connected","stopped","error"].includes(data?.state);
        if (!valid) {
            if (action !== "cancel") cancel(body.ticket || data?.ticket);
            render({state:action === "pair" ? "disconnected" : "unavailable",
                error:data?.error || "Invalid Telegram response. Try again."});
            (action === "pair" ? token : el("telegram-retry")).focus();
            return;
        }
        // Avoid repeating the same live-region announcement every time we poll.
        if (!polling || data.state !== "pairing") render(data);
        if (data.state === "pairing") {
            if (!polling) link.focus();
            timer = window.setTimeout(()=>request === revision && update("poll"), 2500);
        } else if (data.state === "confirm" || action !== "status") {
            (data.state === "disconnected" ? token : status).focus();
            (data.state === "confirm" ? el("telegram-actions") : panel).scrollIntoView?.({block:"nearest"});
        }
    }
    function dismiss() {
        revision++;
        window.clearTimeout(timer);
        token.value = "";
        cancel(ticket);
        render({state:"loading"});
    }
    function open() {
        render({state:"loading"});
        return update("status");
    }
    settings.onclose = () => {
        if (settingsOpen()) return;
        dismiss();
        if (!isSettingsLink()) return;
        if (window.history.state?.settingsParent) window.history.back();
        else writeAddress(workspaceAddress(), true);
    };
    window.addEventListener("pagehide", dismiss);
    el("telegram-channel-account").onclick = () => showSettings("account");
    project.onchange = () => {
        scope = project.value;
        showChannel(channelData, true);
    };
    el("telegram-channel-move").onclick = () => {
        actions.hidden = true;
        mapping.hidden = false;
        assignment.focus();
    };
    el("telegram-channel-back").onclick = () => {
        showChannel(channelData, true);
        el("telegram-channel-move").focus();
    };
    mapping.onsubmit = event => {
        event.preventDefault();
        if (assignment.value) return channelAction("move", {version:destination.version,project:assignment.value});
    };
    el("telegram-channel-form").onsubmit = event => {
        event.preventDefault();
        if (target.value.trim()) return channelAction("check", {target:target.value.trim(),project:scope || undefined});
        target.focus();
    };
    el("telegram-channel-cancel").onclick = () => {
        feedback.textContent = warning.textContent = "";
        resetPreview();
    };
    el("telegram-channel-enable").onclick = () => channelAction("enable", {ticket:preview.ticket,files:files.checked});
    for (const action of ["test","disable"])
        el("telegram-channel-" + action).onclick = () => channelAction(action, {version:destination.version});
    el("telegram-pair").onsubmit = event => {
        event.preventDefault();
        if (token.disabled) return;
        if (token.value.trim()) return update("pair");
        token.value = "";
        token.focus();
    };
    for (const action of ["confirm","cancel","disconnect","start","retry"])
        el("telegram-" + action).onclick = () => update(action === "retry" ? "status" : action);
    return {open, dismiss};
}
const telegram = telegramSettings();

el("task-picker-toggle").onclick = () => taskPicker.showModal();
el("task-picker-close").onclick = () => taskPicker.close();
// Filtering the project tree never changes the selected conversation or reads an inbox.
const directory = new Map();
const search = el("search");
function filterList() {
    const query = search.value.trim().toLowerCase();
    let found = false;
    for (const row of rows.values()) row.hidden = !row.searchText.includes(query);
    for (const item of directory.values()) {
        const visible = Array.from(item.list.children).some(row => !row.hidden);
        item.group.hidden = !visible;
        if (!visible) continue;
        found = true;
        if (!query) item.filteredFold = "";
        const expanded = query ? item.filteredFold !== query : expandedProjects.has(item.name);
        item.setExpanded(expanded);
    }
    el("search-empty").hidden = !query || found;
}
search.oninput = () => {
    filterList();
    el("project-scroll").scrollTop = 0;
};
search.onkeydown = event => {
    if (!search.value.trim() || !["Enter","Escape"].includes(event.key) || event.isComposing) return;
    event.preventDefault();
    if (event.key === "Escape") {
        search.value = "";
        filterList();
        return;
    }
    const first = [...directory.values()].find(item => !item.group.hidden);
    if (!first) return;
    const match = Array.from(first.list.children).find(row => !row.hidden);
    if (!match) return;
    if (match.dataset.closed !== "true") {
        if (first.label.toLowerCase().includes(search.value.trim().toLowerCase())) return first.button.onclick();
        const task = first.tasks.find(task => task.id === match.dataset.task);
        if (Number.isInteger(task?.worker_messages)) return openHome(true, task.id, first.name);
    }
    // A result without a shared channel needs an explicit click to read its private inbox.
    first.filteredFold = "";
    first.setExpanded(true);
    match.firstElementChild.focus();
};
function resizePanel(id, pref, direction) {
    const bar = el(id);
    function set(value) {
        const key = direction === -1 ? pref + "." + selected : pref;
        prefs[key] = clamp(Math.round(value), Number(bar.getAttribute("aria-valuemin")), Number(bar.getAttribute("aria-valuemax")));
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
resizePanel("inspector-divider","detailsWidth",-1);

let activeTab = "conversation", reportKey = "", reportRequest = null;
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
    else if (activeTab === "report" && !reportRequest) loadReport(task);
}
const workspaceTabs = ["conversation", "report"];
function activateTab(name, nextTask = selected) {
    if (activeTab === name) return;
    if (conversation && activeTab === "conversation") {
        conversation.scrollOffset = viewport.scrollTop;
        conversation.followLatest = nearBottom();
    }
    closePanel();
    activeTab = name;
    queueAddress();
    for (const tab of workspaceTabs) {
        const current = tab === name;
        const button = el(tab + "-tab");
        button.setAttribute("aria-selected", String(current));
        button.tabIndex = current ? 0 : -1;
        el(tab + "-panel").hidden = !current;
    }
    if (name === "report") syncReport(tasks.find(t => t.id === nextTask));
    // A jump from a report to another conversation must not read the old inbox.
    else if (conversation && nextTask === selected) {
        viewport.scrollTop = conversation.followLatest ? viewport.scrollHeight : conversation.scrollOffset;
        refreshMessages();
    }
}
for (const name of workspaceTabs) {
    const button = el(name + "-tab");
    button.onclick = () => activateTab(name);
    button.onkeydown = event => {
        const other = name === "conversation" ? "report" : "conversation";
        const next = {ArrowLeft:other,ArrowRight:other,
                      Home:"conversation",End:"report"}[event.key];
        if (!next) return;
        event.preventDefault();
        activateTab(next);
        el(next + "-tab").focus();
    };
}
el("report-refresh").onclick = () => syncReport(tasks.find(t => t.id === selected),true);

function status(text, state, message = "") {
    const indicator = el("status");
    if (indicator.textContent !== text) indicator.textContent = text;
    indicator.dataset.state = state;
    if (el("empty").textContent !== message) el("empty").textContent = message;
    el("empty").hidden = !message;
    el("connection-notice").hidden = state !== "lost" || !selected;
}

const headers = {"X-Autopilot-Console": "1"};
const viewport = el("viewport");
const messages = el("messages");
const drafts = new Map();
function placeSupervisorNotice() {
    const notice = el("supervisor-notice");
    const empty = conversation?.id === DIRECT && !conversation.rows.size && chatLimit();
    const host = el(empty ? "chat-prompt" : "compose");
    if (notice.parentNode !== host) {
        if (empty) host.append(notice);
        else host.prepend(notice);
    }
}
function transcriptStatus(thread) {
    if (thread.id === DIRECT) placeSupervisorNotice();
    const prompt = thread.id === DIRECT ?
        (chatLimit() || !supervisor ? "" : "How can I help?") :
        "Start a conversation with your supervisor.";
    status("Conversation connected", "attached", thread.rows.size ? "" : prompt);
}
function endpoint(task) {
    return task === DIRECT ? "/api/supervisor/messages" : "/api/messages/" + encodeURIComponent(task);
}

function showSupervisor(info) {
    supervisor = info;
    const button = el("supervisor-link");
    const unread = info?.unread || 0;
    button.setAttribute("aria-label", "Supervisor" + (unread ? " · " + unread + " unread" : ""));
    el("supervisor-unread").textContent = String(unread);
    el("supervisor-unread").hidden = !unread;
}
const directBlocked = () => directSending || !supervisor || Boolean(chatLimit());
function supervisorStatus() {
    const state = supervisor?.state || "unknown";
    const limit = chatLimit();
    const notice = el("supervisor-notice");
    placeSupervisorNotice();
    const detail = limit && !supervisor?.direct_capability ? "Direct messaging support is unverified." :
        supervisor?.detail || (state === "unknown" ? "Supervisor availability is unknown." : "");
    if (conversation?.id === DIRECT && !conversation.rows.size && el("status").dataset.state === "attached")
        transcriptStatus(conversation);
    if (notice.textContent !== detail) notice.textContent = detail;
    notice.hidden = !detail;
    el("send").disabled = directBlocked();
    const restricted = !supervisor || Boolean(limit);
    el("draft-only").hidden = !restricted;
    el("draft-only").title = restricted ? detail : "";
    el("priority-control").hidden = el("send").hidden = restricted;
    if (restricted) el("draft").setAttribute("aria-describedby","supervisor-notice");
    else el("draft").removeAttribute("aria-describedby");
}

// A failed request keeps its key until confirmed, including a same-tab reload.
function requestKey(content, priority) {
    if (directAttempt?.content !== content || directAttempt.priority !== priority)
        directAttempt = {content, priority, key:crypto.randomUUID()};
    return directAttempt.key;
}

// Only the server can confirm a task ID in a reply. The task list can be one
// poll behind the message, so refresh it before opening a newly created task.
function updateTaskLinks(article, item) {
    const ids = item.sender === "supervisor" ? item.tasks || [] : [];
    const key = ids.join(" ");
    if ((article.dataset.tasks || "") === key) return;
    article.dataset.tasks = key;
    article.querySelector(".task-links")?.remove();
    if (!ids.length) return;
    const links = node("div", "", "task-links");
    for (const id of ids) {
        const link = node("button", "Open task " + id, "action task-link");
        link.type = "button";
        link.onclick = async () => {
            const thread = conversation;
            if (!tasks.some(t => t.id === id)) await refreshTasks().catch(() => {});
            if (conversation !== thread) return;
            if (tasks.some(t => t.id === id)) openConversation(id, "read");
            else el("send-error").textContent = "Task " + id + " is not listed. It may be closed or deleted.";
        };
        links.append(link);
    }
    article.append(links);
}

const svgNamespace = "http://www.w3.org/2000/svg";
function updateReceipt(receipt, item) {
    const state = item.status === "read" ? "read" : item.sender === "user" ? "sent" : "unread";
    if (receipt.dataset.state === state) return;
    const label = state === "read" ? (item.sender === "user" ? "Read by supervisor" : "Read")
        : state === "sent" ? (item.task_id === DIRECT ? "Saved in Supervisor inbox" : "Sent") : "Unread";
    receipt.dataset.state = state;
    receipt.title = label;
    receipt.setAttribute("aria-label", label);
    receipt.firstElementChild.firstElementChild.setAttribute("href", "#i-" + state);
}

function roleIcon(role) {
    const icon = document.createElementNS(svgNamespace, "svg");
    icon.setAttribute("aria-hidden", "true");
    const use = document.createElementNS(svgNamespace, "use");
    if (role === "supervisor") icon.setAttribute("class", "supervisor-mark");
    const names = {monitor:"metrics", project:"project", assistant:"agents", inner:"code", user:"user", supervisor:"supervisor", Todo:"report", Obstacle:"alert", Conversation:"chat", Delete:"trash", Closed:"archive", Download:"download"};
    use.setAttribute("href", "#i-" + names[role]);
    icon.append(use);
    return icon;
}

// Masking can make distinct sources look equal and turn a URL into a different destination.
const redaction = /\[REDACTED(?:\]|:)/i;

// A deliberately small, DOM-only Markdown dialect. No HTML parser, embedded
// resources, dynamic element names from messages, or remote dependencies.
function inline(parent, text, nested = false) {
    const tokens = /(`{1,4})([^`\n]+)\1|(!?)\[([^\]\n]{1,512})\]\(([^\s()]+)\)|(\*\*|__)([^\n]+?)\6/g;
    let cursor = 0;
    const plain = value => { if (value) parent.append(document.createTextNode(value)); };
    for (const match of text.matchAll(tokens)) {
        plain(text.slice(cursor,match.index));
        const [raw, tick, code, image, caption, target, bold, value] = match;
        if (tick) parent.append(node("code",code));
        else if (bold && !nested) {
            const strong = node("strong");
            inline(strong,value,true);
            parent.append(strong);
        } else if (target && !image && !redaction.test(raw) &&
                /^https?:\/\/[^\/]/i.test(target) && !/[\\\u0000-\u001f\u007f]/.test(target)) {
            try {
                const url = new URL(target);
                if (url.username || url.password) throw Error();
                const link = node("a",caption || url.hostname);
                link.href = url.href;
                link.target = "_blank";
                link.rel = "noopener noreferrer";
                link.title = url.href;
                parent.append(link);
            } catch { plain(raw); }
        } else plain(raw);
        cursor = match.index + raw.length;
    }
    plain(text.slice(cursor));
    return parent;
}

function markdown(source, finalBullet) {
    const content = node("div","","markdown");
    const lines = source.replace(/\r\n?/g,"\n").split("\n");
    const fence = /^ {0,3}(`{3,}|~{3,})/;
    const heading = /^ {0,3}(#{1,6})\s+(.+)$/;
    const bullet = /^\s*([-+*]|\d+[.)])\s+(.+)$/;
    const quote = /^ {0,3}> ?/;
    const cells = line => line.trim().replace(/^\||\|$/g,"").split(/(?<!\\)\|/).map(s=>s.trim().replace(/\\\|/g,"|"));
    function tableAt(i) {
        if (!lines[i].includes("|") || !lines[i+1]?.includes("|")) return false;
        const rule = cells(lines[i+1]);
        return rule.length === cells(lines[i]).length && rule.every(c=>/^:?-{3,}:?$/.test(c));
    }
    for (let i=0; i<lines.length;) {
        const line = lines[i];
        if (!line.trim()) { i++; continue; }
        const start = line.match(fence);
        const title = line.match(heading);
        const first = line.match(bullet);
        if (start) {
            const close = new RegExp("^ {0,3}"+start[1][0]+"{"+start[1].length+",}\\s*$");
            const from = ++i;
            while (i<lines.length && !close.test(lines[i])) i++;
            const block = node("pre");
            block.tabIndex = 0;
            block.append(node("code",lines.slice(from,i).join("\n")));
            content.append(block);
            i++;
        } else if (title) {
            content.append(inline(node("h"+title[1].length),title[2]));
            i++;
        } else if (quote.test(line)) {
            const parts = [];
            while (i<lines.length && quote.test(lines[i])) parts.push(lines[i++].replace(quote,""));
            content.append(inline(node("blockquote"),parts.join("\n")));
        } else if (first) {
            const ordered = /^\d/.test(first[1]);
            const list = node(ordered ? "ol" : "ul");
            if (ordered) list.start = parseInt(first[1],10);
            while (i<lines.length) {
                const part = lines[i].match(bullet);
                if (!part || /^\d/.test(part[1]) !== ordered) break;
                // Only recognize a generated footer in a real list, never inside code.
                if (finalBullet && i === lines.length - 1 && part[1] === "-") {
                    const footer = finalBullet(part[2]);
                    if (footer) {
                        if (list.children.length) content.append(list);
                        content.append(footer);
                        return content;
                    }
                }
                const item = node("li");
                const task = part[2].match(/^\[([ xX])\]\s+(.*)$/);
                if (task) {
                    item.className = "task-line";
                    const check = node("input");
                    check.type = "checkbox";
                    check.checked = task[1] !== " ";
                    check.disabled = true;
                    check.setAttribute("aria-label",task[2]);
                    item.append(check);
                }
                list.append(inline(item,task ? task[2] : part[2]));
                i++;
            }
            content.append(list);
        } else if (tableAt(i)) {
            const scroll = node("div","","table-scroll");
            scroll.tabIndex = 0;
            const table = node("table");
            const addRow = (values,tag) => {
                const tr = node("tr");
                for (const value of values) tr.append(inline(node(tag),value));
                table.append(tr);
            };
            addRow(cells(line),"th");
            i+=2;
            while (i<lines.length && lines[i].includes("|") && !fence.test(lines[i])) addRow(cells(lines[i++]),"td");
            scroll.append(table);
            content.append(scroll);
        } else {
            const from = i++;
            while (i<lines.length && lines[i].trim() && ![fence,heading,quote,bullet].some(re=>re.test(lines[i])) && !tableAt(i)) i++;
            content.append(inline(node("p"),lines.slice(from,i).join("\n")));
        }
    }
    return content;
}

function copyAction(source, label = redaction.test(source) ? "Copy redacted Markdown" : "Copy original Markdown") {
    const action = node("button","","copy-source");
    action.type = "button";
    action.title = label;
    action.setAttribute("aria-label", action.title);
    const icon = document.createElementNS(svgNamespace,"svg");
    icon.setAttribute("aria-hidden","true");
    const use = document.createElementNS(svgNamespace,"use");
    use.setAttribute("href","#i-copy");
    icon.append(use);
    const feedback = node("span", "", "sr");
    feedback.setAttribute("role","status");
    action.append(icon,feedback);
    let clear;
    action.onclick = async () => {
        window.clearTimeout(clear);
        try {
            await navigator.clipboard.writeText(source);
            feedback.textContent = "Copied";
        } catch {
            feedback.textContent = "Copy failed";
        }
        use.setAttribute("href", feedback.textContent === "Copied" ? "#i-check" : "#i-alert");
        action.title = feedback.textContent;
        clear = window.setTimeout(()=>{
            feedback.textContent = "";
            use.setAttribute("href","#i-copy");
            action.title = label;
        },1800);
    };
    return action;
}

function excerptText(block) {
    if (!block.children?.length) return block.textContent;
    const join = ["UL","OL","TABLE"].includes(block.tagName) ? "\n" : block.tagName === "TR" ? "  " : "";
    return Array.from(block.childNodes || block.children, excerptText).join(join);
}
// Interpret only protocol prefixes from their producers. Keep user text,
// embedded examples and copy sources intact.
function updateText(sender, source, event) {
    const shared = sender === "user" && source.startsWith("[shared with worker] ");
    if (sender !== "supervisor" && sender !== "inner" && !shared) return {text:source};
    const parts = topicPrefix(shared ? source.slice("[shared with worker] ".length) : source);
    if (shared) return {text:parts.text, label:"Shared with worker"};
    const capacity = /^\[capacity:([0-9a-f]{32})\]\s+(.+)$/s.exec(parts.text);
    if (capacity) {
        const [,id,request] = capacity;
        const reply = /^(applied|blocked) jobs=(\d+)\b\s*(.*)$/s.exec(request);
        if (sender === "inner" && reply) {
            const tail = topicPrefix(reply[3]);
            const count = reply[2] + " heavy job" + (reply[2] === "1" ? "" : "s");
            const text = [reply[1] === "blocked" ? "Blocked" : "Limit applied",count,...tail.topics,tail.text]
                .filter(Boolean).join(" · ");
            const report = /^applied jobs=\d{1,5}$/.test(request);
            return {label:"Workload", text, summary:report ? "Confirmed · " + count : undefined};
        }
        const text = request.replaceAll("[capacity:" + id + "]", "the request ID");
        return {label:"Workload", text, summary:sender === "supervisor" && workloadSummary(event)};
    }
    const match = /^\[(decision|needs-user|verification|result|wait-ci|blocker|blocked|urgent|high)\]\s+(.+)$/is.exec(parts.text);
    if (!match) return {text:parts.text};
    const label = {decision:"Decision", "needs-user":"Needs you", verification:"Verification",
        result:"Result", "wait-ci":"Waiting for CI", blocker:"Blocked", blocked:"Blocked",
        high:"High", urgent:"Urgent"}[match[1].toLowerCase()];
    return {text:topicPrefix(match[2]).text, label};
}

// A supervisor order is distinct from a worker report of compliance.
function workloadSummary(event) {
    if (event?.workload === "hold") return "Pause new heavy jobs";
    if (event?.workload === "serial") return "One heavy job at a time, single-threaded";
    if (event?.workload === "release" && Number.isSafeInteger(event.delay) && event.delay >= 0)
        return "Resume heavy work gradually" + (event.delay ? " after " + event.delay + "s" : "");
}

// An assessment is a numbered part of a round. Keep the original message
// for copy and exact-repeat checks, and present the same verdict as Overview.
function acceptanceUpdate(sender, text) {
    if (sender !== "supervisor") return;
    const parts = /^\[acceptance:([1-9]\d*):([1-9]\d*)\]\s*(\{[\s\S]*)$/.exec(text);
    if (!parts) return;
    const [,round,criterion,report] = parts;
    const {field, status, scoped, ratio} = assessment({report});
    const read = key => updateText("supervisor", field(key)).text;
    if (!scoped) return {round, status:"Unverified", heading:"Criterion " + criterion + " · Unverified",
        summary:field("scope") === "pr" ? "PR evidence only" : "No valid assessment for this round.",
        detail:read("evidence") ? ["Evidence · " + read("evidence")] : []};
    const lead = status === "Met" ? "evidence" : status === "Unverified" ? "pending" : "gap";
    const detail = [["gap","Gap"],["pending","To verify"],["evidence","Evidence"],
        ["fix","Remedy"],["retest","Recheck"]].filter(([key]) => key !== lead && read(key))
        .map(([key,label]) => label + " · " + read(key));
    const heading = "Criterion " + criterion + " · " + status + (ratio ? " " + ratio.value : "");
    return {round, status, heading, summary:read(lead), detail};
}

function assessmentBody(review, activityKey) {
    const body = node("div", "", "assessment");
    body.dataset.result = review.status;
    const round = activityKey ? "Round " + review.round + " · " : "";
    body.append(node("strong", round + review.heading));
    if (review.summary) body.append(inline(node("p"), review.summary));
    if (review.detail.length) {
        const more = node("details");
        more.append(node("summary", "Details"), ...review.detail.map(text => inline(node("p"), text)));
        if (activityKey) rememberToggle(more, conversation.expanded, activityKey);
        body.append(more);
    }
    return body;
}

function messageBody(row, text, topics, event) {
    const update = updateText(row.dataset.sender, text, event);
    const review = acceptanceUpdate(row.dataset.sender, update.text);
    if (review) {
        row.eventLabel = "Acceptance · Round " + review.round;
        row.reviewRound = review.round;
        return assessmentBody(review);
    }
    // Routine scheduling events belong on one line. Keep alerts, custom
    // directions and worker replies with additional context as messages.
    if (update.summary && event && event.priority !== 3 && !topics.length) {
        row.dataset.workload = "true";
        row.repeat.header.replaceChildren(row.repeat.time);
        return node("p", roles[event.sender] + " · " + update.summary, "workload");
    }
    const topic = topics.find(name => name !== unassigned);
    row.eventTopic = topic;
    row.eventLabel = topic || update.label;
    if (update.label) row.repeat.header.append(node("span", update.label, "update-label"));
    const body = markdown(update.text);
    // Keep assignments, decisions, results and priority alerts in full.
    const important = /\[(?:decision|needs-user|blocked|blocker|result|verification|acceptance(?::\d+:\d+)?|high|urgent)\]/i.test(text) ||
        /？|\?(?=\s|$)/.test(text);
    if (row.repeat && (row.repeat.priority ?? 1) < 2 && !important) row.messageLayout = {body};
    return body;
}

function messageDisclosure(body) {
    // Native disclosure keeps the complete Markdown searchable and prevents
    // hidden links or code panels from receiving focus before expansion.
    const disclosure = node("details", "", "message-detail");
    const summary = node("summary");
    const preview = Array.from(body.children, excerptText).join("\n").trim();
    const excerpt = preview.match(/^.{0,1024}/su)[0];
    summary.append(node("span", excerpt + (excerpt.length < preview.length ? "…" : ""), "message-excerpt"),
        node("span", "Show more", "message-expand"), node("span", "Show less", "message-collapse"));
    summary.onclick = () => {
        if (!disclosure.open) return;
        // Shrinking a long message must not leave the reader several messages below it.
        const view = disclosure.closest("#viewport,#channel-view");
        const bottom = summary.getBoundingClientRect().bottom;
        window.requestAnimationFrame(() => {
            if (view && !disclosure.open && view.contains(disclosure))
                view.scrollTop += summary.getBoundingClientRect().bottom - bottom;
        });
    };
    disclosure.append(summary);
    return disclosure;
}

// Measure the rendered Markdown at its full column width. On a width or
// font change, expose closed bodies for a single batched layout before paint.
let messageFontVersion = 0;
function fitMessages(list) {
    const width = list.clientWidth;
    if (!width) return;
    const pending = [];
    for (const row of list.children) {
        const item = row.messageLayout;
        if (!item || row.hidden || (item.width === width && item.font === messageFontVersion)) continue;
        item.width = width;
        item.font = messageFontVersion;
        if (item.detail) {
            item.open = item.detail.open;
            item.detail.open = true;
        }
        pending.push(row);
    }
    for (const {messageLayout:item} of pending) {
        const line = parseFloat(window.getComputedStyle(item.body).lineHeight);
        item.long = item.body.getBoundingClientRect().height > line * 6 + 1;
    }
    const focus = document.activeElement;
    let restoreFocus;
    for (const row of pending) {
        const item = row.messageLayout;
        const {body, detail} = item;
        const focused = body.contains(focus);
        if (item.long) {
            if (!detail) {
                item.detail = messageDisclosure(body);
                row.insertBefore(item.detail, body);
                item.detail.append(body);
                if (focused) restoreFocus = focus === body ? item.detail.firstElementChild : focus;
            }
            item.detail.open = Boolean(item.open || (focused && focus !== body));
        } else if (detail) {
            if (focused) restoreFocus = focus;
            else if (detail.contains(focus)) {
                body.tabIndex = -1;
                restoreFocus = body;
            }
            row.insertBefore(body, detail);
            detail.remove();
            item.detail = null;
        }
    }
    restoreFocus?.focus({preventScroll:true});
}

function fitConversations() {
    fitMessages(messages);
    fitMessages(el("channel-log"));
}
if (window.ResizeObserver) {
    const observer = new window.ResizeObserver(fitConversations);
    observer.observe(viewport);
    observer.observe(el("channel-view"));
}
document.fonts?.addEventListener("loadingdone", () => {
    messageFontVersion++;
    fitConversations();
});

const messageTime = new Intl.DateTimeFormat([], {hour:"2-digit", minute:"2-digit", hourCycle:"h23"});
const messageSeconds = new Intl.DateTimeFormat([], {hour:"2-digit", minute:"2-digit", second:"2-digit", hourCycle:"h23"});

// Keep a DOM row for every original message, with its own timestamp, copy
// action, topics and receipt. Never infer equality from rendered Markdown.
function repeatSource(row, text, priority, at, header, time, receipt) {
    // Withheld rows are a run of placeholders, never proof of equal source text.
    const withheld = !receipt && row.dataset.sender !== "user" && text === "Content withheld";
    const opaque = !text || redaction.test(text) ||
        (receipt && row.dataset.sender === "user" && text.startsWith("[shared with worker] "));
    const day = new Date(at * 1000).toLocaleDateString();
    row.repeat = {text:opaque ? null : text, withheld, priority, at, day, header, time, receipt};
    time.textContent = messageTime.format(at * 1000);
    time.title = day + " " + messageSeconds.format(at * 1000);
}

function markMessageGroup(row, label, previous) {
    const item = row.repeat;
    row.dataset.continued = String(Boolean(previous));
    row.dataset.follow = String(previous?.dataset.sender === row.dataset.sender);
    // Identically timed criteria share a visible time. Preserve the full time on
    // each heading and keep a separate header for a priority or receipt.
    if (row.reviewRound) {
        row.dataset.sameTime = String(previous?.reviewRound === row.reviewRound &&
            Math.floor(previous.repeat.at / 60) === Math.floor(item.at / 60));
        row.querySelector(".assessment").title = item.time.title;
    }
    if (!label) {
        item.divider?.remove();
        item.divider = null;
        return;
    }
    if (!item.divider) {
        item.divider = node("span", "", "message-break");
        item.divider.setAttribute("role", "heading");
        item.divider.setAttribute("aria-level", "3");
        item.header.prepend(item.divider);
    }
    if (item.divider.title !== label) {
        item.divider.replaceChildren(node("span", label));
        item.divider.setAttribute("aria-label", label);
        item.divider.title = label;
    }
}

// Recompute boundaries on older pages and late inserts without moving rows,
// replacing disclosures or changing message IDs. A repeat run is one entry.
function groupMessages(runs) {
    // Group consecutive criteria by round, even across a quarter-hour boundary.
    // Ordinary topics use fixed time slots so loading older pages is stable.
    const slot = item => Math.floor(item.at / 900);
    let previous;
    for (let i = 0; i < runs.length;) {
        const row = runs[i][0], first = row.repeat;
        const label = [];
        if (!previous || first.day !== previous.day)
            label.push(new Date(first.at * 1000).toLocaleDateString([], {weekday:"short", month:"short", day:"numeric", year:"numeric"}));
        else if (!row.dataset.workload && first.at - previous.at >= 45 * 60) label.push(age(first.at - previous.at) + " later");
        const start = i;
        let last;
        do {
            const run = runs[i++];
            previous = run.at(-1).repeat;
            for (const item of run) {
                if (last) markMessageGroup(item, "", last);
                last = item;
            }
        } while (row.eventLabel && runs[i]?.[0].eventLabel === row.eventLabel &&
                 row.reviewRound === runs[i][0].reviewRound &&
                 (row.reviewRound ? previous.day === runs[i][0].repeat.day &&
                    runs[i][0].repeat.at - previous.at < 15 * 60 : slot(first) === slot(runs[i][0].repeat)));
        if (row.reviewRound) label.push(row.eventLabel);
        else if (i - start > 1) {
            const from = first.time.textContent, to = previous.time.textContent;
            label.push(from === to ? from : from + " – " + to);
            if (!row.eventTopic) label.push(row.eventLabel);
            label.push((i - start) + " updates");
        }
        markMessageGroup(row, label.join(" · "));
    }
}

// Keep the latest scheduling event in place. An ordinary post, a blocker,
// a custom instruction or a date change always ends the sequence.
function foldWorkload(group, list) {
    const latest = group.at(-1), first = group[0];
    const divider = first.repeat.divider;
    for (const row of group) {
        row.hidden = false;
        if (row !== latest || group.length < 3) {
            row.historyButton?.remove();
            row.historyButton = null;
        }
    }
    if (group.length < 3) return;
    const button = latest.historyButton ??= node("button","","workload-history");
    if (!button.parentNode) latest.append(button);
    const toggle = open => {
        for (const row of group) {
            row.historyOpen = open;
            row.hidden = !open && row !== latest;
        }
        if (divider) (open ? first : latest).repeat.header.prepend(divider);
        button.setAttribute("aria-expanded",String(open));
        button.textContent = open ? "Show less" : "Show " + (group.length - 1) + " earlier workload updates";
    };
    button.onclick = () => {
        const view = list.parentNode;
        const before = button.getBoundingClientRect().bottom;
        toggle(!latest.historyOpen);
        if (view) view.scrollTop += button.getBoundingClientRect().bottom - before;
    };
    toggle(group.some(row => row.historyOpen || (row !== latest && row.contains(document.activeElement))));
}

function foldMessages(list) {
    const groups = [];
    for (const row of list.children) {
        const prev = groups.at(-1)?.[0];
        const {text, priority} = row.repeat;
        if (row.dataset.workload && prev?.dataset.workload && prev.repeat.day === row.repeat.day)
            groups.at(-1).push(row);
        else if (text && prev && !row.dataset.workload && !prev.dataset.workload && row.dataset.sender === prev.dataset.sender &&
                priority === prev.repeat.priority && text === prev.repeat.text) groups.at(-1).push(row);
        else groups.push([row]);
    }
    for (const group of groups) {
        if (group[0].dataset.workload) continue;
        const first = group[0].repeat;
        const count = group.length;
        for (const row of group) {
            // Prepending an older page may move the start of a run. An insert
            // between previously adjacent posts may also split the run.
            const item = row.repeat;
            if (item.button && (item !== first || count === 1)) {
                item.button.remove();
                item.button = null;
                item.time.hidden = false;
                if (item.receipt) item.receipt.hidden = false;
            }
        }
        group[0].hidden = false;
        if (count === 1) continue;
        if (!first.button) {
            first.button = node("button","","repeat-toggle");
            first.button.type = "button";
            first.header.append(first.button);
        }
        const last = group.at(-1).repeat;
        const clock = item => first.day === last.day ? messageSeconds.format(item.at * 1000) : item.time.title;
        const range = clock(first) + " – " + clock(last);
        const countLabel = first.withheld ? count + " hidden" : "×" + count;
        const description = first.withheld ? " withheld entries" : " identical messages";
        const read = group.filter(row => row.repeat.receipt?.dataset.state === "read").length;
        const mixed = read > 0 && read < count;
        const toggle = open => {
            for (const row of group) {
                row.repeat.expanded = open;
                row.hidden = !open && row !== group[0];
            }
            first.time.hidden = !open;
            if (first.receipt) first.receipt.hidden = !open && mixed;
            const label = open ? "Collapse " + count + " messages" : countLabel + " · " + range +
                (mixed ? " · " + read + "/" + count + " read" : "");
            first.button.setAttribute("aria-expanded",String(open));
            first.button.setAttribute("aria-label",open ? label : "Show " + count + description + " · " + range);
            first.button.textContent = label;
        };
        first.button.onclick = () => { toggle(!first.expanded); fitMessages(list); };
        // A prepend can turn a message being read into the second copy.
        toggle(group.some(row => row.repeat.expanded || (row !== group[0] && !row.hidden &&
            (row.contains(document.activeElement) || row.querySelector(".message-detail")?.open))));
    }
    groupMessages(groups);
    for (const group of groups) if (group[0].dataset.workload) foldWorkload(group, list);
    fitMessages(list);
}

function messageReceipt(item) {
    const receipt = node("span", "", "receipt");
    receipt.setAttribute("role", "img");
    const icon = document.createElementNS(svgNamespace, "svg");
    icon.setAttribute("aria-hidden", "true");
    icon.append(document.createElementNS(svgNamespace, "use"));
    receipt.append(icon);
    updateReceipt(receipt, item);
    return receipt;
}

function attachmentAction({key, name, size, photo}) {
    if (typeof key !== "string" || !/^[a-f0-9]{32}$/.test(key) || typeof name !== "string" ||
        !Number.isSafeInteger(size) || size < 0) return null;
    const filename = name.split(/[\\/]/).at(-1).replace(/[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069<>:"|?*]/g, "")
        .trim().replace(/^\.+|[. ]+$/g, "") || (photo ? "photo.jpg" : "attachment");
    const button = node("button", "", "message-file");
    const label = node("bdi"), detail = node("small", bytes(size));
    // Keep the actual extension visible even when the stem needs an ellipsis.
    const suffix = filename.match(/\.[a-z0-9]{1,12}$/i)?.[0] || "";
    label.append(node("span", filename.slice(0, filename.length - suffix.length)), document.createTextNode(suffix));
    button.type = "button";
    button.title = "Download " + filename + " (" + bytes(size) + ")";
    button.setAttribute("aria-label", button.title);
    detail.setAttribute("role", "status");
    button.append(roleIcon("Download"), label, detail);
    button.onclick = async () => {
        button.disabled = true;
        button.dataset.failed = "false";
        detail.textContent = "Downloading…";
        try {
            const response = await fetch("/api/telegram/files/" + key,
                {headers, mode:"same-origin", redirect:"error", cache:"no-store"});
            if (!response.ok) throw Error();
            // Never navigate to an attachment or let its supplied MIME type create active content.
            const file = new Blob([await response.arrayBuffer()], {type:"application/octet-stream"});
            if (file.size !== size) throw Error();
            const link = node("a");
            link.download = filename;
            const url = URL.createObjectURL(file);
            try {
                link.href = url;
                link.click();
            } finally {
                window.setTimeout(() => URL.revokeObjectURL(url), 1000);
            }
            detail.textContent = bytes(size);
        } catch {
            button.dataset.failed = "true";
            detail.textContent = "Failed · Retry";
        } finally {
            button.disabled = false;
        }
    };
    return button;
}

// Both transcripts use the same rows. Only the private inbox has receipts,
// and only task conversations offer a filter into the topic history.
function renderMessage(item, thread, list = messages) {
    const channel = list !== messages, direct = thread.id === DIRECT;
    const existing = thread.rows.get(item.id);
    if (existing) {
        if (!channel) updateReceipt(existing.repeat.receipt, item);
        if (direct) updateTaskLinks(existing, item);
        return;
    }
    const {sender, priority, id} = item;
    const source = channel ? item.text : item.content;
    const text = channel && sender === "user" ? source.replace(/^\[shared with worker\] /, "") : source;
    const parts = direct && sender === "user" ? {text, topics:[]} : topicPrefix(text, thread.repository);
    const filter = channel || direct ? null : thread;
    const tags = filter ? topicNames(item) : parts.topics;
    const row = node("article", "", "message");
    row.dataset.sender = sender;
    row.dataset.message = id;
    row.tags = tags;
    row.dataset.related = String(section === "activity" && tags.includes(thread.filter));
    const head = node("header"), time = node("time");
    head.append(node("strong", roles[sender]), time);
    if (priority >= 2) head.append(node("span", priority === 3 ? "Urgent" : "High", "urgency"));
    const receipt = channel ? null : messageReceipt(item);
    if (receipt) head.append(receipt);
    // Identical captions do not mean identical files.
    repeatSource(row, item.attachment ? "" : source, priority, channel ? item.at : item.created_at, head, time, receipt);
    const body = messageBody(row, parts.text, tags, channel ? item : undefined);
    topicTags(head, tags, filter);
    row.append(roleIcon(sender), head, body);
    if (item.attachment) row.append(attachmentAction(item.attachment) || node("span", "File unavailable", "update-label"));
    if (text) row.append(copyAction(text));
    if (direct) updateTaskLinks(row, item);

    // A successful post can precede an in-flight poll for earlier replies.
    const next = [...thread.rows.keys()].filter(key => key > id).sort((a,b) => a-b)[0];
    list.insertBefore(row, thread.rows.get(next) || null);
    thread.rows.set(id, row);
}

const activity = el("activity");
const timeline = el("activity-list");
// Keep the stored filter key for restored sessions. It is never a message tag.
const unassigned = "Unassigned";
// A leading run of topic markers is metadata. Never rewrite Markdown links,
// fenced examples, inline code or tags quoted later in the message.
function topicPrefix(text, repository = "") {
    const tag = /^ {0,3}\[topic:([a-z0-9][a-z0-9_-]{0,47}|(?:[a-z0-9_.-]{1,100}\/[a-z0-9_.-]{1,100})?#[1-9]\d{0,14})\](?=\s|\[topic:|$)[ \t]*(?:\r?\n)?/i;
    const names = new Set();
    for (let match; (match = tag.exec(text));) {
        const name = match[1].toLowerCase();
        names.add(repository && name.startsWith(repository + "#") ? name.slice(repository.length) : name);
        text = text.slice(match[0].length);
    }
    return {text, topics:[...names]};
}
function topicNames(item) {
    // The server knows when a primary repository shortens owner/repo#N to #N.
    if (item.topics?.length) return item.topics;
    const names = topicPrefix(item.content ?? item.text ?? "").topics;
    return names.length ? names : [unassigned];
}
function topicLabel(topic) {
    return topic.replace(/^todo-(\d+)$/, "Task #$1");
}
function registerTopic(thread, topic) {
    if (thread.known.has(topic)) return;
    thread.known.add(topic);
    const option = document.createElement("option");
    option.value = topic;
    option.textContent = topic === unassigned ? "No topic" : topicLabel(topic);
    el("topic").append(option);
}
function topicTags(container, topics, thread) {
    for (const topic of topics) {
        if (thread) registerTopic(thread, topic);
        if (topic === unassigned) continue;
        const tag = node(thread ? "button" : "span", topicLabel(topic), "topic-tag");
        if (thread) {
            tag.type = "button";
            tag.setAttribute("aria-label", "Filter by topic " + topicLabel(topic));
            tag.onclick = () => chooseTopic(topic, tag);
        }
        container.append(tag);
    }
}

function indexNotes(feed, frame) {
    for (const note of frame.messages) {
        feed.notes.set(note.id, note);
        feed.first = Math.min(feed.first, note.id);
        feed.last = Math.max(feed.last, note.id);
    }
}
function newFeed() {
    return {notes:new Map(), first:Infinity, last:0};
}

function chooseTopic(topic, source) {
    const thread = conversation;
    thread.filter = topic;
    if (topic) registerTopic(thread, topic);
    el("changes-heading").hidden = Boolean(topic);
    el("topic").value = topic;
    el("topic-view").hidden = el("all-topics").hidden = !topic;
    el("tag-draft").hidden = !topic || topic === unassigned || el("compose-fields").hidden;
    if (topic) {
        el("topic-view").scrollTop = 0;
        el("topic-list").replaceChildren();
        el("topic-status").textContent = "Loading topic…";
        thread.combined.key = null;
        if (thread.combined.frame) renderActivity(thread.combined, thread.combined.frame, false);
    }
    return showPanel("activity", source);
}
el("topic").onchange = () => chooseTopic(el("topic").value);
el("all-topics").onclick = () => chooseTopic("");
el("tag-draft").onclick = () => {
    const draft = el("draft");
    const tag = "[topic:" + conversation.filter + "]";
    if (draft.value.length + tag.length + 1 > draft.maxLength) {
        el("send-error").textContent = "Shorten the draft before adding a topic.";
        return;
    }
    if (!draft.value.includes(tag)) {
        draft.value = tag + " " + draft.value;
        draft.oninput();
    }
    if (!docked) closePanel();
    draft.focus();
};

// Keep indexed history separate from the inbox cursor. A mention is evidence
// to inspect, never an assignment, a dependency or the status of a whole issue.
const roles = {inner:"Worker", supervisor:"Supervisor", user:"You"};
const workOrder = ["Needs you", "Blocked", "Waiting for CI", "In progress",
    "Queued", "Completed", "Cancelled", "Unknown"];
const stamp = at => new Date(at * 1000).toLocaleString();
function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text) item.textContent = text;
    if (className) item.className = className;
    return item;
}
function workState(todo) {
    if (todo.status === "blocked" && /\[needs-user\]/i.test(todo.text)) return "Needs you";
    if (["blocked","in_progress"].includes(todo.status) && /\[wait-ci\]/i.test(todo.text)) return "Waiting for CI";
    return {blocked:"Blocked",in_progress:"In progress",pending:"Queued",done:"Completed",
            cancelled:"Cancelled"}[todo.status] || "Unknown";
}
function rememberToggle(element, keys, key, defaultOpen = false) {
    element.open = defaultOpen !== keys.has(key);
    element.capture = () => {
        if (element.open !== defaultOpen) keys.add(key);
        else keys.delete(key);
    };
    element.ontoggle = () => { if (element.isConnected) element.capture(); };
}
function captureGroups() {
    el("duration").capture?.();
    el("pr-status").capture?.();
    el("past").capture?.();
    el("issues").capture?.();
    for (const id of ["criteria","work-list","past-list","issues-list","activity-list","topic-list"])
        for (const item of el(id).querySelectorAll("details")) item.capture();
}
function brief(text) {
    const cleaned = text.replace(/\[(?:owner:(?:worker|supervisor)|progress:\d+\/\d+|needs-user|wait-ci|next|ongoing|blocked|blocker|result|eta:[\dT:Z-]+|depends:todo-\d+|decision|verification)\]\s*/gi, "").trim() || text;
    const parts = topicPrefix(cleaned);
    return parts.text || parts.topics.map(topicLabel).join(" · ");
}
// A block alone says nothing about who can unblock it. For older untagged
// records require an unanswered approval request AND a later, still-pending
// confirmation from the supervisor, both naming the same single issue.
function pendingDecision(todo, notes) {
    if (todo.status !== "blocked" || todo.topics.length !== 1 || !/^#\d+$/.test(todo.topics[0])) return;
    const topic = todo.topics[0];
    let pending = false;
    for (const note of notes) {
        if (note.sender === "user") return;
        if (note.sender !== "supervisor" || note.receiver !== "user" || !topicNames(note).includes(topic)) continue;
        const parts = note.text.split(/(?<=[。！？!?])|\n|\.\s/).map(text => text.replace(/\*\*/g,"").trim())
            .filter(text => (text.match(/#\d+/g) || []).join() === topic);
        if (!pending) {
            if (!parts.some(text => /^(?:#\d+\s*仍待[^。？]{0,64}(?:决定|确认)|#\d+\s+still awaiting your (?:approval|decision))/i.test(text))) return;
            pending = true;
            continue;
        }
        const question = parts.find(text => /^(?:是否同意|是否允许|do you approve|may I\b)/i.test(text) && /[？?]$/.test(text));
        if (question) return {note, question};
    }
}

function fraction(text) {
    const match = /^(0|[1-9]\d{0,5})\/([1-9]\d{0,5})$/.exec(text);
    return match && +match[1] < +match[2] ? {value:text, some:+match[1] > 0} : null;
}

function progressMark(todo) {
    const ratio = fraction(todo?.text.match(/\[progress:([^\]]+)\]/i)?.[1]);
    if (todo?.status === "done") return ["complete","Done"];
    if (ratio) return [ratio.some ? "partial" : "empty", (ratio.some ? "Partial " : "Not done ") + ratio.value];
    if (todo?.status === "pending") return ["empty","Pending"];
    return ["unknown","Progress unknown"];
}

function mark(title, state, label) {
    const box = node("i", state === "complete" ? "✓" : state === "unknown" ? "?" : "", "check-mark");
    box.dataset.fill = state;
    box.setAttribute("role","img");
    box.setAttribute("aria-label",label);
    title.append(box);
    return box;
}

function workRow(item, thread, shown) {
    const row = node("details", "", "work-row");
    const title = node("summary");
    const notes = item.notes;
    // Multi-topic notes remain traceable, but do not summarize one topic with another's update.
    const single = notes.filter(n => topicNames(n).length === 1 && topicNames(n)[0] !== unassigned);
    const question = item.request?.note || single.find(n => n.receiver === "user" && /[?？]/.test(n.text));
    const owner = item.todo?.text.match(/\[owner:(worker|supervisor)\]/i)?.[1];
    row.dataset.key = item.key;
    row.dataset.state = item.state;
    const [fill, progress] = progressMark(item.todo);
    const box = mark(title, fill, item.state === "In progress" ? item.state + " · " + progress : progress);
    if (fill === "unknown" && item.state === "In progress") {
        box.textContent = "";
        box.dataset.active = "true";
    }
    if (fill === "unknown" && ["Needs you","Blocked"].includes(item.state)) {
        box.textContent = "!";
        box.setAttribute("aria-label", item.state + " · " + progress);
    }
    const showTime = item.state === "In progress" && thread.focusList && item.todo?.at;
    const context = [
        ["Needs you","Blocked","Waiting for CI","Cancelled"].includes(item.state) && item.state,
        item.state === "In progress" && item.todo && monitoring(item.todo) && "Ongoing",
        progress.match(/\d+\/\d+$/)?.[0], owner && "Owner · " + owner,
        showTime && "Updated " + shortStamp(item.todo.at)
    ].filter(Boolean);
    title.append(node("strong", brief(item.title)));
    if (context.length) title.append(node("span", context.join(" · "), "work-meta"));
    if (item.todo && brief(item.title) !== brief(item.todo.text))
        title.append(node("span", brief(item.todo.text), "excerpt"));
    if (item.state === "Needs you" && !thread.index.failed) {
        const prompt = item.request?.question || question && topicPrefix(question.text).text.match(/[^。！？.!?\n]*[？?]/)?.[0];
        if (prompt && !shown.has(question.id)) {
            title.append(node("span", prompt, "decision"));
            shown.add(question.id);
        }
    }
    row.append(title);
    if (showTime) title.title = stamp(item.todo.at);
    if (item.todo && !showTime) row.append(node("p", "Updated " + stamp(item.todo.at), "work-meta"));
    for (const name of item.links) {
        const chip = node("button", "Trace " + topicLabel(name), "topic-tag");
        chip.dataset.topic = name;
        chip.onclick = () => chooseTopic(name, chip);
        row.append(chip);
    }
    row.append(node("p", thread.index.failed ? "Message history incomplete" :
        !thread.index.loaded ? "Looking up linked messages…" :
        notes.length + " linked messages · both channels" + (thread.index.more ? " · older history available" : ""), "work-meta"));
    rememberToggle(row, thread.expanded, item.key);
    return row;
}

function assessment(item, index) {
    let report;
    try { report = JSON.parse(item.report); } catch {}
    const field = key => typeof report?.[key] === "string" ? report[key].trim() : "";
    // Never promote a PR result, a missing check or an agent's status into a round verdict.
    const scoped = field("scope") === "round" && item.criterion !== "Content withheld";
    const ratio = fraction(field("progress"));
    const partial = ratio?.some && field("evidence");
    const status = scoped && field("gap") && (field("status") === "unmet" || field("status") === "partial" && partial)
        ? partial ? "Partial" : "Unmet"
        : scoped && field("status") === "met" && !field("progress") && field("evidence") ? "Met" : "Unverified";
    return {index, item, field, status, scoped, ratio};
}

// Keep a single meter in the header. The dispatch snapshot is a fallback
// when the independent task summary is unavailable.
function drawProgress(total, done, ongoing, cancelled, blocked) {
    const follow = el("progress").hidden === Boolean(total) && nearBottom();
    el("progress").hidden = !total;
    const {finite, label} = progressCounts(total, done, ongoing, cancelled);
    el("completion-counts").textContent = label;
    el("done-count").textContent = finite && !label ? done + "/" + finite : "";
    el("blocked-count").textContent = blocked ? blocked + " blocked" : "";
    const meter = el("task-meter");
    utilization(meter, finite && !label ? done * 100 / finite : null, false);
    meter.setAttribute("aria-valuetext", label || done + " of " + finite + " done");
    if (follow) viewport.scrollTop = viewport.scrollHeight;
}

function planProgress(todos) {
    const count = status => todos.filter(t => t.status === status).length;
    drawProgress(todos.length, count("done"), todos.filter(monitoring).length, count("cancelled"), count("blocked"));
}

function drawAcceptance(thread) {
    const {acceptance, pr} = thread.plan;
    el("accept-panel").hidden = false;
    rememberToggle(el("duration"), thread.expanded, "duration");
    const list = el("criteria");
    const note = text => updateText("supervisor", text).text;
    list.replaceChildren();
    const checks = (acceptance?.items || []).map(assessment);
    const unknown = checks.filter(check => check.status === "Unverified").length;
    const gaps = checks.filter(check => ["Unmet","Partial"].includes(check.status)).length;
    el("accept-round").textContent = checks.length ? "Round " + acceptance.round : "";
    const source = el("accept-source");
    source.textContent = !checks.length ? "No verified list of criteria for this round." :
        [gaps && gaps + (gaps === 1 ? " gap" : " gaps"), unknown && unknown + " unverified"]
            .filter(Boolean).join(" · ") || "All criteria met";
    source.dataset.tone = gaps || unknown ? "warn" : checks.length ? "good" : "";
    const order = ["Unmet","Partial","Unverified","Met"];
    for (const {index,item,field,status,scoped,ratio} of checks.sort((a,b) => order.indexOf(a.status) - order.indexOf(b.status))) {
        // The criterion, gap and pending check always stay visible. Only
        // offer a disclosure when this round actually has supporting detail.
        const gap = status === "Unmet" || status === "Partial";
        const detail = scoped && (field("evidence") || gap && (field("fix") || field("retest")));
        const row = node(detail ? "details" : "div", "", "criterion");
        row.dataset.key = "criterion." + acceptance.round + "." + index;
        row.dataset.result = status;
        const title = node(detail ? "summary" : "div", "", "criterion-heading");
        const icon = mark(title, {Met:"complete",Partial:"partial",Unmet:"empty",Unverified:"unknown"}[status], status);
        if (status === "Unmet") icon.textContent = "×";
        const amount = status === "Partial" || status === "Unmet" && ratio && !ratio.some ? " " + ratio.value : "";
        if (amount) title.append(node("strong", amount.trim()));
        title.append(node("span", item.criterion, "criterion-name"));
        row.append(title);
        if (gap) title.append(node("span", "Gap · " + note(field("gap")), "gap"));
        if (status === "Unverified" && scoped && field("pending"))
            title.append(node("span", "To verify · " + note(field("pending")), "work-meta"));
        if (detail) {
            if (gap && field("fix")) row.append(node("p", "Remedy · " + note(field("fix"))));
            if (gap && field("retest")) row.append(node("p", "Recheck · " + note(field("retest"))));
            if (field("evidence")) row.append(node("p", note(field("evidence"))));
            row.append(node("p", "Criterion " + (index+1) + " · Supervisor assessment · " + stamp(item.at), "work-meta"));
            rememberToggle(row, thread.expanded, row.dataset.key);
        }
        list.append(row);
    }
    const snapshot = el("pr-status");
    snapshot.replaceChildren();
    snapshot.hidden = !pr;
    if (pr) {
        const {passing, pending, failing} = pr.checks;
        const review = pr.changes ? "Changes requested" : "Review decision unknown";
        const ci = passing || pending || failing ? passing + " non-failing · " + pending + " pending · " + failing + " failing" : "No CI results";
        const label = "PR " + pr.topic + " only · " + (pr.draft ? "Draft" : pr.state);
        const signals = [failing && failing + " failing", pending && pending + " pending",
            pr.changes && review, pr.unresolved && pr.unresolved + " unresolved"].filter(Boolean);
        snapshot.append(node("summary", [label,...signals].join(" · ")),
            node("p",review + " · " + pr.unresolved + " unresolved threads"),
            node("p", "CI · " + ci + ". Non-failing includes skipped and neutral checks."),
            node("p", "Snapshot · " + stamp(pr.at) + ". No round verdict or recheck inferred."));
        rememberToggle(snapshot, thread.expanded, "pr." + pr.topic);
    }
}

el("jump-checks").onclick = () => {
    el("acceptance").focus();
    el("acceptance").scrollIntoView({block:"start"});
};

// Closed steps and external snapshots are optional context. Build their rows
// on demand without replacing the current plan or acceptance criteria.
function supportingList(thread, id, count, rows) {
    const group = el(id), list = el(id + "-list");
    group.hidden = !count;
    el(id + "-count").textContent = String(count);
    list.replaceChildren();
    rememberToggle(group, thread.expanded, id);
    const populate = () => {
        if (count && group.open && !list.children.length) list.replaceChildren(...rows());
    };
    group.ontoggle = () => {
        group.capture();
        populate();
    };
    populate();
}

function drawWork(thread) {
    captureGroups();
    const overview = el("overview");
    const offset = overview.scrollTop;
    const focus = document.activeElement;
    const previous = focus?.closest?.(".work-row,.criterion")?.dataset.key;
    const {todos, queue, blocks, phase} = thread.plan;
    const notes = [...thread.index.notes.values()].sort((a,b) => b.id - a.id);
    const byTopic = new Map();
    for (const note of notes) for (const topic of topicNames(note)) {
        registerTopic(thread, topic);
        if (!byTopic.has(topic)) byTopic.set(topic, []);
        byTopic.get(topic).push(note);
    }
    const shown = new Set();
    const requests = new Map(todos.map(todo => [todo, !thread.index.failed && pendingDecision(todo, notes)]));
    const stateOf = todo => requests.get(todo) ? "Needs you" : workState(todo);
    el("phase").textContent = phase ? "Last " + (phase.overlay ? "observation" : "phase") + " · "
        + phase.name + " · " + stamp(phase.at) : "Last phase unknown";

    el("open-blocks").replaceChildren(...blocks.map(b => node("p", brief(b.title) + " · " + (b.reason ? brief(b.reason) : "Reason unknown"), "decision")));

    const history = todos.filter(t => t.status === "done" || t.status === "cancelled");
    const open = todos.filter(t => t.status !== "done" && t.status !== "cancelled");
    if (el("summary-data").hidden) planProgress(todos);
    const upcoming = open.filter(t => t.status === "pending" && /\[next\]/i.test(t.text));
    const dependencies = open.filter(t => /\[depends:todo-\d+\]/i.test(t.text));
    el("schedule").textContent = [upcoming.length ? "Next · " + upcoming.map(t => brief(t.text)).join(" · ") : "",
        dependencies.length ? "Dependencies · " + dependencies.map(t => "#" + t.id + " needs " +
            [...t.text.matchAll(/\[depends:todo-(\d+)\]/gi)].map(m => "#" + m[1]).join(", ")).join(" · ")
            : ""].filter(Boolean).join(" · ");
    el("in-flight").textContent = "";
    const pr = thread.plan.pr;
    const last = pr ? "Tracked PR " + pr.topic + " · " + pr.state + " · " + shortStamp(pr.at) : "";
    const empty = todos.length ? "No open steps" : "";
    el("coverage").textContent = [open.length ? "" : empty, last].filter(Boolean).join(" · ");
    el("coverage").hidden = !el("coverage").textContent;
    el("more-notes").hidden = !thread.index.more;
    drawAcceptance(thread);
    const item = todo => {
        const links = ["todo-" + todo.id, ...todo.topics];
        return {key:"t"+todo.id, title:todo.text, todo, links, state:stateOf(todo), request:requests.get(todo),
            notes:notes.filter(n => topicNames(n).some(name => links.includes(name)))};
    };
    const byState = (a,b) => workOrder.indexOf(a.state) - workOrder.indexOf(b.state);
    const list = open.map(item).sort(byState);
    thread.focusList = list.length > 6;
    if (thread.focusList) {
        // Keep every decision, block and explicit next step visible. Recent
        // updates describe the recorded task state, not live agent activity.
        const priority = list.filter(i => i.todo.status === "blocked" || i.state === "Waiting for CI" || upcoming.includes(i.todo));
        const recent = list.filter(i => i.state === "In progress").sort((a,b) => b.todo.at - a.todo.at);
        if (recent.length) el("in-flight").textContent = recent.length + " in progress";
        const visible = new Set([...priority, ...recent.slice(0,2)]);
        if (!visible.size) for (const item of list.slice(0,2)) visible.add(item);
        list.sort((a,b) => Number(visible.has(b)) - Number(visible.has(a)) ||
            (a.state === "In progress" && b.state === "In progress" ? b.todo.at - a.todo.at : 0));
        thread.preview = visible.size;
    } else thread.preview = list.length;
    el("work-list").replaceChildren(...list.map(item => workRow(item, thread, shown)));
    foldWork(thread);
    supportingList(thread, "past", history.length, () => history.sort((a,b) => b.at - a.at)
        .map(todo => workRow(item(todo), thread, shown)));
    const names = Object.keys(queue?.issues || {}).map(n => "#" + n);
    el("issue-source").textContent = names.length ? queue.repo + " · " + stamp(queue.at)
        + " · Snapshot only. Marks show linked local work." : "";
    supportingList(thread, "issues", names.length, () => names.map(name => {
        const linked = todos.filter(t => t.topics.length === 1 && t.topics[0] === name);
        const states = new Set(linked.map(stateOf));
        return {key:"issues"+name, title:name + " · " + queue.issues[name.slice(1)],
            todo:linked.length === 1 ? linked[0] : null, request:linked.length === 1 && requests.get(linked[0]),
            links:[name], state:states.size === 1 ? [...states][0] : "Unknown", notes:byTopic.get(name) || []};
    }).sort(byState).map(issue => workRow(issue, thread, shown)));
    if (previous) {
        const row = Array.from(overview.querySelectorAll("details")).find(r => r.dataset.key === previous);
        const fallback = previous.startsWith("criterion.") ? el("acceptance") :
            el("all-work").hidden ? el("work-list") : el("all-work");
        const chip = row?.open && focus.dataset.topic &&
            Array.from(row.querySelectorAll("button")).find(btn => btn.dataset.topic === focus.dataset.topic);
        const target = row && !row.hidden ? chip || row.firstElementChild : fallback;
        target.focus({preventScroll:true});
    }
    overview.scrollTop = offset;
    el("fallback-plan").hidden = true;
    el("dispatch").hidden = false;
}
function shortStamp(at) {
    const date = new Date(at*1000);
    return date.toDateString() === new Date().toDateString()
        ? date.toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",hourCycle:"h23"})
        : date.toLocaleDateString([], {month:"short",day:"numeric"});
}
function foldWork(thread) {
    const rows = Array.from(el("work-list").children);
    const expanded = thread.expanded.has("all-work");
    const button = el("all-work");
    button.hidden = rows.length <= thread.preview;
    button.setAttribute("aria-expanded",String(expanded));
    const count = rows.length - thread.preview;
    button.textContent = expanded ? "Show fewer steps" : "Show " + count + (count === 1 ? " more step" : " more steps");
    el("in-flight").hidden = !el("in-flight").textContent || expanded;
    const jump = el("jump-checks");
    jump.hidden = (expanded ? rows.length : thread.preview) <= 6;
    // Match keyboard order to the position of the controls in both layouts.
    const actions = el("work-actions");
    const list = el("work-list");
    const before = jump.hidden ? el("accept-panel") : list;
    if (actions.nextElementSibling !== before) el("dispatch").insertBefore(actions,before);
    rows.forEach((row,i) => row.hidden = !expanded && i >= thread.preview);
}
el("all-work").onclick = () => {
    const thread = conversation;
    const expanded = thread.expanded.has("all-work");
    if (expanded) thread.expanded.delete("all-work");
    else thread.expanded.add("all-work");
    foldWork(thread);
    if (!expanded) el("work-list").children[thread.preview]?.firstElementChild.focus();
    else {
        el("all-work").focus();
        el("overview").scrollTop = 0;
    }
};
el("more-notes").onclick = () => refreshDispatch(true);

function readSignal(signal) {
    return typeof AbortSignal !== "undefined" && AbortSignal.any
        ? AbortSignal.any([signal, AbortSignal.timeout(15000)]) : signal;
}

async function readOverview(thread, path) {
    const response = await fetch("/api/" + path, {headers, cache:"no-store",
        signal:readSignal(thread.controller.signal)});
    if (!response.ok) throw Error();
    const result = await response.json();
    if (result.task !== thread.id) throw Error();
    return result;
}

// Dispatch appends one JSON record. Render only the known shape. A custom
// brief or a new contract field must stay readable in the original bullet.
function promptBar(line) {
    const prefix = "Frozen quality bar: ";
    if (!line.startsWith(prefix)) return;
    let bar;
    try { bar = JSON.parse(line.slice(prefix.length)); } catch { return; }
    const fields = {deliverable:"Deliverable",minimum:"Minimum",comparison:"Comparison"};
    const facts = {kind:"Kind",reference:"Reference",observation:"Observation",
        adoption:"Adoption",comparable_because:"Comparable because"};
    const string = value => typeof value === "string" && value.trim();
    const known = (item, keys) => item && Object.keys(item).every(key => keys.includes(key));
    if (!known(bar, [...Object.keys(fields),"criteria","sources"]) ||
        !Object.keys(fields).every(key => string(bar[key])) ||
        (bar.criteria !== undefined && !(Array.isArray(bar.criteria) && bar.criteria.every(string))) ||
        !Array.isArray(bar.sources) || !bar.sources.length || !bar.sources.every(source =>
            known(source,Object.keys(facts)) && ["kind","reference","observation"].every(key => string(source[key])) &&
            Object.values(source).every(string))) return;
    const section = node("section","","prompt-bar");
    section.append(node("h2","Frozen quality bar"));
    for (const [key,label] of Object.entries(fields)) {
        section.append(node("h3",label),inline(node("p"),bar[key]));
    }
    if (bar.criteria?.length) {
        const criteria = node("ol");
        for (const item of bar.criteria) criteria.append(inline(node("li"),item));
        section.append(node("h3","Criteria"),criteria);
    }
    section.append(node("h3","Sources"));
    for (const source of bar.sources) {
        const list = node("dl");
        for (const [key,label] of Object.entries(facts)) {
            if (source[key]) list.append(node("dt",label),inline(node("dd"),source[key]));
        }
        section.append(list);
    }
    return section;
}

// Fetch only on request. Never add a prompt to the timeline, drafts or browser storage.
let promptRequest;
function clearPrompt() {
    promptRequest?.controller.abort();
    promptRequest = null;
    el("prompt-copy").replaceChildren();
    const toggle = el("prompt-source");
    toggle.hidden = true;
    toggle.onclick = null;
    toggle.setAttribute("aria-pressed","false");
    toggle.title = "Show Markdown source";
    el("prompt-text").replaceChildren();
    el("prompt-task").textContent = el("prompt-status").textContent = "";
}
function closePrompt() {
    if (promptDialog.open) promptDialog.close();
    clearPrompt();
}
el("prompt-close").onclick = closePrompt;
promptDialog.onclose = () => { if (!promptDialog.open) clearPrompt(); };
el("task-prompt").onclick = () => showPrompt(selected);
async function showPrompt(id) {
    const task = tasks.find(item => item.id === id);
    if (!task) return;
    clearPrompt();
    const request = promptRequest = {id, controller:new AbortController()};
    const status = el("prompt-status");
    el("prompt-task").textContent = task.title;
    status.textContent = "Loading initial prompt…";
    if (!promptDialog.open) promptDialog.showModal();
    el("prompt-reader").scrollTop = 0;
    try {
        const record = await readOverview(request, "prompt/" + encodeURIComponent(id));
        if (request !== promptRequest || !promptDialog.open) return;
        if (record.text === null) {
            status.textContent = "No initial prompt recorded for this task.";
            return;
        }
        if (typeof record.text !== "string" || !record.text.trim() || typeof record.command !== "string" ||
            typeof record.file_backed !== "boolean" || typeof record.submitted !== "boolean") throw Error();
        const prefix = record.command && !record.file_backed ? record.command + " " : "";
        const text = prefix + record.text;
        const source = record.file_backed ? "Full brief from file" : record.command || "Worker";
        status.textContent = "Round 1 · " + source + (record.submitted ? "" : " · Submission unconfirmed") + " · Sensitive values masked";
        // The command is outside the brief. Prefixing it would break a heading
        // or code fence on line one. Only the source and clipboard include it.
        const body = el("prompt-text"), toggle = el("prompt-source");
        const rendered = markdown(record.text, promptBar);
        body.replaceChildren(rendered);
        toggle.hidden = false;
        toggle.onclick = () => {
            const raw = toggle.getAttribute("aria-pressed") !== "true";
            toggle.setAttribute("aria-pressed",String(raw));
            toggle.title = raw ? "Show formatted prompt" : "Show Markdown source";
            body.replaceChildren(raw ? node("pre",text) : rendered);
        };
        el("prompt-copy").append(copyAction(text, "Copy initial prompt"));
    } catch {
        if (request === promptRequest) status.textContent = "Initial prompt unavailable. Close and reopen to retry.";
    }
}

function paintOverview(thread) {
    if (!thread.plan || thread !== conversation || section !== "overview") return;
    const feed = thread.index;
    feed.failed = feed.latestError || feed.olderError || feed.catchingUp;
    el("history-error").textContent = feed.latestError ? "Message history unavailable. Retrying…" :
        feed.olderError ? "Older evidence unavailable. Retry below." :
        feed.catchingUp ? "Loading recent evidence…" : "";
    const key = JSON.stringify([thread.plan,feed.notes.size,feed.more,feed.loaded,Boolean(feed.failed)]);
    if (key === feed.key) return;
    drawWork(thread);
    if (thread.restore && Number.isFinite(thread.restore.top)) {
        el("overview").scrollTop = thread.restore.top;
        thread.restore = null;
    }
    feed.key = key;
}

async function refreshPlan(thread) {
    if (thread.planPending) return;
    thread.planPending = true;
    try {
        const plan = await readOverview(thread,"dispatch/" + encodeURIComponent(thread.id));
        if (thread !== conversation || section !== "overview") return;
        thread.plan = plan;
        el("dispatch-error").textContent = "";
        paintOverview(thread);
    } catch {
        if (thread === conversation && section === "overview")
            el("dispatch-error").textContent = "Schedule unavailable. Last data may be stale. Retrying…";
    } finally {
        thread.planPending = false;
    }
}

async function refreshEvidence(thread, older) {
    const feed = thread.index;
    if (feed.pending || older && (!feed.more || !Number.isFinite(feed.first))) return;
    feed.pending = true;
    const path = "topics/" + encodeURIComponent(thread.id);
    const initial = !feed.last;
    const batch = Math.max(6, Math.ceil((thread.restore?.indexed || 0) / 30));
    try {
        // An incremental poll only confirms recent messages. Keep any gap in
        // older evidence visible until that exact page has been retried.
        for (let page = 0; page < batch; page++) {
            const before = feed.first;
            const query = older ? "?before=" + before : feed.last ? "?after=" + feed.last : "";
            const frame = await readOverview(thread,path + query);
            if (thread !== conversation || section !== "overview") return;
            indexNotes(feed,frame);
            if (older) feed.olderError = false;
            else {
                feed.loaded = true;
                feed.latestError = false;
                feed.catchingUp = !initial && frame.more;
            }
            if (older || initial) feed.more = frame.more;
            if (!feed.more || !older && !initial || feed.first >= before) break;
            older = true;
        }
    } catch {
        if (older) feed.olderError = true;
        else feed.latestError = true;
    } finally {
        feed.pending = false;
        paintOverview(thread);
    }
}

function refreshDispatch(older = false) {
    const thread = conversation;
    if (!thread || section !== "overview") return;
    // Independent requests let progress continue polling while history loads.
    return Promise.all([refreshPlan(thread), refreshEvidence(thread,older)]);
}

// Only finite, non-cancelled work belongs in the completion denominator.
// Keep the full status breakdown and history available independently.
function progressCounts(total, done, ongoing = 0, cancelled = 0) {
    const finite = total - ongoing - cancelled;
    const showCounts = finite === done && (ongoing || cancelled);
    const label = showCounts ? [done + " done", ongoing && ongoing + " ongoing",
        cancelled && cancelled + " cancelled"].filter(Boolean).join(" · ") : "";
    return {finite, label};
}

function drawSummary(task, facts) {
    const {counts, time} = facts;
    const total = Object.values(counts).reduce((a,b) => a+b, 0);
    const stats = (id, values) => {
        el(id).replaceChildren(...Object.entries(values).filter(([,value]) => value !== "").map(([label, value]) => {
            const pair = document.createElement("div");
            const key = document.createElement("dt");
            const number = document.createElement("dd");
            key.textContent = label;
            number.textContent = value;
            pair.append(key, number);
            return pair;
        }));
    };
    const sessions = [task.supervisor, task.liveness].filter(state => state === "running").length;
    el("quick-status").textContent = [task.unread ? task.unread + " unread" : "",
        task.status !== "closed" && sessions ? sessions + (sessions === 1 ? " agent" : " agents") : ""].filter(Boolean).join(" · ");
    el("elapsed").textContent = age(time.elapsed) + " elapsed";
    el("todo-total").textContent = total ? "" : "None recorded";
    el("todo-counts").hidden = !total;
    drawProgress(total, counts.done, facts.ongoing, counts.cancelled, counts.blocked);
    stats("todo-counts", {"Done":counts.done, "In progress":counts.in_progress, "Blocked":counts.blocked,
        "Pending":counts.pending, "Cancelled":counts.cancelled});
    const duration = value => Number.isFinite(value) ? age(value) : "";
    stats("phase-time", {"Execution":duration(time.execution), "CI wait":duration(time.ci),
        "Blocked":duration(time.blocked), "Idle":duration(time.idle), "Unattributed":duration(time.unknown)});
    el("summary-error").hidden = true;
    el("summary-data").hidden = false;
}

async function refreshSummary() {
    const thread = conversation;
    if (!thread || thread.fetchingSummary) return;
    thread.fetchingSummary = true;
    try {
        const facts = await readOverview(thread, "summary/" + encodeURIComponent(thread.id));
        if (conversation === thread) drawSummary(tasks.find(t => t.id === thread.id), facts);
    } catch {
        if (conversation === thread) {
            el("summary-data").hidden = true;
            if (section === "overview" && thread.plan) planProgress(thread.plan.todos);
            else el("progress").hidden = true;
            el("quick-status").textContent = "";
            el("summary-error").hidden = false;
            el("summary-error").textContent = "Task overview unavailable. Retrying…";
        }
    } finally {
        thread.fetchingSummary = false;
    }
}

// Compare only consecutive, explicitly attributed reports. Strip a poll clock,
// never a result, revision, count, task number or arbitrary timestamp.
function changes(events) {
    const rows = [];
    for (const event of events) {
        const text = event.text;
        const alert = /\b(?:fail(?:ure|ed|ures|ing)?|errors?|blocked|regression|timeout|timed out|cancelled)\b|失败|错误|阻塞|超时|异常/i.test(text);
        const kind = event.kind ? "" : alert ? "Attention" : /\[decision\]/i.test(text) ? "Decision"
            : /\[verification\]/i.test(text) ? "Verification" : /\[result\]/i.test(text) ? "Result" : "";
        const topic = topicNames(event);
        const comparable = !event.kind && !kind && event.sender !== "user" && event.receiver !== "user"
            && topic.length === 1 && topic[0] !== unassigned && !redaction.test(text)
            && !/[?？]/.test(text) && !text.includes("[acceptance:");
        const key = comparable && JSON.stringify([event.sender,event.receiver,topic[0],
            text.replace(/^\d\d:\d\d(?::\d\d)?(?: [A-Z]{2,4})? (?=(?:refresh|poll|status)\b)/i,"")]);
        const last = rows[rows.length-1];
        if (key && last?.key === key) last.events.push(event);
        else rows.push({key,kind,events:[event]});
    }
    return rows;
}

function renderActivity(feed, frame, older) {
    const filter = conversation.filter;
    const combined = Boolean(filter);
    const task = tasks.find(t => t.id === frame.task);
    const all = [...feed.notes.values(), ...frame.todos.map(item => ({...item, kind:"Todo"})),
        ...frame.obstacles.map(item => ({...item, kind:"Obstacle"}))];
    const events = combined ? all.filter(item => topicNames(item).includes(filter)) : all;
    feed.noMatches = !events.length;
    events.sort((a,b) => b.at - a.at || (b.id || 0) - (a.id || 0));
    if (combined) {
        el("topic-status").textContent = (events.length ? events.length + " matches" : "No matches loaded")
            + " · Conversation + Agent Activity · Read-only history" + (feed.more ? " · Older messages available" : "");
        el("topic-older").hidden = !feed.more;
    } else {
        const latest = events[0]?.at;
        el("activity-time").textContent = latest == null ? "" : "Latest " + age(Date.now()/1000 - latest) + " ago";
        el("activity-task").textContent = [task.title, task.id, task.outcome].filter(Boolean).join(" · ");
        el("activity-status").textContent = feed.notes.size ? "" : "No supervisor–worker messages recorded.";
        el("activity-older").hidden = !feed.more;
    }
    const key = JSON.stringify(events);
    if (feed.key === key) return;
    feed.key = key;
    const panel = el(combined ? "topic-view" : "activity");
    const offset = panel.scrollTop, height = panel.scrollHeight;
    const list = combined ? el("topic-list") : timeline;
    for (const item of list.querySelectorAll("details")) item.capture();
    list.replaceChildren(...changes(events).map(group => {
        const [event] = group.events;
        const row = document.createElement("li");
        const label = document.createElement("strong");
        const time = document.createElement("time");
        const body = document.createElement("p");
        row.dataset.kind = event.kind || event.sender;
        if (event.kind) {
            label.textContent = (event.kind === "Todo" ? "Task #" + event.id + " · current" : "Obstacle")
                + " · " + event.status.replaceAll("_", " ");
        } else {
            label.textContent = (group.kind ? group.kind + " · " : "") + roles[event.sender] + " → " + roles[event.receiver];
        }
        const date = new Date(event.at * 1000);
        time.dateTime = date.toISOString();
        time.textContent = date.toLocaleString();
        row.dataset.tone = group.kind === "Attention" || event.status === "blocked" ? "alert"
            : group.kind || ["done","resolved","reopened"].includes(event.status) ? "change" : "normal";
        row.append(roleIcon(row.dataset.kind), label, time);
        const repeat = group.events.length > 1;
        const update = event.kind ? {text:brief(event.text)} : updateText(event.sender, topicPrefix(event.text).text, event);
        const {text} = update;
        if (update.label && !group.kind) label.textContent = update.label + " · " + label.textContent;
        const review = acceptanceUpdate(event.sender, text);
        const eventKey = JSON.stringify(["event",filter,event.kind,event.id,event.at]);
        const long = !review && !update.label && text.length > 180 &&
            row.dataset.tone !== "alert" && event.sender !== "user";
        if (review) row.append(assessmentBody(review, eventKey));
        else if (update.summary && !repeat) {
            row.dataset.workload = "true";
            row.append(node("p", update.summary, "workload"), copyAction(event.text, "Copy original message"));
        } else row.append(inline(body, update.summary || (long ? text.slice(0,175) + "…" : text)));
        if (repeat || long) {
            const original = node("details", "", "evidence full-update");
            original.append(node("summary", repeat ? group.events.length + " matching updates · show originals" : "Full message"));
            for (const source of group.events)
                original.append(inline(node("p"), (repeat ? stamp(source.at) + "\n" : "") +
                    (source.kind ? brief(source.text) : updateText(source.sender, topicPrefix(source.text).text).text)));
            rememberToggle(original, conversation.expanded, eventKey);
            row.append(original);
        }
        if (!combined || topicNames(event).length > 1) topicTags(row, topicNames(event), conversation);
        return row;
    }));
    if (offset && !older) panel.scrollTop = offset + panel.scrollHeight - height;
}

async function refreshActivity(older = false) {
    const thread = conversation;
    if (!thread || section !== "activity") return;
    const combined = Boolean(thread.filter);
    const feed = combined ? thread.combined : thread.activity;
    if (feed.pending) return;
    const query = older ? "?before=" + feed.first : feed.last ? "?after=" + feed.last : "";
    feed.pending = true;
    try {
        const response = await fetch((combined ? "/api/topics/" : "/api/activity/") + encodeURIComponent(thread.id) + query,
            {headers, cache:"no-store", signal:thread.controller.signal});
        if (!response.ok) throw Error();
        const frame = await response.json();
        if (thread !== conversation || combined !== Boolean(thread.filter) || frame.task !== thread.id
            || section !== "activity") return;
        if (older || !feed.last) feed.more = frame.more;
        indexNotes(feed, frame);
        feed.frame = frame;
        renderActivity(feed, frame, older);
    } catch {
        if (thread === conversation) el(combined ? "topic-status" : "activity-status").textContent = "Activity unavailable. Retrying…";
        return;
    } finally {
        feed.pending = false;
    }
    if (thread !== conversation || section !== "activity") return;
    const saved = thread.restore;
    const target = combined ? saved?.combined : saved?.history;
    if (feed.more && ((combined && feed.noMatches) || feed.notes.size < target)) return refreshActivity(true);
    if (saved) {
        thread.restore = null;
        if (combined && feed.noMatches) return chooseTopic("");
        el(combined ? "topic-view" : "activity").scrollTop = (combined ? saved.topic : saved.activity) || 0;
    }
}
el("topic-older").onclick = () => refreshActivity(true);
el("activity-older").onclick = () => refreshActivity(true);

function nearBottom(view = viewport) {
    return view.scrollHeight - view.clientHeight - view.scrollTop < 70;
}

function latestMessages(view, button) {
    view.onscroll = () => { if (nearBottom(view)) button.hidden = true; };
    button.onclick = () => {
        view.scrollTop = view.scrollHeight;
        view.focus({preventScroll:true});
        button.hidden = true;
    };
    return button;
}
const latest = latestMessages(viewport, el("new-messages"));

async function refreshMessages(older = false) {
    const thread = conversation;
    if (!thread || thread.pending || stopped || document.hidden || followingLink || activeTab !== "conversation" ||
        settingsOpen() || taskPicker.open || deleteDialog.open || promptDialog.open) return;

    // Inspecting Details must not acknowledge replies. Track the read-only
    // revision separately so returning to the conversation can still mark them.
    const preview = Boolean(section);
    const cursor = preview ? thread.previewCursor ?? thread.cursor : thread.cursor;
    const resume = !preview && !older && thread.previewBefore;
    const before = older ? thread.first : resume;
    const query = before ? "?before=" + before : cursor == null ? "" : "?after=" + cursor;
    thread.pending = true;
    let more = false;
    try {
        const path = preview ? "/api/preview/" + encodeURIComponent(thread.id) : endpoint(thread.id);
        const response = await fetch(path + query, {headers, cache:"no-store",
            signal:readSignal(thread.controller.signal)});
        if (!response.ok) throw Error();
        const frame = await response.json();
        if (conversation !== thread || stopped) return;
        // The reader can scroll in either direction while the request is in flight.
        const wasNearBottom = nearBottom();
        const oldHeight = viewport.scrollHeight, oldOffset = viewport.scrollTop;
        const count = thread.rows.size;
        const initial = !older && cursor == null;
        if (initial || older) {
            // A locally submitted message can arrive before an earlier reply.
            // Only a history page can establish the lower bound for old receipts.
            el("older").hidden = frame.messages.length < 50;
            thread.first = frame.messages[0]?.id || 0;
        }
        for (const item of frame.messages) {
            if (item.id >= thread.first || thread.rows.has(item.id)) renderMessage(item, thread);
        }
        if (frame.messages.length) foldMessages(messages);
        if (!older) {
            if (preview) {
                if (initial) {
                    // Re-read exactly this first page on exit, then catch up from
                    // its revision, even if more than a page arrived in between.
                    const last = frame.messages.at(-1);
                    if (last) thread.previewBefore = last.id + 1;
                    thread.cursor = frame.cursor;
                }
                thread.previewCursor = frame.cursor;
            } else if (resume) {
                thread.previewBefore = null;
            } else {
                thread.cursor = frame.cursor;
                thread.previewCursor = null;
            }
            more = resume || (!initial && frame.messages.length >= 50 && frame.cursor > cursor);
        }
        transcriptStatus(thread);
        if (activeTab === "conversation") {
            if (older) viewport.scrollTop = oldOffset + viewport.scrollHeight - oldHeight;
            else if (wasNearBottom || initial) {
                latest.hidden = true;
                viewport.scrollTop = viewport.scrollHeight;
            } else if (thread.rows.size > count) latest.hidden = false;
            if (thread.reading) {
                const saved = thread.reading;
                if (thread.rows.size < saved.messages && frame.messages.length === 50) {
                    thread.pending = false;
                    return await refreshMessages(true);
                }
                if (!saved.bottom && Number.isFinite(saved.offset)) viewport.scrollTop = saved.offset;
                thread.reading = null;
            }
        }
    } catch {
        if (conversation === thread) status("Conversation unavailable", "lost",
            thread.rows.size ? "" : "Could not load messages. Retrying…");
        return;
    } finally {
        thread.pending = false;
    }
    if (more || preview !== Boolean(section)) return refreshMessages();
}

// Only the active composer handles Enter. Pass through line breaks and IME
// confirmation, including the 229 keydown some browsers emit at composition end.
function bindSendKeys(draft, send) {
    draft.onkeydown = event => {
        if (event.defaultPrevented || event.key !== "Enter" || event.shiftKey || event.altKey ||
            event.isComposing || event.keyCode === 229) return;
        event.preventDefault();
        if (!event.repeat && !send.disabled && draft.value.trim()) draft.form.requestSubmit(send);
    };
}

bindSendKeys(el("draft"), el("send"));
el("older").onclick = () => refreshMessages(true);
el("compose").onsubmit = async event => {
    event.preventDefault();
    const thread = conversation;
    const draft = el("draft");
    const content = draft.value;
    if (!thread || el("compose-fields").hidden || thread.sending || !content.trim()) return;
    const direct = thread.id === DIRECT;
    // The user can leave and reopen the direct thread while the POST is in flight.
    const stillHere = () => conversation === thread || (direct && selected === DIRECT);
    if (direct && directBlocked()) return;
    if (direct) directSending = true;
    thread.sending = true;
    el("send").disabled = true;
    el("send-error").textContent = "";
    try {
        const body = {content, priority:el("priority").value};
        if (direct) body.request = requestKey(content, body.priority);
        const response = await fetch(endpoint(thread.id), {method:"POST",
            headers:{...headers, "Content-Type":"application/json"},
            body:JSON.stringify(body)});
        if (direct && response.status === 409) {
            const reason = await response.json().catch(() => ({}));
            const known = ["unavailable","unverified"].includes(reason?.direct_capability);
            showSupervisor({...supervisor, direct_capability:known ? reason.direct_capability : "unverified",
                detail:known && reason.error || "Direct messaging support is unverified."});
            if (selected === DIRECT) supervisorStatus();
            return;
        }
        if (!response.ok) throw Error();
        const message = await response.json();
        if (direct && (message.task_id !== DIRECT || message.sender !== "user" ||
            message.receiver !== "supervisor" || !Number.isSafeInteger(message.id) || message.content !== content.trim())) throw Error();
        if (direct) directAttempt = null;
        const reading = readTab("reading."+thread.id);
        if (drafts.get(thread.id) === content) {
            drafts.delete(thread.id);
            if (reading.draft === content) writeTab("reading."+thread.id, {...reading,draft:"",request:undefined});
        }
        if (stillHere()) {
            if (draft.value === content) draft.value = "";
            renderMessage(message, conversation);
            foldMessages(messages);
            status("Conversation connected", "attached");
            latest.hidden = true;
            if (activeTab === "conversation") viewport.scrollTop = viewport.scrollHeight;
            else conversation.followLatest = true;
        }
    } catch {
        if (stillHere()) el("send-error").textContent = direct ?
            "Delivery unconfirmed. Retry the same message to avoid sending it twice." : "Message could not be sent. Try again.";
    } finally {
        thread.sending = false;
        if (direct) directSending = false;
        if (stillHere()) el("send").disabled = direct && directBlocked();
    }
};
el("draft").oninput = () => { if (selected) drafts.set(selected, el("draft").value); };

// Whether a session is alive is what the server found in tmux for this frame
// (task.liveness). What the session was last seen doing is history: it is only
// ever shown as "last seen", with its age, and never for a task that runs.
const standings = {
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
// Reading state and unsent text belong to this tab. Never copy the transcript
// into storage. Keep the drawer independent of the desktop inspector.
function readTab(key) {
    try { return JSON.parse(sessionStorage.getItem("autopilot." + key)) || {}; }
    catch { return {}; }
}
function writeTab(key, value) {
    try { sessionStorage.setItem("autopilot." + key, JSON.stringify(value)); } catch {}
}
const initial = readTab("selection");
let briefing = initial.briefing ?? !initial.id;
const expandedProjects = new Set(Array.isArray(initial.projects) ? initial.projects : []);
const paneKey = (id, wide) => (wide ? "desk." : "drawer.") + id;
function remember(thread = conversation) {
    if (!thread) return;
    captureGroups();
    const state = {
        section, filter:thread.filter, expanded:[...thread.expanded],
        top:el("overview").scrollTop, activity:activity.scrollTop, topic:el("topic-view").scrollTop,
        indexed:thread.index.notes.size, history:thread.activity.notes.size, combined:thread.combined.notes.size
    };
    writeTab(paneKey(thread.id, docked), state);
    writeTab("selection", {id:thread.id, ...sidebarState()});
    const draft = el("draft").value, priority = el("priority").value;
    const attempt = thread.id === DIRECT && directAttempt?.content === draft ? directAttempt : null;
    writeTab("reading."+thread.id, {draft, priority, request:attempt?.key, requestPriority:attempt?.priority,
        offset:viewport.scrollTop, bottom:nearBottom(), messages:thread.rows.size});
}
function recover(thread, mode) {
    const state = readTab(paneKey(thread.id, window.innerWidth >= 1100));
    const reading = readTab("reading."+thread.id);
    // A previous Console added text to some requests. Show the exact payload
    // of an unconfirmed send so the user can retry it with the same key.
    if (thread.id === DIRECT && reading.request && reading.requestTask && typeof reading.draft === "string")
        reading.draft = "Create a task: " + reading.draft;
    if (typeof reading.draft === "string" && !drafts.has(thread.id)) drafts.set(thread.id, reading.draft);
    el("draft").value = drafts.get(thread.id) || "";
    el("priority").value = ["low","normal","high","urgent"].includes(reading.priority) ? reading.priority : "normal";
    thread.reading = reading;
    if (thread.id === DIRECT && reading.request && !directAttempt && reading.draft === el("draft").value)
        directAttempt = {key:reading.request, content:reading.draft,
            priority:reading.requestPriority ?? reading.priority};
    if (thread.id === DIRECT || mode === "reply" || mode === "read") return;
    if (!["overview","activity"].includes(state.section)) return;
    thread.expanded = new Set(Array.isArray(state.expanded) ? state.expanded : []);
    thread.restore = state;
    if (mode === "inspect" || mode === "link") return;
    if (typeof state.filter === "string" && state.filter && state.filter.length < 230 && state.section === "activity") {
        chooseTopic(state.filter);
        return;
    }
    showPanel(state.section);
}

function select(id, force = false, mode = "") {
    const task = tasks.find(t => t.id === id);
    const direct = id === DIRECT;
    const title = direct ? "Supervisor" : task?.title || "Conversations";
    const changed = selected !== id;
    if (changed && promptRequest) closePrompt();
    if (changed) remember();
    selected = id;
    if (changed) queueAddress();
    for (const row of rows.values()) row.firstElementChild.setAttribute("aria-current", String(row.dataset.task === id));
    el("supervisor-link").setAttribute("aria-current", String(direct));
    document.title = title + " · Autopilot";
    syncReport(task);
    const canSend = direct || Boolean(task && task.status !== "closed");
    el("compose").hidden = !direct && !task;
    el("compose-fields").hidden = !canSend;
    el("compose").dataset.readOnly = String(!canSend);
    if (changed) closePanel();
    details.disabled = !task;
    details.hidden = el("workspace-tabs").hidden = direct;
    el("conversation-panel").dataset.direct = String(direct);
    el("task-heading").hidden = direct;
    el("workspace-title").hidden = !direct;
    if (direct && el("workspace-title").textContent !== title) el("workspace-title").textContent = title;
    el("state-dot").hidden = !direct && !task;
    if (!direct) {
        el("supervisor-notice").hidden = el("draft-only").hidden = true;
        el("priority-control").hidden = el("send").hidden = false;
        el("draft").removeAttribute("aria-describedby");
        el("state-dot").dataset.state = task?.liveness || "unknown";
        el("state-dot").textContent = task?.status === "closed" ? "Closed" : task?.liveness || "";
    }
    el("detail-name").textContent = task?.title || "";
    el("task-reference").textContent = task?.outcome || "";
    el("detail-name").title = task?.id || "";
    el("task-name").textContent = title;
    el("task-name").title = task ? task.title + " · " + task.id : "";
    el("tag-draft").hidden = !canSend || changed || !conversation?.filter || conversation.filter === unassigned;
    if (changed) {
        el("conversation-panel").setAttribute("role", direct ? "region" : "tabpanel");
        el("conversation-panel").setAttribute("aria-labelledby", direct ? "workspace-title" : "conversation-tab");
        el("draft").title = direct ? "Message the Supervisor directly" : "Use [topic:slug] to tag a message";
        el("accept-panel").hidden = el("dispatch").hidden = true;
        el("duration").open = el("pr-status").open = false;
        for (const id of ["past","issues"]) {
            const group = el(id);
            group.ontoggle = group.capture = null;
            group.open = false;
        }
        el("fallback-plan").hidden = false;
        el("dispatch-error").textContent = el("history-error").textContent = "";
        el("more-notes").hidden = true;
        for (const key of ["criteria","work-list","past-list","issues-list","open-blocks",
            "phase","pr-status","coverage","schedule","phase-time","todo-counts"]) el(key).replaceChildren();
        el("progress").hidden = el("summary-data").hidden = true;
        el("summary-error").hidden = false;
        el("summary-error").textContent = "Loading overview…";
        el("elapsed").textContent = "";
        el("quick-status").textContent = "";
        const option = document.createElement("option");
        option.value = "";
        option.textContent = "Filter by topic";
        el("changes-heading").hidden = false;
        el("topic").replaceChildren(option);
        el("topic").value = "";
        el("all-topics").hidden = el("topic-view").hidden = el("topic-older").hidden = true;
        el("topic-list").replaceChildren();
        el("viewport").hidden = false;
        activity.hidden = true;
        el("overview").scrollTop = activity.scrollTop = 0;
        timeline.replaceChildren();
        el("activity-task").textContent = el("activity-time").textContent = "";
        el("activity-status").textContent = "Loading activity…";
        el("activity-older").hidden = true;
        conversation?.controller.abort();
        conversation = direct || task ? {id, index:newFeed(), expanded:new Set(), activity:newFeed(), combined:newFeed(), known:new Set(), filter:"", cursor:null,
            rows:new Map(), controller:new AbortController(), scrollOffset:0, followLatest:true} : null;
        messages.replaceChildren();
        latest.hidden = true;
        el("older").hidden = true;
        if (conversation) {
            status("Connecting to conversation", "connecting");
            recover(conversation, mode);
            if (mode === "inspect") showPanel("overview");
        }
        else el("draft").value = "";
        el("send-error").textContent = "";
        el("send").disabled = false;
    }
    if (direct) supervisorStatus();
    if (task) refreshSummary();
    if (!conversation) status("Idle", "idle", "No open conversations");
    else if (changed || force) refreshMessages();
}

const deletedTasks = new Set();
const showDeletion = deletionDialog(id => {
    deletedTasks.add(id);
    tasks = tasks.filter(t => t.id !== id);
    if (selected === id) openHome(false);
    drafts.delete(id);
    for (const key of ["reading.", "shared.", "desk.", "drawer."]) {
        try { sessionStorage.removeItem("autopilot." + key + id); } catch {}
    }
    reconcile(tasks);
    showHealth(lastHealth);
});

function taskRow(id) {
    const row = node("div", "", "task-row");
    const button = node("button");
    button.append(node("strong"), node("small"), roleIcon("Closed"));
    button.onclick = () => {
        if (taskPicker.open) taskPicker.close();
        if (briefing) openConversation(id);
        else select(id);
    };
    const remove = node("button", "", "delete-task icon-button");
    remove.append(roleIcon("Delete"));
    remove.setAttribute("aria-haspopup","dialog");
    remove.onclick = () => showDeletion(tasks.find(t => t.id === id));
    row.append(button, remove);
    row.dataset.task = id;
    return row;
}

function pendingCount(task) {
    return task.status === "closed" ? 0 : task.decisions || 0;
}
// Use the same marker for a repository in navigation and its task rows.
// Keep the label as the identifier. Colors can repeat in large workspaces.
function projectMark(label) {
    const icon = roleIcon("project");
    let value = 0;
    for (const ch of label.toLowerCase()) value = (value * 31 + ch.codePointAt(0)) >>> 0;
    icon.setAttribute("class", "project-mark");
    icon.setAttribute("data-color", String(value % 6));
    return icon;
}
function projectRow(name, label) {
    const group = node("div", "", "project-group");
    const head = node("div", "", "project-head");
    const caret = node("button", "", "project-caret");
    caret.setAttribute("aria-label", "Tasks in " + label);
    const button = node("button", "", "project-label");
    const count = node("span", "", "project-count");
    const caption = node("span", label);
    button.append(projectMark(label), caption, count);
    button.onpointerenter = () => { button.title = caption.scrollWidth > caption.clientWidth ? label : ""; };
    button.dataset.project = label;
    const list = node("div", "", "project-tasks");
    head.append(caret, button);
    group.append(head, list);
    const item = {name, group, button, count, label, list, tasks:[], setExpanded};
    function setExpanded(expand) {
        list.hidden = !expand;
        caret.setAttribute("aria-expanded", String(expand));
        if (item.members.size) button.removeAttribute("aria-expanded");
        else button.setAttribute("aria-expanded", String(expand));
    }
    caret.onclick = () => {
        const expand = item.list.hidden;
        const query = search.value.trim().toLowerCase();
        if (query) item.filteredFold = expand ? "" : query;
        else if (expand) expandedProjects.add(name);
        else expandedProjects.delete(name);
        setExpanded(expand);
    };
    button.onclick = () => item.members.size ? openHome(true, undefined, name) : caret.onclick();
    return item;
}

function renderTasks(nav, group, name, used) {
    const members = new Map(), titles = new Set(), duplicates = new Set();
    for (const task of group) {
        if (titles.has(task.title)) duplicates.add(task.title);
        titles.add(task.title);
    }
    group.forEach((task, index) => {
        const key = JSON.stringify([name,task.id]);
        used.add(key);
        if (!rows.has(key)) rows.set(key, taskRow(task.id));
        const row = rows.get(key);
        row.dataset.closed = String(task.status === "closed");
        row.searchText = [name || "Unassigned", task.title, task.id].join(" ").toLowerCase();
        const [button, remove] = row.children;
        remove.hidden = !["ended", "not launched", "closed"].includes(task.liveness);
        remove.title = "Delete task · " + task.title;
        remove.setAttribute("aria-label", remove.title);
        button.children[0].textContent = task.title;
        button.dataset.state = task.liveness;
        const opened = Number.isFinite(task.created) ? "Opened " +
            new Date(task.created * 1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"}) : "";
        const live = task.status === "closed" ? "Closed" : task.liveness !== "running" ? standings[task.liveness] || "Worker exited"
            : task.attention ? "Needs attention" : "Active";
        const unread = task.unread ? task.unread + " unread" : "";
        // An open time says nothing about a session that is gone: its last sighting does.
        const detail = task.liveness !== "running" && task.liveness !== "not launched" ? lastSeen(task) : opened;
        const needs = pendingCount(task);
        button.dataset.needs = String(needs > 0);
        button.dataset.unread = String(!!unread);
        button.children[1].hidden = !needs;
        button.children[1].textContent = needs ? "Needs you · " + needs : live;
        button.title = [task.title, needs ? "Needs you · " + needs : "", live, detail, unread].filter(Boolean).join(" · ");
        button.setAttribute("aria-label",button.title);
        const memberTask = duplicates.has(task.title) ? {...task, title:task.title + " · " + task.id} : task;
        channels.renderRow(row, memberTask, name, members);
        if (nav.children[index] !== row) nav.insertBefore(row, nav.children[index] || null);
    });
    return members;
}

function reconcile(list) {
    tasks = list.filter(t => !deletedTasks.has(t.id));
    if (promptRequest && !tasks.some(t => t.id === promptRequest.id)) closePrompt();
    const nav = el("project-switcher");
    const focused = document.activeElement;
    const hadNavFocus = nav.contains(focused);
    const used = new Set();
    const previous = new Map(directory);
    directory.clear();
    const groups = new Map();
    for (const task of tasks) {
        for (const label of task.projects?.length ? task.projects : [""]) {
            const name = label.toLowerCase();
            if (!groups.has(name)) groups.set(name, {name, label:label || "Unassigned", tasks:[], latest:0, live:false});
            const group = groups.get(name);
            if (group.tasks.at(-1) === task) continue;
            group.tasks.push(task);
            group.live ||= task.status !== "closed" && task.liveness === "running";
            group.latest = Math.max(group.latest, task.created || 0, task.last_exchange?.at || 0);
        }
    }
    const byDecision = (a,b) => pendingCount(b) - pendingCount(a) ||
        Number(a.status === "closed") - Number(b.status === "closed");
    const ordered = [...groups.values()].sort((a,b) => Number(b.live) - Number(a.live) ||
        b.latest - a.latest || a.name.localeCompare(b.name));
    ordered.forEach(({name, label, tasks:group}, i) => {
        const item = previous.get(name) || projectRow(name, label);
        previous.delete(name);
        directory.set(name, item);
        group.sort(byDecision);
        item.tasks = group.filter(t => t.status !== "closed");
        item.members = renderTasks(item.list, group, name, used);
        if (item.members.size) item.button.setAttribute("aria-controls", "channels");
        else item.button.removeAttribute("aria-controls");
        const needs = group.reduce((n,t) => n + pendingCount(t), 0);
        item.count.textContent = String(needs || group.length);
        item.count.title = needs ? "Needs you · " + needs : group.length + (group.length === 1 ? " task" : " tasks");
        item.count.dataset.needs = String(Boolean(needs));
        item.button.setAttribute("aria-label", item.label + " · " + group.length +
            (group.length === 1 ? " task" : " tasks") + (needs ? " · Needs you · " + needs : ""));
        if (nav.children[i] !== item.group) nav.insertBefore(item.group, nav.children[i] || null);
    });
    for (const item of previous.values()) item.group.remove();
    for (const [key, row] of rows) if (!used.has(key)) {
        row.remove();
        rows.delete(key);
    }
    filterList();
    const preferredId = selected || initial.id;
    tasksLoaded = true;
    if (pendingLink) followLink(pendingLink);
    else if (channelsOpen) channels.update();
    else if (briefing) refreshBriefing();
    else if (preferredId === DIRECT) select(DIRECT);
    // A deletion in a different tab must never acknowledge a different inbox.
    else if (preferredId && (selected || tasks.length) && !tasks.some(t => t.id === preferredId)) openHome(false);
    else select(tasks.length ? preferredId || tasks[0].id : "");
    if (!settingsOpen() && !addressQueued) writeAddress(workspaceAddress(), true);
    if (hadNavFocus && !nav.contains(document.activeElement)) {
        const target = nav.contains(focused) ? focused : search;
        if (target !== document.activeElement) target.focus({preventScroll:true});
    }
}

// The supervisor view reads plans, not inboxes. Only opening a conversation
// should acknowledge replies, including when restoring a tab after a reload.
const channels = projectTeams();
let channelsOpen = false;
let briefRequest, briefKey, briefMembers, briefRefresh = 0, briefSnapshot = "";
function displayBriefing(open, map = false) {
    if (promptRequest) closePrompt();
    if (!map) {
        for (const item of directory.values()) item.button.setAttribute("aria-current", "false");
    }
    briefing = open;
    channelsOpen = open && map;
    if (!channelsOpen) channels.close();
    el("brief-link").setAttribute("aria-current", String(open && !map));
    el("workspace-title").hidden = !open;
    el("briefing").hidden = !open || map;
    el("channels").hidden = !channelsOpen;
    el("workspace-title").textContent = map ? "Projects" : "Briefing";
    el("workspace-title").title = "";
    for (const id of ["task-heading", "workspace-tabs", "details"]) el(id).hidden = open;
    for (const tab of workspaceTabs) el(tab + "-panel").hidden = open || tab !== activeTab;
    if (open) document.title = el("workspace-title").textContent + " · Autopilot";
    if (!open || map) {
        briefRequest?.abort();
        briefRequest = null;
        briefRefresh = 0;
    }
}
function sidebarState() {
    return {projects:[...expandedProjects]};
}
function saveBriefing() {
    writeTab("selection", {briefing:true, channels:channelsOpen, ...sidebarState()});
}
function openHome(map, id, project) {
    if (taskPicker.open) taskPicker.close();
    if (!briefing) select("");
    displayBriefing(true, map);
    queueAddress();
    if (map) {
        const request = channels.update(id, project);
        saveBriefing();
        return request;
    }
    saveBriefing();
    el("briefing").focus();
    refreshBriefing();
}
el("brief-link").onclick = () => openHome(false);
el("supervisor-link").onclick = () => {
    if (taskPicker.open) taskPicker.close();
    openConversation(DIRECT);
};
function findProject() {
    if (phoneLayout && !taskPicker.open) taskPicker.showModal();
    else if (!phoneLayout && prefs.collapsed) preference("collapsed", false);
    search.focus();
}
el("find-project").onclick = findProject;
window.addEventListener("keydown", event => {
    if (event.key !== "/" || event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey ||
        event.isComposing || event.repeat || settingsOpen() || deleteDialog.open || promptDialog.open || (inspector.open && !docked) ||
        event.target?.isContentEditable || ["TEXTAREA","INPUT","SELECT"].includes(event.target?.tagName)) return;
    event.preventDefault();
    findProject();
});
function openConversation(id, mode, todo) {
    if (id !== DIRECT && !tasks.some(t => t.id === id)) return;
    displayBriefing(false);
    activateTab("conversation", id);
    if (mode === "read" && id === selected) closePanel();
    select(id, false, mode);
    if (mode === "reply") {
        closePanel();
        const draft = el("draft");
        // Never attach a new decision to an existing unsent message.
        if (!draft.value) {
            const topic = todo.topics.length === 1 ? todo.topics[0] : "todo-" + todo.id;
            draft.value = "[topic:" + topic + "] ";
            draft.oninput();
        }
        draft.focus();
    } else if (!section) viewport.focus();
}
function briefAction(task, label, mode, todo) {
    const button = node("button", label, "brief-action");
    button.dataset.action = [task.id, mode, todo?.id].join(":");
    button.setAttribute("aria-label", label + " · " + task.title + (todo ? " · " + brief(todo.text) : ""));
    button.onclick = () => openConversation(task.id, mode, todo);
    return button;
}

function monitoring(todo) {
    return todo.status === "in_progress" && (todo.ongoing || /\[ongoing\]/i.test(todo.text));
}
function remaining(todo, now) {
    if (todo.status === "blocked" && workState(todo) !== "Waiting for CI") return "On hold";
    if (monitoring(todo)) return "Ongoing";
    const match = /\[eta:(\d{4}-\d\d-\d\dT\d\d:\d\d)Z\]/i.exec(todo.text);
    if (match) {
        const date = new Date(match[1].toUpperCase() + "Z");
        if (Number.isFinite(+date) && date.toISOString().slice(0,16) === match[1].toUpperCase()) {
            const seconds = +date / 1000 - now;
            return seconds <= 0 ? "Estimate expired" : (seconds < 60 ? "<1m" : "~" + age(seconds)) + " left";
        }
    }
    return "";
}
function briefDescription(todo, taskId) {
    const value = brief(todo.text);
    if (todo.status === "blocked" || value.length <= 72 && !value.includes("\n")) return node("span", value);
    const fold = node("details", "", "brief-description");
    fold.dataset.key = "description:" + taskId + ":" + todo.id;
    const toggle = node("summary");
    toggle.append(node("span", value));
    fold.append(toggle);
    return fold;
}
function briefTodo(todo, now, taskId) {
    const item = node("li", "", "brief-todo");
    const state = workState(todo);
    const progress = fraction(todo.text.match(/\[progress:([^\]]+)\]/i)?.[1]);
    const label = /\[next\]/i.test(todo.text) && state === "Queued" ? "Next" : state;
    const text = node("div");
    const owner = todo.text.match(/\[owner:(worker|supervisor)\]/i)?.[1];
    text.append(briefDescription(todo, taskId));
    const meta = node("small", [label, owner, progress?.value, "Updated " + shortStamp(todo.at)].filter(Boolean).join(" · "));
    meta.title = stamp(todo.at);
    text.append(meta);
    item.dataset.state = state;
    item.append(text);
    const eta = remaining(todo, now);
    if (eta) {
        const estimate = node("span", eta, "brief-eta");
        estimate.title = todo.text.match(/\[eta:([^\]]+)\]/i)?.[1] || eta;
        item.append(estimate);
    }
    return item;
}
// Show what shipped and what is left to verify. A merged PR or completed
// checklist alone does not mean the user's acceptance criteria have been met.
function deliverySummary(plan) {
    const parts = [];
    const pr = plan?.pr;
    if (pr) {
        const state = pr.state === "MERGED" ? "merged" : pr.state === "CLOSED" ? "closed without merge" :
            pr.changes ? "changes requested" : pr.checks?.failing ? "CI failed" : pr.draft ? "draft" :
            pr.checks?.pending ? "CI pending" : "open";
        parts.push("PR " + pr.topic + " " + state);
    }
    const checks = (plan?.acceptance?.items || []).map(assessment);
    if (checks.some(c => c.status !== "Unverified")) {
        const met = checks.filter(c => c.status === "Met").length;
        const gap = checks.find(c => ["Unmet", "Partial"].includes(c.status));
        parts.push(met + "/" + checks.length + (checks.length === 1 ? " criterion met" : " criteria met"));
        if (gap) parts.push(gap.field("gap"));
    }
    return parts.join(" · ");
}

// Only a single outstanding item can supply a finish estimate for the whole task.
function taskSignal(task, plan, work, needsUser, now) {
    const blocks = plan?.blocks.length || 0;
    const state = work.length ? workState(work[0]) : "";
    const live = task.liveness === "running";
    const blocked = blocks || state === "Blocked";
    const priority = needsUser ? 0 : blocked ? 1 : !plan ? 2 : 3;
    let label = live ? "Running" : standings[task.liveness] || "Worker exited";
    if (needsUser) label = "Needs you";
    else if (blocks) {
        const count = blocks + (blocks === 1 ? " blocker" : " blockers");
        label = live ? count : task.liveness === "ended" ? "Exited · " + count : label;
    } else if (live && !plan) label = "Unavailable";
    else if (live && ["Blocked","Waiting for CI","Queued"].includes(state)) label = state;
    const estimate = !live || !plan || needsUser || blocked || !work.length ? "" :
        work.every(monitoring) ? "Ongoing" : work.length === 1 ? remaining(work[0], now) : "";
    const specific = !live || priority < 3 || ["Waiting for CI","Queued"].includes(state);
    return {label, estimate, priority, specific, tone:priority < 3 ? "warn" : specific ? "idle" : "live"};
}

// Rotate individual squares so their size and spacing scale with the meter.
// Leave at least one square unfilled until every finite step has finished.
function stepRing(done, total) {
    const ring = document.createElementNS(svgNamespace, "svg");
    ring.setAttribute("class", "step-ring");
    ring.setAttribute("viewBox", "0 0 64 64");
    const count = 28;
    const lit = done === total ? count : Math.min(count - 1, Math.round(count * done / total));
    for (let i = 0; i < count; i++) {
        const block = document.createElementNS(svgNamespace, "rect");
        block.setAttribute("x", "29.5");
        block.setAttribute("y", "0.5");
        block.setAttribute("width", "5");
        block.setAttribute("height", "5");
        block.setAttribute("transform", "rotate(" + (i + .5) * 360 / count + " 32 32)");
        if (i < lit) block.setAttribute("fill", "currentColor");
        ring.append(block);
    }
    return ring;
}
function taskBrief(task, plan, work, requests, now) {
    const needsUser = requests.length > 0;
    const order = t => /\[next\]/i.test(t.text) && t.status === "pending" ? 3.5 : workOrder.indexOf(workState(t));
    work.sort((a,b) => order(a) - order(b) || b.at - a.at);
    const signal = taskSignal(task, plan, work, needsUser, now);
    const row = node("article", "", "brief-task");
    row.dataset.priority = signal.priority;
    const panel = node("details");
    panel.dataset.key = "task:" + task.id;
    const summary = node("summary");
    const title = node("span", task.title, "brief-name");
    title.title = task.title;
    const name = node("span", "", "brief-subject");
    name.append(title);
    const result = deliverySummary(plan);
    const origin = node("span", "", "brief-origin");
    for (const project of task.projects || []) {
        const repo = node("span", "", "brief-project");
        repo.append(projectMark(project), node("span", project));
        origin.append(repo);
    }
    if (result) {
        const outcome = node("span", result, "brief-outcome");
        outcome.title = result;
        origin.append(outcome);
    }
    name.append(origin);
    const done = (plan?.todos || []).filter(t => t.status === "done").sort((a,b) => b.at - a.at);
    const total = plan?.todos.length || 0;
    const cancelled = plan?.todos.filter(t => t.status === "cancelled").length || 0;
    const {finite, label} = progressCounts(total, done.length, work.filter(monitoring).length, cancelled);
    // A task may be monitoring continuously or have no recorded plan. Neither
    // is zero progress. Only give a percentage to a measured, finite plan.
    const progress = node("span", "", "brief-progress");
    progress.setAttribute("aria-hidden", "true");
    if (label || !finite) {
        const text = label ? (signal.estimate === "Ongoing" ? done.length + " done" : label) :
            plan ? "No steps recorded" : "Progress unavailable";
        origin.append(node("span", text, label ? "step-count" : "sr"));
        progress.append(roleIcon(label && signal.estimate === "Ongoing" ? "monitor" : "Todo"));
        progress.title = text;
    } else {
        const ratio = done.length / finite;
        const percent = done.length === finite ? 100 : Math.min(99, Math.round(100 * ratio));
        const count = done.length + "/" + finite + " done";
        progress.dataset.complete = String(done.length === finite);
        progress.append(stepRing(done.length, finite), node("span", percent + "%"));
        progress.title = count;
        origin.append(node("span", count, "step-count"));
    }
    const state = node("span", signal.label, "brief-state");
    state.dataset.tone = signal.tone;
    const activity = node("span", "", "brief-activity");
    activity.append(state);
    if (signal.estimate) {
        const estimate = node("span", signal.estimate, "brief-eta");
        if (signal.estimate === "Estimate expired") estimate.dataset.tone = "warn";
        activity.append(estimate);
    }
    // A fresh poll or a live worker heartbeat is not progress. Use dated work events.
    const events = [...(plan?.todos || []), ...(plan?.blocks || []), ...(plan?.acceptance?.items || []), plan?.pr];
    const at = events.reduce((latest, event) => Number.isFinite(event?.at) ? Math.max(latest, event.at) : latest, 0);
    const updated = node(at ? "time" : "span", at ? shortStamp(at) : "", "brief-updated");
    if (!at) updated.append(node("span", "Update time unavailable", "sr"));
    if (at) {
        updated.title = "Updated " + stamp(at);
        updated.setAttribute("datetime", new Date(at * 1000).toISOString());
        updated.setAttribute("aria-label", updated.title);
    }
    summary.append(progress, name, activity, updated);
    const header = node("header");
    const chat = briefAction(task, "Conversation", "read");
    chat.className = "brief-chat icon-button";
    chat.title = "Open conversation";
    chat.textContent = "";
    chat.append(roleIcon("Conversation"));
    panel.append(summary, header);
    row.append(panel, chat);
    const status = node("div", "", "brief-meta");
    status.append(node("span", task.liveness === "running" ? "Worker running" :
        standings[task.liveness] || "Worker exited"));
    if (task.supervisor) status.append(node("span", "Supervisor " + task.supervisor));
    if (Number.isInteger(task.worker_messages)) {
        const link = node("button", agentCount(task.worker_messages), "brief-channel");
        link.dataset.action = task.id + ":channel";
        link.setAttribute("aria-label", "Open project conversation · " + task.title);
        link.onclick = () => openHome(true, task.id);
        status.append(link);
    }
    const prompt = node("button", "Initial prompt", "brief-prompt");
    prompt.dataset.action = task.id + ":prompt";
    prompt.setAttribute("aria-haspopup", "dialog");
    prompt.onclick = () => showPrompt(task.id);
    status.append(prompt);
    header.append(status, briefAction(task, "Details", "inspect"));
    const notice = node("span", "", "brief-alert");
    const facts = node("div", "", "brief-monitor");
    panel.append(facts);
    monitorRows.set(task.id, {state, signal, notice, facts});
    if (!plan) {
        panel.append(node("p", "Plan unavailable. Retrying…", "brief-warning"));
        return row;
    }
    if (cancelled) status.append(node("span", cancelled + " cancelled"));
    const content = node("div", "", "brief-content");
    const main = node("div", "", "brief-work");
    if (needsUser) {
        const jump = node("button", requests.length === 1 ? "View decision" :
            "View " + requests.length + " decisions", "brief-action brief-jump");
        jump.dataset.action = task.id + ":decisions";
        jump.onclick = () => requests[0].querySelectorAll("button")[0].focus();
        main.append(jump);
    }
    // Keep task obstacles distinct from the execution plan. A blocked todo may
    // have no corresponding obstacle record, and either can need attention.
    const blocked = work.filter(todo => workState(todo) === "Blocked");
    const steps = work.filter(todo => workState(todo) !== "Blocked");
    if (plan.blocks.length || blocked.length) {
        const group = node("section", "", "brief-blocks");
        const n = plan.blocks.length;
        const label = n ? n + " unresolved " + (n === 1 ? "block" : "blocks") : "";
        const stalled = blocked.length ? blocked.length + " blocked " + (blocked.length === 1 ? "step" : "steps") : "";
        group.append(node("h3", [label, stalled].filter(Boolean).join(" · ")));
        const obstacles = node("ul");
        for (const block of plan.blocks) {
            const item = node("li");
            item.append(node("strong", block.title));
            if (block.reason && block.reason !== block.title) item.append(node("p", block.reason));
            obstacles.append(item);
        }
        for (const todo of blocked) obstacles.append(briefTodo(todo, now, task.id));
        group.append(obstacles);
        main.append(group);
    }
    if (steps.length) {
        main.append(node("h3", "Current work"));
        const list = node("ul");
        const queued = steps.filter(todo => workState(todo) === "Queued" && !/\[next\]/i.test(todo.text));
        const later = new Set(queued.length > 4 ? queued.slice(2) : []);
        for (const todo of steps) if (!later.has(todo)) list.append(briefTodo(todo, now, task.id));
        main.append(list);
        if (later.size) {
            const queue = node("details", "", "brief-queue");
            queue.dataset.key = "queue:" + task.id;
            const rest = node("ul");
            for (const todo of later) rest.append(briefTodo(todo, now, task.id));
            queue.append(node("summary", later.size + " more queued items"), rest);
            main.append(queue);
        }
    } else if (!total && !plan.blocks.length) main.append(node("p", "No local plan recorded"));
    if (done.length) {
        const recent = node("div", "", "brief-recent");
        recent.append(node("small", "Last completed · " + shortStamp(done[0].at)), briefDescription(done[0], task.id));
        main.append(recent);
    }
    if (plan.queue) main.append(node("small", Object.keys(plan.queue.issues).length +
        " open issues · " + plan.queue.repo + " snapshot · " + shortStamp(plan.queue.at)));
    content.append(main);
    panel.append(content);
    return row;
}

function renderBriefing(frames) {
    const now = Date.now() / 1000;
    const snapshot = JSON.stringify([Math.floor(now / 60),frames]);
    if (snapshot === briefSnapshot) return;
    briefSnapshot = snapshot;
    const running = [], waiting = [], decisions = [];
    let withheld = false;
    const panels = Array.from(el("briefing").querySelectorAll("details"));
    const expanded = new Set(panels.filter(r => r.open).map(r => r.dataset.key));
    const focus = document.activeElement;
    const focusKey = el("briefing").contains(focus) && focus.dataset.action;
    const focusedSummary = panels.find(panel => panel.firstElementChild === focus)?.dataset.key;
    monitorRows.clear();
    for (const {task, plan, notes} of frames) {
        const before = decisions.length;
        const work = [];
        for (const todo of plan?.todos || []) {
            if (["done","cancelled"].includes(todo.status)) continue;
            // Filtering a blocked note can also remove its decision tag.
            if (todo.status === "blocked" && todo.text === "Content withheld") withheld = true;
            const request = pendingDecision(todo, notes);
            if (!request && workState(todo) !== "Needs you") {
                work.push(todo);
                continue;
            }
            const box = node("div", "", "decision-item");
            const prompt = node("div");
            const question = request?.question || brief(todo.text);
            prompt.append(node("strong", question));
            const source = node("small");
            const subject = node("span", task.title);
            subject.title = task.title;
            const time = node("time", shortStamp(todo.at));
            time.title = stamp(todo.at);
            time.setAttribute("datetime", new Date(todo.at * 1000).toISOString());
            source.append(subject, time);
            prompt.append(source);
            box.append(prompt, briefAction(task, "Reply", "reply", todo));
            decisions.push(box);
        }
        const target = task.liveness === "running" ? running : waiting;
        target.push(taskBrief(task, plan, work, decisions.slice(before), now));
    }
    const decisionCount = decisions.length;
    const partial = withheld || frames.some(f => f.incomplete);
    const checking = frames.some(f => f.checking);
    el("decisions").hidden = !decisionCount && !partial && !checking;
    el("decisions").dataset.empty = String(!decisionCount);
    const label = "Needs you · " + decisionCount + (partial ? " (partial)" : "");
    el("decision-label").textContent = decisionCount ? label : "Needs you";
    const announcement = decisionCount ? label : partial ? "Decision status incomplete" : "";
    if (el("decision-count").textContent !== announcement) el("decision-count").textContent = announcement;
    el("decision-list").replaceChildren(...(decisions.length ? decisions : [node("p",
        checking ? "Checking recent decisions…" :
        partial ? "Decision status incomplete" : "No decisions flagged")]));
    const priority = (a,b) => a.dataset.priority - b.dataset.priority;
    const list = [...running.sort(priority), ...waiting.sort(priority)];
    el("brief-tasks").replaceChildren(...(list.length ? list : [node("p", "No open tasks.")]));
    showTaskReadings();
    const next = Array.from(el("briefing").querySelectorAll("details"));
    for (const item of next) item.open = expanded.has(item.dataset.key);
    // Labels can repeat or change. Restore the same action, or the nearest
    // visible disclosure if the task or question moved under a closed group.
    if (!focusKey && !focusedSummary) return;
    const target = focusedSummary ? next.find(item => item.dataset.key === focusedSummary)?.firstElementChild :
        Array.from(el("briefing").querySelectorAll("button")).find(button => button.dataset.action === focusKey);
    const parent = target && next.find(item => !item.open && item.contains(target) && item.firstElementChild !== target);
    const visible = parent?.firstElementChild || target || el("briefing");
    if (visible !== focus) {
        visible.focus({preventScroll:true});
        visible.scrollIntoView?.({block:"nearest"});
    }
}

// Fetch at most three open plans at a time. No histories for ordinary plans.
// For legacy blocks check the latest read-only evidence, never the inbox.
async function refreshBriefing() {
    const open = tasks.filter(t => t.status === "open").map(({id,title,liveness,supervisor,worker_messages,decisions,projects}) =>
        ({id,title,liveness,supervisor,worker_messages,decisions,projects}));
    const key = JSON.stringify(open);
    const changed = key !== briefKey;
    if (!changed && (briefRequest || Date.now() < briefRefresh)) return;
    const members = open.map(t => t.id).join(",");
    briefKey = key;
    briefRequest?.abort();
    const controller = briefRequest = new AbortController();
    const frames = open.map(task => ({task, notes:[]}));
    const queue = frames.slice();
    if (!briefSnapshot) el("brief-notice").textContent = "Checking open tasks…";
    async function readBatch(history) {
        while (queue.length && !controller.signal.aborted) {
            const frame = queue.shift(), id = frame.task.id;
            const reader = {id, controller};
            try {
                if (history) {
                    const page = await readOverview(reader, "topics/" + encodeURIComponent(id));
                    frame.notes = page.messages.sort((a,b) => b.id - a.id);
                } else frame.plan = await readOverview(reader, "dispatch/" + encodeURIComponent(id));
            } catch { frame.incomplete = true; }
            frame.checking = false;
        }
    }
    const drain = history => Promise.all(Array.from({length:3}, () => readBatch(history)));
    await drain(false);
    if (controller.signal.aborted) return;
    for (const frame of frames) {
        if (frame.plan?.todos.some(t => workState(t) === "Blocked" && t.topics.length === 1 && /^#\d+$/.test(t.topics[0]))) {
            frame.checking = true;
            queue.push(frame);
        }
    }
    if (queue.length) {
        // The first paint must not wait for history. Keep the previous answers
        // during routine refreshes so a decision never flickers out of view.
        if (members !== briefMembers) renderBriefing(frames);
        await drain(true);
    }
    if (controller.signal.aborted) return;
    briefRequest = null;
    briefMembers = members;
    briefRefresh = Date.now() + 10000;
    el("brief-notice").textContent = frames.some(f => f.incomplete) ? "Some plans or decision history are unavailable. Retrying…" : "";
    renderBriefing(frames);
}

function bytes(value) {
    const units = ["B","KiB","MiB","GiB","TiB"];
    let index = 0;
    while (value >= 1024 && index < units.length - 1) { value /= 1024; index++; }
    return value.toFixed(index && value < 10 ? 1 : 0) + " " + units[index];
}
function utilization(meter, value, warn = true) {
    meter.hidden = !Number.isFinite(value);
    if (meter.hidden) {
        meter.removeAttribute("aria-valuenow");
        meter.style.setProperty("--fill", "0%");
        return;
    }
    const percent = Math.max(0, Math.min(100, value));
    meter.setAttribute("aria-valuenow", String(Math.round(percent * 10) / 10));
    meter.dataset.level = warn && percent >= 90 ? "high" : warn && percent >= 75 ? "elevated" : "normal";
    meter.style.setProperty("--fill", percent + "%");
}

const coreRows = new Map();
const coreToggle = el("cpu-core-count");
coreToggle.onclick = () => {
    const expanded = coreToggle.getAttribute("aria-expanded") !== "true";
    coreToggle.setAttribute("aria-expanded", String(expanded));
    el("cores").hidden = !expanded;
};
function processors(cpu) {
    const cores = cpu?.cores || [];
    for (const [id, row] of coreRows) if (!cores.some(core => core.id === id)) {
        row.remove();
        coreRows.delete(id);
    }
    const list = el("cores");
    coreToggle.hidden = !cores.length;
    coreToggle.textContent = cores.length + (cores.length === 1 ? " core" : " cores");
    list.hidden = !cores.length || coreToggle.getAttribute("aria-expanded") !== "true";
    let total = 0, sampled = 0;
    cores.forEach((core, index) => {
        let row = coreRows.get(core.id);
        if (!row) {
            row = document.createElement("div");
            row.className = "meter-row metric";
            const label = document.createElement("span");
            label.textContent = String(core.id);
            const meter = document.createElement("div");
            meter.className = "meter";
            meter.setAttribute("role","progressbar");
            meter.setAttribute("aria-label","Logical core " + core.id);
            meter.setAttribute("aria-valuemin","0");
            meter.setAttribute("aria-valuemax","100");
            meter.append(document.createElement("i"));
            const percentage = document.createElement("span");
            percentage.className = "meter-value";
            meter.append(percentage);
            const pending = document.createElement("span");
            pending.textContent = "—";
            row.append(label, meter, pending);
            coreRows.set(core.id, row);
        }
        const ready = core.state === "ready" && Number.isFinite(core.percent);
        const value = ready ? clamp(core.percent, 0, 100) : null;
        if (ready) {
            total += value;
            sampled++;
        }
        utilization(row.children[1], value);
        row.querySelector(".meter-value").textContent = ready ? Math.round(value) + "%" : "";
        row.children[2].hidden = ready;
        if (list.children[index] !== row) list.insertBefore(row,list.children[index] || null);
    });
    const average = sampled ? total / sampled : null;
    utilization(el("cpu-meter"), average);
    el("cpu").textContent = sampled ? Math.round(average) + "%" : "";
    el("cpu-detail").hidden = Boolean(sampled);
    el("cpu-detail").textContent = cores.length ? "Sampling…" : "Unavailable";
}

// Keep native disclosures and keyboard focus stable through polling.
const healthLabels = {ok:"Normal", warning:"Watch", critical:"Critical", unknown:"Unknown"};
const needsAttention = item => item?.level === "warning" || item?.level === "critical";
const sampleLabels = {paused:"Paused", idle:"Idle", collector_stopped:"Offline", starting:"Starting"};
function healthLabel(item) {
    if (item.level !== "unknown") return healthLabels[item.level];
    return sampleLabels[item.reason] || ({pending:"Pending", incomplete:"Partial"})[item.reason] || "Unknown";
}

function evidence(item) {
    const checked = Number.isFinite(item.at) ? "Checked " + new Date(item.at * 1000).toLocaleTimeString() :
        "No current sample";
    return [...(item.details || []).map(text => node("p", text)), node("p", checked, "sample-time")];
}

// Monitor samples and task plans have different refresh intervals. Only patch
// the affected row, keeping its open state and focused actions intact.
const monitorRows = new Map();
let lastHealth, readings = new Map();
const waitLabels = {ci:"Waiting for CI", review:"Awaiting review", user:"Awaiting decision",
    resources:"Waiting for resources", build:"Waiting for build", dependency:"Waiting on dependency", external:"Waiting on service"};
function showTaskReadings() {
    for (const [id, row] of monitorRows) {
        const item = readings.get(id);
        const alert = needsAttention(item);
        const signature = JSON.stringify(item || null);
        if (signature === row.signature) continue;
        row.signature = signature;
        // Decisions and blockers tell the user more than the age of a sample.
        // Never pair a healthy-looking Running badge with a progress warning.
        const {signal, state, notice} = row;
        const wait = Object.hasOwn(waitLabels, item?.wait_reason) && waitLabels[item.wait_reason];
        const stalled = alert && item.reason === "stalled";
        const issue = stalled ? "No progress seen" : "Check progress";
        const label = signal.specific ? signal.label : wait || (alert ? issue : signal.label);
        if (state.textContent !== label) state.textContent = label;
        state.dataset.tone = signal.specific ? signal.tone :
            alert ? (item.level === "critical" ? "critical" : "warn") : wait ? "idle" : signal.tone;
        const elapsed = stalled && Number.isFinite(item.metrics?.seconds) ? age(item.metrics.seconds) : "";
        const detail = elapsed ? "No new progress detected in " + elapsed + " of active time. Recorded waits are excluded." :
            alert ? healthLabel(item) + " · " + item.summary : "";
        state.title = detail;
        notice.hidden = !alert;
        notice.dataset.level = item?.level || "";
        notice.textContent = detail;
        // Keep the timing and monitor evidence together in the expanded task.
        row.facts.hidden = !item;
        const lines = item ? evidence(item) : [];
        if (item && !alert) lines.unshift(node("p", healthLabel(item) + (item.summary ? " · " + item.summary : "")));
        lines.unshift(notice);
        row.facts.replaceChildren(...lines);
    }
}

function alertCount(n) {
    return n ? n + (n === 1 ? " alert" : " alerts") : "";
}

function showHealth(snapshot) {
    lastHealth = snapshot;
    const missing = {level:"unknown", summary:"Monitor unavailable"};
    const system = snapshot?.system || missing;
    const progress = (snapshot?.progress || []).filter(item => !deletedTasks.has(item.task));
    readings = new Map(progress.map(item => [item.task, item]));
    showTaskReadings();

    // A monitor record can outlive a skipped task record. Keep that evidence
    // reachable without listing healthy tasks or duplicating any visible row.
    const open = new Set(tasks.filter(t => t.status === "open").map(t => t.id));
    const unlisted = progress.filter(item => needsAttention(item) && !open.has(item.task));
    const extra = el("unlisted-progress");
    extra.hidden = !unlisted.length;
    const key = JSON.stringify(unlisted);
    if (extra.signature !== key) {
        extra.signature = key;
        el("unlisted-label").textContent = alertCount(unlisted.length) + " outside the task list";
        el("unlisted-facts").replaceChildren(...unlisted.flatMap(item => [
            node("strong", item.task + " · " + item.summary), ...evidence(item)
        ]));
    }

    const offline = system.reason === "collector_stopped";
    el("health-note").textContent = offline ? system.summary : "";
    const count = progress.filter(needsAttention).length;
    const text = offline ? system.summary : alertCount(count);
    if (el("health-alerts").textContent !== text) el("health-alerts").textContent = text;
    for (const id of ["brief-link","task-picker-toggle"]) {
        el(id).dataset.alert = String(Boolean(text));
        el(id).setAttribute("aria-description",text ? "Supervisor health · " + text : "");
    }
}

function meters(system = {}) {
    const {cpu, memory, disk, network} = system;
    processors(cpu);
    const memoryPercent = memory ? 100 * memory.used / memory.total : null;
    const diskPercent = disk ? 100 * disk.used / disk.total : null;
    utilization(el("memory-meter"), memoryPercent);
    utilization(el("disk-meter"), diskPercent);
    const fallback = sample => sample?.state === "pending" ? "Sampling…" : "Unavailable";
    el("memory").textContent = memory ? Math.round(memoryPercent) + "%" : "";
    el("memory-detail").textContent = memory ? bytes(memory.used) + " / " + bytes(memory.total) : "Unavailable";
    el("disk").textContent = disk ? Math.round(diskPercent) + "%" : "";
    el("disk-detail").textContent = disk ? bytes(disk.free) + " free" : "Unavailable";
    const networkReady = network?.state === "ready";
    el("network-rates").hidden = !networkReady;
    el("network").textContent = networkReady ? "" : fallback(network);
    if (networkReady) {
        el("network-upload").textContent = bytes(network.up) + "/s";
        el("network-download").textContent = bytes(network.down) + "/s";
    }
}

// Closed conversations arrive a page at a time, after every one that holds an unread
// reply: the button asks for one page more, and stays while older ones remain.
const closedPage = 20;
let closedShown = closedPage;
el("older-conversations").onclick = () => { closedShown += closedPage; return refreshTasks().catch(() => {}); };
async function refreshTasks() {
    const response = await fetch("/api/tasks" + (closedShown > closedPage ? "?closed=" + closedShown : ""), {
        cache:"no-store", signal:typeof AbortSignal !== "undefined" ? AbortSignal.timeout?.(15000) : undefined});
    if (!response.ok) throw Error();
    const frame = await response.json();
    if (stopped) return null;
    // A link can point beyond the initial page of closed tasks.
    if (pendingLink?.task && frame.older && closedShown < 10000 &&
            !frame.tasks.some(task => task.id === pendingLink.task)) {
        closedShown = Math.min(closedShown * 2, 10000);
        return refreshTasks();
    }
    showSupervisor(frame.supervisor);
    reconcile(frame.tasks);
    showHealth(frame.health);
    el("older-conversations").hidden = !frame.older;
    return frame;
}

function pollTranscript() {
    if (stopped || document.hidden) return;
    return channelsOpen ? channels.refresh() : refreshMessages();
}
document.addEventListener?.("visibilitychange", pollTranscript);

let fetchingTasks = false;
async function poll() {
    if (stopped) return;
    // A slow task census or health probe must not stall the open conversation.
    setTimeout(poll, 1500);
    const transcript = pollTranscript();
    if (fetchingTasks) return transcript;
    fetchingTasks = true;
    try {
        const frame = await refreshTasks();
        if (!frame) return;
        meters(frame.system);
        if (section === "overview") refreshDispatch();
        else refreshActivity();
        el("warning").textContent = [frame.warning, frame.skipped ? "Some task records are unavailable." : ""].filter(Boolean).join(" ");
    } catch {
        meters();
        showHealth();
        showSupervisor();
        if (selected === DIRECT) supervisorStatus();
        if (!stopped) {
            if (channelsOpen) channels.offline();
            else if (briefing) el("brief-notice").textContent = "Task list unavailable. These results may be out of date.";
            el("warning").textContent = "Conversation list unavailable. Retrying…";
        }
    } finally {
        fetchingTasks = false;
    }
    await transcript;
}
el("retry").onclick = () => select(selected, true);
window.addEventListener("pagehide", () => {
    if (promptRequest) closePrompt();
    if (briefing) saveBriefing();
    else remember();
    channels.close();
    stopped = true;
    briefRequest?.abort();
    conversation?.controller.abort();
});
// Fragments describe a view, never a draft, a topic, or a Telegram credential.
let followingLink = false, tasksLoaded = false, pendingLink, addressQueued = false;
let lastAddress = "";
function workspaceAddress() {
    if (channelsOpen) return channels.address();
    if (briefing) return "#briefing";
    if (selected === DIRECT) return "#supervisor";
    return selected ? "#tasks/" + selected + "/" + activeTab + (section ? "/" + section : "") : "";
}
function writeAddress(hash, replace, inSettings = false) {
    if (!hash) return;
    lastAddress = hash;
    if (hash === location.hash) return;
    const state = inSettings && (!replace || window.history.state?.settingsParent) ? {settingsParent:true} : null;
    window.history[replace ? "replaceState" : "pushState"](state, "", hash);
}
// Opening a task can close an inspector and switch tabs. Record just the final view.
function queueAddress() {
    if (followingLink || addressQueued || settingsOpen()) return;
    pendingLink = null;
    addressQueued = true;
    Promise.resolve().then(() => {
        addressQueued = false;
        if (!settingsOpen() && !pendingLink) writeAddress(workspaceAddress(), !location.hash);
    });
}
function isSettingsLink() { return /^#settings(?:\/|$)/.test(location.hash); }
function readLink(hash) {
    if (isSettingsLink()) {
        const page = hash.slice("#settings/".length);
        return {settings:settingPages.includes(page) ? page : ""};
    }
    if (hash === "#supervisor") return {task:DIRECT};
    const task = /^#tasks\/([a-z0-9][a-z0-9-]{0,63})(?:\/(conversation|report)(?:\/(overview|activity))?)?$/.exec(hash);
    if (task) return {task:task[1], tab:task[2], panel:task[3]};
    if (hash === "#projects" || hash === "#channels") return {projects:true};
    const team = /^#projects\/([^/]*)\/([^/]+)$/.exec(hash);
    if (team) {
        try { return {projects:true, project:decodeURIComponent(team[1]), member:team[2]}; }
        catch { /* Invalid links must not open a different inbox. */ }
    }
    return {};
}
function followLink(link) {
    pendingLink = null;
    if (link.settings !== undefined) return showSettings(link.settings, true);
    if (settingsOpen()) leaveSettings();
    if (taskPicker.open) taskPicker.close();
    if (!tasksLoaded && (link.projects || link.task && link.task !== DIRECT)) {
        pendingLink = link;
        return;
    }
    if (location.hash && location.hash === workspaceAddress() && !link.projects) return;
    followingLink = true;
    try {
        if (link.projects && (!link.member || directory.get(link.project)?.members.has(link.member))) {
            openHome(true, link.member, link.project);
        } else if (link.task === DIRECT || tasks.some(task => task.id === link.task)) {
            displayBriefing(false);
            activateTab(link.tab || "conversation", link.task);
            select(link.task, false, link.panel ? "link" : "read");
            if (link.panel) showPanel(link.panel);
            else closePanel();
        } else openHome(false);
    } finally {
        followingLink = false;
    }
    writeAddress(workspaceAddress(), true);
    // Resolve the tab and inspector before deciding if the inbox should be read.
    if (!briefing) refreshMessages();
}
function followAddress() {
    if (location.hash === lastAddress) return;
    lastAddress = location.hash;
    followLink(readLink(location.hash));
}
displayBriefing(Boolean(location.hash) || briefing, !location.hash && initial.channels === true);
layout();
window.addEventListener("popstate", followAddress);
window.addEventListener("hashchange", followAddress);
followAddress();
window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
poll();
