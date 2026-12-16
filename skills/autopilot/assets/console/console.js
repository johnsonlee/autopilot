"use strict";
const el = id => document.getElementById(id);
let tasks = [], selected = "", conversation = null, stopped = false;
const rows = new Map();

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
const settings = el("settings");
const taskPicker = el("task-picker");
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
    const anchor = readingAnchor();
    const leftMax = clamp(width - (side ? 880 : 480), 210, 400);
    const left = clamp(preferred("width", Math.min(304,Math.round(width * .18))), 210, leftMax);
    const leftTrack = collapsed ? 52 : left;
    // Only the initial size has a cap. Reserve the visible separators and a
    // readable conversation when clamping a saved choice on smaller displays.
    const dividerWidth = 6, conversationMin = 500;
    const rightMax = width - leftTrack - (collapsed ? 1 : 2) * dividerWidth - conversationMin;
    const defaultRight = Math.min(620, Math.round(width * .24));
    const right = clamp(preferred("detailsWidth", defaultRight), 328, rightMax);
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
    el("task-picker-toggle").hidden = !phone;
    el("inspector-divider").hidden = !side;
    details.setAttribute("aria-expanded", String(Boolean(section)));
    sidebarToggleState("toggle", "conversation", collapsed);
    el("show-sidebar").checked = !collapsed;
    const showSystem = prefs.systemCollapsed !== true;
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
    if (tracing) el("topic").focus();
    else el("show-overview").focus();
    return refreshActivity();
}
function closePanel() {
    if (!section) return;
    section = "";
    for (const row of conversation.rows.values()) row.dataset.related = "false";
    layout();
    const target = opener?.isConnected && !opener.hidden ? opener : details;
    target.focus({preventScroll:true});
    opener = null;
}
details.onclick = () => section ? closePanel() : showPanel("overview");
el("close-details").onclick = closePanel;
el("show-overview").onclick = () => showPanel("overview");
el("show-activity").onclick = el("trace").onclick = () => showPanel("activity");
inspector.oncancel = event => { event.preventDefault(); closePanel(); };
window.addEventListener("keydown", event => {
    if (event.key === "Escape" && section && docked && !settings.open && !event.defaultPrevented) closePanel();
});
window.addEventListener("resize", layout);
function preference(key, value) {
    prefs[key] = value;
    layout();
    save();
}
el("toggle").onclick = () => preference("collapsed", !prefs.collapsed);
el("system-toggle").onclick = () => preference("systemCollapsed", !prefs.systemCollapsed);
el("show-sidebar").onchange = () => preference("collapsed", !el("show-sidebar").checked);
el("show-system").onchange = () => preference("systemCollapsed", !el("show-system").checked);
el("settings-toggle").onclick = () => settings.showModal();
el("settings-close").onclick = el("done").onclick = () => settings.close();
el("task-picker-toggle").onclick = () => taskPicker.showModal();
el("task-picker-close").onclick = () => taskPicker.close();
function filterList() {
    const query = el("search").value.trim().toLowerCase();
    for (const [id, button] of rows)
        button.hidden = !button.title.toLowerCase().includes(query) && !id.toLowerCase().includes(query);
}
el("search").oninput = filterList;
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
function activateTab(name) {
    if (activeTab === name) return;
    if (conversation && activeTab === "conversation") {
        conversation.scrollOffset = viewport.scrollTop;
        conversation.followLatest = nearBottom();
    }
    closePanel();
    activeTab = name;
    for (const tab of workspaceTabs) {
        const current = tab === name;
        const button = el(tab + "-tab");
        button.setAttribute("aria-selected", String(current));
        button.tabIndex = current ? 0 : -1;
        el(tab + "-panel").hidden = !current;
    }
    if (name === "report") syncReport(tasks.find(t => t.id === selected));
    else if (conversation) {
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
    el("empty").textContent = message;
    el("empty").hidden = !message;
    el("connection-notice").hidden = state !== "lost" || !selected;
}

const headers = {"X-Autopilot-Console": "1"};
const viewport = el("viewport");
const messages = el("messages");
const drafts = new Map();
function endpoint(task) {
    return "/api/messages/" + encodeURIComponent(task);
}

const svgNamespace = "http://www.w3.org/2000/svg";
function updateReceipt(receipt, item) {
    const state = item.status === "read" ? "read" : item.sender === "user" ? "sent" : "unread";
    if (receipt.dataset.state === state) return;
    const label = state === "read" ? (item.sender === "user" ? "Read by supervisor" : "Read")
        : state === "sent" ? "Sent" : "Unread";
    receipt.dataset.state = state;
    receipt.title = label;
    receipt.setAttribute("aria-label", label);
    receipt.firstElementChild.firstElementChild.setAttribute("href", "#i-" + state);
}

function roleIcon(role) {
    const icon = document.createElementNS(svgNamespace, "svg");
    icon.setAttribute("aria-hidden", "true");
    const use = document.createElementNS(svgNamespace, "use");
    const names = {inner:"code", user:"user", supervisor:"agents", Todo:"report", Obstacle:"alert"};
    use.setAttribute("href", "#i-" + names[role]);
    icon.append(use);
    return icon;
}
function renderMessage(item, thread) {
    const existing = thread.rows.get(item.id);
    if (existing) {
        updateReceipt(existing.querySelector(".receipt"), item);
        return;
    }
    const article = document.createElement("article");
    article.className = "message";
    article.dataset.sender = item.sender;
    const meta = document.createElement("header");
    const author = document.createElement("strong");
    author.textContent = item.sender === "user" ? "You" : "Supervisor";
    const time = document.createElement("time");
    const date = new Date(item.created_at * 1000);
    time.textContent = date.toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"});
    const receipt = document.createElement("span");
    receipt.className = "receipt";
    receipt.setAttribute("role", "img");
    const icon = document.createElementNS(svgNamespace, "svg");
    icon.setAttribute("aria-hidden", "true");
    icon.append(document.createElementNS(svgNamespace, "use"));
    receipt.append(icon);
    updateReceipt(receipt, item);
    if (item.priority >= 2) {
        const urgency = document.createElement("span");
        urgency.className = "urgency";
        urgency.textContent = item.priority === 3 ? "Urgent" : "High";
        meta.append(urgency);
    }
    meta.prepend(author, time);
    meta.append(receipt);
    const content = document.createElement("p");
    content.textContent = item.content;
    article.tags = topicNames(item);
    article.dataset.related = String(section === "activity" && article.tags.includes(thread.filter));
    const avatar = roleIcon(item.sender);
    article.append(avatar, meta, content);
    topicButtons(article, item, thread);
    const index = [...thread.rows.keys()].filter(id => id > item.id).sort((a,b) => a-b)[0];
    messages.insertBefore(article, thread.rows.get(index) || null);
    thread.rows.set(item.id, article);
}

const activity = el("activity");
const timeline = el("activity-list");
const unassigned = "Unassigned";
function topicNames(item) {
    return item.topics?.length ? item.topics : [unassigned];
}
function topicButtons(container, item, thread) {
    for (const topic of topicNames(item)) {
        if (!thread.known.has(topic)) {
            thread.known.add(topic);
            const option = document.createElement("option");
            option.value = option.textContent = topic;
            el("topic").append(option);
        }
        const button = document.createElement("button");
        button.className = "topic-tag";
        button.type = "button";
        button.textContent = topic;
        button.setAttribute("aria-label", "Filter by topic " + topic);
        button.onclick = () => chooseTopic(topic, button);
        container.append(button);
    }
}

function newFeed() {
    return {notes:new Map(), first:Infinity, last:0};
}

function chooseTopic(topic, source) {
    const thread = conversation;
    thread.filter = topic;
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

function drawSummary(task, facts) {
    const {counts, time, last} = facts;
    const total = Object.values(counts).reduce((a,b) => a+b, 0);
    const stats = (id, values) => {
        el(id).replaceChildren(...Object.entries(values).map(([label, value]) => {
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
        task.status !== "closed" && sessions ? sessions + (sessions === 1 ? " agent" : " agents") : "",
        age(time.elapsed)].filter(Boolean).join(" · ");
    el("elapsed").textContent = age(time.elapsed) + " elapsed";
    el("todo-total").textContent = total ? "" : "None recorded";
    const follow = el("progress").hidden === Boolean(total) && nearBottom();
    el("todo-counts").hidden = el("progress").hidden = !total;
    if (follow) viewport.scrollTop = viewport.scrollHeight;
    el("done-count").textContent = el("todo-ratio").textContent = counts.done + "/" + total;
    el("blocked-count").textContent = counts.blocked ? counts.blocked + " blocked" : "";
    for (const id of ["task-meter", "todo-progress"]) {
        utilization(el(id), total ? counts.done * 100 / total : null, false);
        el(id).setAttribute("aria-valuetext", counts.done + " of " + total + " done");
    }
    stats("todo-counts", {"Done":counts.done, "In progress":counts.in_progress, "Blocked":counts.blocked,
        "Pending":counts.pending, "Cancelled":counts.cancelled});
    const role = (name, state, sent) => {
        const count = state === "running" ? "1" : state === "unknown" ? "?" : "0";
        const when = Number.isFinite(sent) ? age(Date.now()/1000 - sent) + " ago" : "unknown";
        const node = el(name);
        node.dataset.state = state;
        const title = document.createElement("strong");
        const latest = document.createElement("span");
        title.textContent = name + " " + count + " · " + state;
        latest.textContent = "Last sent " + when;
        node.replaceChildren(title, latest);
        node.title = Number.isFinite(sent) ? new Date(sent * 1000).toLocaleString() : "No recorded message";
    };
    role("Supervisor", task.status === "closed" ? "closed" : task.supervisor || "unknown", last.supervisor);
    role("Worker", task.liveness, last.inner);
    const duration = value => Number.isFinite(value) ? age(value) : "Unknown";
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
        const response = await fetch("/api/summary/" + encodeURIComponent(thread.id),
            {headers, cache:"no-store", signal:thread.controller.signal});
        if (!response.ok) throw Error();
        const facts = await response.json();
        if (conversation === thread && facts.task === thread.id) drawSummary(tasks.find(t => t.id === thread.id), facts);
    } catch {
        if (conversation === thread) {
            el("progress").hidden = el("summary-data").hidden = true;
            el("quick-status").textContent = "";
            el("summary-error").hidden = false;
            el("summary-error").textContent = "Task overview unavailable. Retrying…";
        }
    } finally {
        thread.fetchingSummary = false;
    }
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
        el("activity-task").textContent = [task.title, task.id, task.liveness, task.outcome].filter(Boolean).join(" · ");
        el("activity-status").textContent = feed.notes.size ? "" : "No supervisor–worker messages recorded.";
        el("activity-older").hidden = !feed.more;
    }
    const key = JSON.stringify(events);
    if (feed.key === key) return;
    feed.key = key;
    const panel = el(combined ? "topic-view" : "activity");
    const offset = panel.scrollTop, height = panel.scrollHeight;
    const list = combined ? el("topic-list") : timeline;
    list.replaceChildren(...events.map(event => {
        const row = document.createElement("li");
        const label = document.createElement("strong");
        const time = document.createElement("time");
        const body = document.createElement("p");
        row.dataset.kind = event.kind || event.sender;
        if (event.kind) {
            label.textContent = (event.kind === "Todo" ? "Todo #" + event.id + " · current" : "Obstacle")
                + " · " + event.status.replaceAll("_", " ");
        } else {
            const roles = {inner:"Worker", supervisor:"Supervisor", user:"You"};
            label.textContent = roles[event.sender] + " → " + roles[event.receiver];
        }
        const date = new Date(event.at * 1000);
        time.dateTime = date.toISOString();
        time.textContent = date.toLocaleString();
        body.textContent = event.text;
        row.append(roleIcon(row.dataset.kind), label, time, body);
        topicButtons(row, event, conversation);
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
        for (const note of frame.messages) {
            feed.notes.set(note.id, note);
            feed.first = Math.min(feed.first, note.id);
            feed.last = Math.max(feed.last, note.id);
        }
        feed.frame = frame;
        renderActivity(feed, frame, older);
    } catch {
        if (thread === conversation) el(combined ? "topic-status" : "activity-status").textContent = "Activity unavailable. Retrying…";
        return;
    } finally {
        feed.pending = false;
    }
    if (combined && feed.noMatches && feed.more && thread === conversation && thread.filter) {
        return refreshActivity(true);
    }
}
el("topic-older").onclick = () => refreshActivity(true);
el("activity-older").onclick = () => refreshActivity(true);

function nearBottom() {
    return viewport.scrollHeight - viewport.clientHeight - viewport.scrollTop < 70;
}

async function refreshMessages(older = false) {
    const thread = conversation;
    // Reading the conversation endpoint acknowledges replies. Keep automatic
    // receipts paused while inspecting a topic or working in another surface.
    if (!thread || thread.pending || activeTab !== "conversation" || settings.open || taskPicker.open) return;
    if (section && (!docked || !older)) return;
    const first = thread.rows.size ? Math.min(...thread.rows.keys()) : 0;
    const query = older ? "?before=" + first : thread.cursor === null ? "" : "?after=" + thread.cursor;
    const wasNearBottom = nearBottom();
    const oldHeight = viewport.scrollHeight, oldOffset = viewport.scrollTop;
    thread.pending = true;
    try {
        const response = await fetch(endpoint(thread.id) + query, {headers, cache:"no-store",
                                                                 signal:thread.controller.signal});
        if (!response.ok) throw Error();
        const frame = await response.json();
        if (conversation !== thread) return;
        for (const item of frame.messages) {
            if (older || item.id >= first || thread.rows.has(item.id)) renderMessage(item, thread);
        }
        if (older || thread.cursor === null) el("older").hidden = frame.messages.length < 50;
        if (!older) thread.cursor = frame.cursor;
        status("Conversation connected", "attached", thread.rows.size ? "" : "Start a conversation with your supervisor.");
        if (activeTab === "conversation") {
            if (older) viewport.scrollTop = oldOffset + viewport.scrollHeight - oldHeight;
            else if (wasNearBottom) viewport.scrollTop = viewport.scrollHeight;
        }
    } catch {
        if (conversation === thread) status("Conversation unavailable", "lost",
            thread.rows.size ? "" : "Could not load messages. Retrying…");
    } finally {
        thread.pending = false;
    }
}

el("older").onclick = () => refreshMessages(true);
el("compose").onsubmit = async event => {
    event.preventDefault();
    const thread = conversation;
    const draft = el("draft");
    const content = draft.value;
    if (!thread || el("compose-fields").hidden || thread.sending || !content.trim()) return;
    thread.sending = true;
    el("send").disabled = true;
    el("send-error").textContent = "";
    try {
        const response = await fetch(endpoint(thread.id), {method:"POST",
            headers:{...headers, "Content-Type":"application/json"},
            body:JSON.stringify({content, priority:el("priority").value})});
        if (!response.ok) throw Error();
        const message = await response.json();
        if (drafts.get(thread.id) === content) drafts.delete(thread.id);
        if (conversation === thread) {
            if (draft.value === content) draft.value = "";
            renderMessage(message, thread);
            status("Conversation connected", "attached");
            if (activeTab === "conversation") viewport.scrollTop = viewport.scrollHeight;
            else thread.followLatest = true;
        }
    } catch {
        if (conversation === thread) el("send-error").textContent = "Message could not be sent. Try again.";
    } finally {
        thread.sending = false;
        if (conversation === thread) el("send").disabled = false;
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
function select(id, force = false) {
    const task = tasks.find(t => t.id === id);
    const changed = selected !== id;
    selected = id;
    for (const [key, button] of rows) button.setAttribute("aria-current", String(key === id));
    document.title = (task?.title || "Conversations") + " · Autopilot";
    syncReport(task);
    const canSend = Boolean(task && task.status !== "closed");
    el("compose").hidden = !task;
    el("compose-fields").hidden = !canSend;
    el("compose").dataset.readOnly = String(!canSend);
    if (changed) closePanel();
    details.disabled = !task;
    el("state-dot").dataset.state = task?.liveness || "unknown";
    el("state-dot").textContent = task?.status === "closed" ? "Closed" : task?.liveness || "";
    el("state-dot").hidden = !task;
    el("detail-name").textContent = task?.title || "";
    el("task-reference").textContent = task ? [task.id,task.liveness,task.outcome].filter(Boolean).join(" · ") : "";
    el("task-name").textContent = task?.title || "Conversations";
    el("task-name").title = task ? task.title + " · " + task.id : "";
    el("tag-draft").hidden = !canSend || changed || !conversation?.filter || conversation.filter === unassigned;
    if (changed) {
        el("progress").hidden = el("summary-data").hidden = true;
        el("summary-error").hidden = false;
        el("summary-error").textContent = "Loading overview…";
        el("elapsed").textContent = "";
        el("quick-status").textContent = "";
        const option = document.createElement("option");
        option.value = "";
        option.textContent = "All topics";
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
        conversation = task ? {id, activity:newFeed(), combined:newFeed(), known:new Set(), filter:"", cursor:null,
            rows:new Map(), controller:new AbortController(), scrollOffset:0, followLatest:true} : null;
        messages.replaceChildren();
        el("older").hidden = true;
        el("draft").value = drafts.get(id) || "";
        el("send-error").textContent = "";
        el("send").disabled = false;
    }
    refreshSummary();
    if (!task) status("Idle", "idle", "No open conversations");
    else if (changed || force) refreshMessages();
}

function reconcile(list) {
    tasks = list;
    // Keep unlaunched tasks and uncertain sessions accessible while tmux state is unresolved.
    const navs = [el("sessions"), el("other")];
    const groups = [tasks.filter(t => t.liveness === "running"), tasks.filter(t => t.liveness !== "running")];
    const focused = document.activeElement;
    const hadNavFocus = navs.some(nav => nav.contains(focused));
    for (const [id, button] of rows) if (!tasks.some(t => t.id === id)) {
        button.remove();
        rows.delete(id);
    }
    groups.forEach((group, which) => {
        const name = which ? "other" : "active";
        const unread = group.reduce((sum, task) => sum + (task.unread || 0), 0);
        el(name + "-group").hidden = !group.length;
        el(which ? "other-count" : "count").textContent = String(group.length);
        el(name + "-unread").textContent = unread ? unread + " unread" : "";
    });
    groups.forEach((group, which) => group.forEach((task, index) => {
        const nav = navs[which];
        let button = rows.get(task.id);
        if (!button) {
            button = document.createElement("button");
            button.append(document.createElement("strong"), document.createElement("small"));
            const icon = document.createElementNS(svgNamespace,"svg");
            const use = document.createElementNS(icon.namespaceURI,"use");
            use.setAttribute("href","#i-terminal");
            icon.setAttribute("aria-hidden","true");
            icon.append(use);
            button.append(icon);
            button.onclick = () => {
                if (taskPicker.open) taskPicker.close();
                select(task.id);
            };
            rows.set(task.id, button);
        }
        button.children[0].textContent = task.title;
        button.dataset.state = task.liveness;
        const opened = Number.isFinite(task.created) ? "Opened " +
            new Date(task.created * 1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"}) : "";
        const live = task.status === "closed" ? "Closed" : which ? standings[task.liveness] || "Worker exited"
            : task.attention ? "Needs attention" : "Active";
        const unread = task.unread ? task.unread + " unread" : "";
        // An open time says nothing about a session that is gone: its last sighting does.
        const detail = which && task.liveness !== "not launched" ? lastSeen(task) : opened;
        button.children[1].textContent = [unread, live, detail].filter(Boolean).join(" · ");
        button.title = [task.title, unread].filter(Boolean).join(" · ");
        button.setAttribute("aria-label",button.title);
        if (nav.children[index] !== button) nav.insertBefore(button, nav.children[index] || null);
    }));
    filterList();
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
    const response = await fetch("/api/tasks" + (closedShown > closedPage ? "?closed=" + closedShown : ""), {cache:"no-store"});
    if (!response.ok) throw Error();
    const frame = await response.json();
    if (stopped) return null;
    reconcile(frame.tasks);
    el("older-conversations").hidden = !frame.older;
    return frame;
}

async function poll() {
    try {
        const frame = await refreshTasks();
        if (!frame) return;
        meters(frame.system);
        refreshActivity();
        await refreshMessages();
        el("warning").textContent = [frame.warning, frame.skipped ? "Some task records are unavailable." : ""].filter(Boolean).join(" ");
    } catch {
        meters();
        if (!stopped) {
            el("warning").textContent = "Conversation list unavailable. Retrying…";
            await refreshMessages();
        }
    } finally {
        if (!stopped) setTimeout(poll, 1500);
    }
}
el("retry").onclick = () => select(selected, true);
window.addEventListener("pagehide", () => { stopped = true; conversation?.controller.abort(); });
layout();
window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
poll();
