"use strict";

function agentCount(value) {
    return value + (value === 1 ? " agent message" : " agent messages");
}

// A worker belongs to one task. The channel never calls the private conversation
// or inbox endpoints. Pagination follows immutable message IDs, not receipts.
function projectTeams() {
    const map = el("channel-map"), view = el("channel-view"), log = el("channel-log");
    const draft = el("channel-draft"), send = el("channel-send"), join = el("channel-join");
    const posting = new Set(), failures = new Map();
    const switcher = el("project-switcher");
    const saved = readTab("channel");
    const members = new Map(), projects = new Map();
    let channel, project = saved.project, preferred = saved.key || saved.id;
    const model = id => ({codex:"Codex",claude:"Claude Code",devin:"Devin"})[id] || id || "";
    const plural = (n, word) => n + " " + word + (n === 1 ? "" : "s");
    const owner = slot => slot.owner === "worker" ? "Worker" : "Supervisor";
    const assistantState = slot => ({
        busy:"Working", ready:slot.pending_ack ? "Result ready" : "Acknowledged",
        failed:"Failed", exited:"Exited", unknown:"Status unknown"
    })[slot.state];
    const validNote = note => Number.isSafeInteger(note?.id) && note.id > 0 && Number.isFinite(note.at) &&
        typeof note.text === "string" && ["user","inner","supervisor"].includes(note.sender);
    const endpoint = id => "/api/channel/" + encodeURIComponent(id);

    function close() {
        el("channel-thread").hidden = true;
        if (!channel) return;
        members.get(channel.key)?.button.setAttribute("aria-pressed", "false");
        channel.controller.abort();
        channel = null;
        log.replaceChildren();
        draft.value = "";
        el("channel-compose").hidden = true;
    }
    function compose(open) {
        el("channel-compose").hidden = !open;
        el("channel-passive").hidden = open;
        send.disabled = posting.has(channel.id);
        el("channel-send-error").textContent = failures.get(channel.id) || "";
    }
    join.onclick = () => { if (channel && !channel.slot) { compose(true); draft.focus(); } };
    el("channel-cancel").onclick = () => { compose(false); join.focus(); };
    draft.oninput = () => writeTab("shared." + channel.id, {text:draft.value});

    function insert(thread, messages, older = false) {
        const height = view.scrollHeight, offset = view.scrollTop;
        const follow = height - offset - view.clientHeight < 64;
        for (const note of messages) {
            if (thread.rows.has(note.id)) continue;
            const row = node("article", "", "message");
            row.dataset.sender = note.sender;
            const head = node("header");
            const time = node("time");
            head.append(node("strong", roles[note.sender]), time);
            if (note.priority >= 2) head.append(node("span", note.priority === 3 ? "Urgent" : "High", "urgency"));
            repeatSource(row, note.text, note.priority, note.at, head, time);
            const text = note.sender === "user" ? note.text.replace(/^\[shared with worker\] /, "") : note.text;
            const parts = topicPrefix(text);
            row.append(roleIcon(note.sender), head, messageBody(row, parts.text, parts.topics), copyAction(text));
            // Channels have no topic filter, so leave the labels non-interactive.
            for (const topic of parts.topics) head.append(node("span", topicLabel(topic), "topic-tag"));
            // A successful post can precede an in-flight poll for earlier replies.
            const next = Array.from(thread.rows.keys()).filter(id => id > note.id).sort((a,b) => a-b)[0];
            log.insertBefore(row, thread.rows.get(next) || null);
            thread.rows.set(note.id, row);
        }
        if (messages.length) foldMessages(log);
        el("channel-empty").textContent = thread.rows.size ? "" : "No messages in this channel yet.";
        if (older) view.scrollTop = offset + view.scrollHeight - height;
        else if (follow || !thread.loaded) view.scrollTop = view.scrollHeight;
    }
    async function refresh(older = false) {
        const current = channel;
        if (!current || current.slot || current.loading) return;
        const query = older ? "?before=" + current.first : current.last ? "?after=" + current.last : "";
        current.loading = true;
        try {
            const result = await readOverview(current, "channel/" + encodeURIComponent(current.id) + query);
            if (channel !== current) return;
            if (!Array.isArray(result.messages) || !result.messages.every(validNote)) throw Error();
            if (older || !current.last) el("channel-older").hidden = !result.more;
            for (const message of result.messages) {
                current.first = Math.min(current.first, message.id);
                current.last = Math.max(current.last, message.id);
            }
            insert(current,result.messages,older);
            current.loaded = true;
            if (older) current.olderFailed = false;
            el("channel-error").textContent = current.olderFailed ? "Earlier messages unavailable. Try loading them again." : "";
        } catch {
            if (channel !== current) return;
            if (older) current.olderFailed = true;
            el("channel-empty").textContent = "";
            el("channel-error").textContent = older ? "Earlier messages unavailable. Try loading them again." :
                "Channel unavailable. Retrying…";
        } finally { current.loading = false; }
    }
    el("channel-older").onclick = () => refresh(true);

    el("channel-compose").onsubmit = async event => {
        event.preventDefault();
        const current = channel, content = draft.value;
        if (!current || current.slot || el("channel-compose").hidden || posting.has(current.id) || !content.trim()) return;
        const id = current.id;
        posting.add(id);
        compose(true);
        // A channel switch only aborts reads. Never retry a write automatically.
        try {
            const response = await fetch(endpoint(id), {method:"POST", headers:{...headers,"Content-Type":"application/json"},
                body:JSON.stringify({content})});
            if (!response.ok) throw Error();
            const message = await response.json();
            if (!validNote(message) || message.task !== id || message.sender !== "user") throw Error();
            failures.delete(id);
            if (readTab("shared." + id).text === content) writeTab("shared." + id, {});
            if (channel?.key === id) {
                if (draft.value === content) draft.value = "";
                insert(channel,[message]);
                view.scrollTop = view.scrollHeight;
            }
        } catch {
            failures.set(id, "Delivery unconfirmed. Check the channel before trying again.");
        } finally {
            posting.delete(id);
            if (channel?.key === id) compose(!el("channel-compose").hidden);
        }
    };

    // An assistant's file is a snapshot of the last turn, not a transcript.
    // Never manufacture message IDs, per-message times or acceptance from an ACK.
    async function loadAssignment(current) {
        if (current.loading || current.loaded) return;
        current.loading = true;
        const slot = current.slot;
        try {
            const result = await readOverview(current, "assistant/" + encodeURIComponent(current.id) + "?slot=" + slot.slot);
            if (channel !== current) return;
            if (result.slot !== slot.slot || result.owner !== slot.owner || result.turn !== slot.turn ||
                result.updated !== slot.updated || result.agent !== slot.agent) throw Error();
            const cards = [];
            function add(role, title, kind, text) {
                const row = node("article", "", "message");
                const head = node("header");
                head.append(node("strong", title), node("span", kind));
                const parts = topicPrefix(text);
                for (const topic of parts.topics) head.append(node("span", topicLabel(topic), "topic-tag"));
                const body = text === "Content withheld" ?
                    node("p", "Long or sensitive content withheld.", "withheld") : messageBody(row, parts.text, parts.topics);
                row.append(roleIcon(role), head, body);
                if (text !== "Content withheld") row.append(copyAction(text));
                cards.push(row);
            }
            if (result.brief) add(slot.owner === "worker" ? "inner" : "supervisor", owner(slot), "Assignment", result.brief);
            const outcome = slot.turn_state || slot.state;
            if (result.answer) add("assistant", "Assistant " + slot.slot,
                outcome === "failed" ? "Failure" : outcome === "ready" ? "Result" : "Last reply", result.answer);
            log.replaceChildren(...cards);
            el("channel-empty").textContent = result.answer ? "" : slot.state === "busy" ? "Waiting for the result…" : "No result recorded.";
            el("channel-error").textContent = "";
            view.scrollTop = 0;
            current.loaded = true;
        } catch {
            if (channel === current) {
                el("channel-empty").textContent = "";
                el("channel-error").textContent = "Assignment unavailable. Retrying…";
            }
        } finally { current.loading = false; }
    }

    function selectProject(name) {
        close();
        preferred = undefined;
        project = name;
        writeTab("channel", {project});
        renderMap();
    }
    function show(key, focus = false) {
        const member = members.get(key);
        if (!member) return;
        const {task, slot, button} = member;
        const id = task.id;
        const version = slot && JSON.stringify([slot.agent, slot.turn, slot.updated, slot.state, slot.turn_state]);
        if (key !== channel?.key || version !== channel.version) {
            close();
            preferred = key;
            writeTab("channel", {project, key, id});
            channel = {id, key, slot, version, rows:new Map(), first:Infinity, last:0, controller:new AbortController()};
            el("channel-thread").hidden = false;
            el("channel-older").hidden = true;
            el("channel-error").textContent = "";
            el("channel-empty").textContent = slot ? "Loading assignment…" : "Loading messages…";
            el("channel-view").setAttribute("aria-label", slot ? "Assignment and result" : "Shared conversation");
            el("channel-log").setAttribute("aria-label", slot ? "Assignment and result" : "Channel messages");
            el("assistant-note").hidden = !slot;
            join.hidden = Boolean(slot);
            if (slot) {
                el("channel-compose").hidden = el("channel-passive").hidden = true;
            } else {
                const saved = readTab("shared." + id);
                draft.value = typeof saved.text === "string" ? saved.text : "";
                compose(false);
            }
        }
        for (const b of map.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b === button));
        el("channel-title").textContent = task.title;
        el("channel-detail").textContent = (slot ?
            [owner(slot) + " → Assistant " + slot.slot, model(slot.agent), assistantState(slot), "Turn " + slot.turn, "Updated " + stamp(slot.updated)] :
            ["Supervisor ↔ Worker", model(task.agent), workerState(task), agentCount(task.worker_messages)]).filter(Boolean).join(" · ");
        if (focus) el("channel-title").focus({preventScroll:true});
        return slot ? loadAssignment(channel) : refresh();
    }
    function workerState(task) {
        return task.liveness === "running" ? "Running" : standings[task.liveness] || "Worker exited";
    }
    function back() {
        const button = members.get(channel?.key)?.button;
        close();
        preferred = undefined;
        writeTab("channel", {project});
        button?.focus();
    }
    el("channel-back").onclick = back;

    // Each edge belongs to a specific task and owner. Slot numbers are local
    // to their task, and a replacement slot cannot inherit another owner's view.
    function memberButton(task, slot) {
        const key = slot ? [task.id,slot.owner,slot.slot].join(":") : task.id;
        const button = node("button", "", "channel-node");
        button.dataset.task = task.id;
        button.dataset.slot = slot ? String(slot.slot) : "";
        button.dataset.owner = slot?.owner || "supervisor";
        button.dataset.live = String(slot ? ["busy","ready"].includes(slot.state) : task.liveness === "running");
        button.setAttribute("aria-controls", "channel-thread");
        button.setAttribute("aria-pressed", String(channel?.key === key));
        const label = slot ? "Assistant " + slot.slot : "Worker";
        const agent = model(slot?.agent || task.agent);
        const line = node("span", "", "member-name");
        line.append(roleIcon(slot ? "assistant" : "inner"), node("strong", label));
        if (agent) line.append(node("span", agent, "member-agent"));
        const state = slot ? assistantState(slot) : workerState(task);
        const status = node("small", state, "member-state");
        status.dataset.state = slot?.state || task.liveness;
        const work = node("span", "", "member-work");
        if (!slot || slot.owner === "supervisor") work.append(node("span", task.title, "member-task"));
        const latest = task.last_exchange;
        const outcome = slot?.turn_state || slot?.state;
        const handoff = slot ? (outcome === "ready" ? "Result → " + owner(slot) :
            outcome === "failed" ? "Failure → " + owner(slot) : outcome === "busy" ? owner(slot) + " → Assistant" :
            owner(slot) + " ↔ Assistant") + " · Turn " + slot.turn :
            latest ? (latest.sender === "inner" ? "Worker → Supervisor" : "Supervisor → Worker") : "Supervisor ↔ Worker";
        const at = slot ? slot.updated : latest?.at;
        const note = node("small", handoff + (Number.isFinite(at) ? " · " + shortStamp(at) : ""), "handoff");
        if (Number.isFinite(at)) note.title = stamp(at);
        if (!slot) {
            const count = node("span", String(task.worker_messages), "channel-edge");
            count.setAttribute("aria-label", agentCount(task.worker_messages));
            count.title = agentCount(task.worker_messages);
            count.prepend(roleIcon("Conversation"));
            note.append(count);
        }
        work.append(note);
        button.append(line, status, work);
        const assignment = slot ? owner(slot) + " → " + label : label;
        button.title = [task.title, assignment, agent, state, handoff, !slot && agentCount(task.worker_messages)].filter(Boolean).join(" · ");
        button.setAttribute("aria-label",button.title);
        button.onclick = () => show(key, true);
        members.set(key, {task, slot, button});
        return button;
    }

    function renderMap() {
        const group = projects.get(project) || [];
        const signature = JSON.stringify([project,group.map(t => [t.id,t.title,t.liveness,t.agent,t.worker_messages,t.last_exchange,t.assistants])]);
        for (const button of switcher.children) button.setAttribute("aria-pressed", String(button.dataset.project === project));
        if (map.signature === signature) return;
        map.signature = signature;
        const focus = Array.from(members).find(([,m]) => m.button === document.activeElement)?.[0];
        members.clear();
        const columns = [];
        let total = 0;
        const titles = new Set(), duplicates = new Set();
        for (const task of group) {
            if (titles.has(task.title)) duplicates.add(task.title);
            titles.add(task.title);
        }
        for (const source of group) {
            const task = duplicates.has(source.title) ? {...source, title:source.title + " · " + source.id} : source;
            const branch = node("div", "", "team-branch");
            branch.append(memberButton(task));
            columns.push(branch);
            for (const slot of task.assistants || []) {
                total++;
                if (slot.owner === "worker") branch.append(memberButton(task, slot));
                else {
                    const direct = node("div", "", "team-branch");
                    direct.append(memberButton(task, slot));
                    columns.push(direct);
                }
            }
        }
        const active = group.filter(t => t.liveness === "running").length;
        el("worker-count").textContent = (active === group.length ? "" : active + " active of ") +
            plural(group.length,"worker") + " · " + plural(total,"assistant");
        map.replaceChildren(...columns);
        el("channel-none").hidden = Boolean(group.length);
        if (focus) (members.get(focus)?.button || switcher.firstElementChild)?.focus({preventScroll:true});
    }
    function update(tasks, requested) {
        const open = tasks.filter(t => t.status === "open" && Number.isInteger(t.worker_messages));
        projects.clear();
        const labels = new Map();
        for (const task of open) {
            const keys = task.projects?.length ? task.projects : [""];
            for (const label of keys) {
                const name = label.toLowerCase();
                if (!projects.has(name)) {
                    projects.set(name, []);
                    labels.set(name, label);
                }
                projects.get(name).push(task);
            }
        }
        const names = [...projects.keys()].sort((a,b) => Number(!a) - Number(!b) || a.localeCompare(b));
        const existing = new Map(Array.from(switcher.children).map(b => [b.dataset.project,b]));
        names.forEach((name,i) => {
            const button = existing.get(name) || node("button");
            existing.delete(name);
            if (button.dataset.project !== name) {
                button.dataset.project = name;
                button.textContent = labels.get(name) || "Unassigned";
            }
            button.onclick = () => selectProject(name);
            if (button !== switcher.children[i]) switcher.insertBefore(button, switcher.children[i] || null);
        });
        for (const old of existing.values()) old.remove();
        const target = requested || channel?.key || preferred;
        const taskId = typeof target === "string" && target.split(":")[0];
        const task = open.find(t => t.id === taskId);
        if (task && !projects.get(project)?.includes(task)) project = task.projects?.[0]?.toLowerCase() || "";
        if (!projects.has(project)) project = open[0]?.projects?.[0]?.toLowerCase() || names[0] || "";
        renderMap();
        if (members.has(target)) return show(target, Boolean(requested));
        if (channel) back();
        else el("channel-thread").hidden = true;
    }
    function offline() {
        if (channel?.slot) {
            channel.loaded = false;
            log.replaceChildren();
        }
        el("channel-error").textContent = "Connection lost. Project information may be out of date.";
    }
    return {update, close, offline};
}
