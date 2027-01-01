"use strict";

function agentCount(value) {
    return value + (value === 1 ? " agent message" : " agent messages");
}

// A worker belongs to one task. The channel never calls the private conversation
// or inbox endpoints. Pagination follows immutable message IDs, not receipts.
function projectTeams() {
    const map = el("channel-map"), view = el("channel-view"), log = el("channel-log");
    const draft = el("channel-draft"), send = el("channel-send"), join = el("channel-join");
    const latest = latestMessages(view, el("channel-new"));
    const posting = new Set(), failures = new Map();
    const saved = readTab("channel");
    const members = new Map(), positions = new Map();
    const graph = el("channel-graph");
    let graphTop = 0;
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

    // Remember only the reading position, never a transcript. A worker can
    // receive more messages while the reader is looking at another member.
    function rememberPosition() {
        if (!channel?.loaded) return;
        if (!channel.slot && nearBottom(view)) {
            positions.delete(channel.key);
            return;
        }
        const top = view.getBoundingClientRect().top;
        const row = [...log.children].find(item => !item.hidden && item.getBoundingClientRect().bottom > top);
        positions.set(channel.key, {version:channel.version, offset:view.scrollTop,
            id:Number(row?.dataset.message), y:row?.getBoundingClientRect().top - top, last:channel.last});
    }
    function close() {
        rememberPosition();
        latest.hidden = true;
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
    join.onclick = () => {
        if (!channel || channel.slot) return;
        const follow = nearBottom(view);
        compose(true);
        if (follow) view.scrollTop = view.scrollHeight;
        draft.focus();
    };
    el("channel-cancel").onclick = () => { compose(false); join.focus(); };
    bindSendKeys(draft, send);
    draft.oninput = () => writeTab("shared." + channel.id, {text:draft.value});

    function insert(thread, messages, older = false) {
        const height = view.scrollHeight, offset = view.scrollTop;
        const follow = nearBottom(view), count = thread.rows.size;
        for (const note of messages) {
            if (thread.rows.has(note.id)) continue;
            const row = node("article", "", "message");
            row.dataset.sender = note.sender;
            row.dataset.message = note.id;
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
        else if (follow || !thread.loaded) {
            latest.hidden = true;
            view.scrollTop = view.scrollHeight;
        } else if (thread.rows.size > count) latest.hidden = false;
    }
    async function refresh(older = false) {
        const current = channel;
        if (!current || current.slot || current.loading || document.hidden) return;
        const after = current.last;
        const live = !older && current.loaded;
        const query = older ? "?before=" + current.first : live ? "?after=" + after : "";
        const previousFirst = current.first;
        let more = false, earlier = false;
        current.loading = true;
        try {
            const result = await readOverview(current, "channel/" + encodeURIComponent(current.id) + query);
            if (channel !== current) return;
            if (!Array.isArray(result.messages) || !result.messages.every(validNote)) throw Error();
            if (!live) el("channel-older").hidden = !result.more;
            for (const message of result.messages) {
                current.first = Math.min(current.first, message.id);
                current.last = Math.max(current.last, message.id);
            }
            insert(current,result.messages,older);
            const position = current.restore;
            if (position) {
                // Fetch earlier pages only until the visible message is back.
                earlier = result.more && current.first < previousFirst && current.first > position.id;
                if (!earlier) {
                    const row = current.rows.get(position.id);
                    if (row && !row.hidden) view.scrollTop += row.getBoundingClientRect().top -
                        view.getBoundingClientRect().top - position.y;
                    else view.scrollTop = position.offset;
                    latest.hidden = current.last <= position.last || nearBottom(view);
                    current.restore = null;
                }
            }
            more = live && result.more && current.last > after;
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
        if (earlier) return refresh(true);
        if (more) return refresh();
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
                latest.hidden = true;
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
            view.scrollTop = current.restore?.offset || 0;
            current.loaded = true;
        } catch {
            if (channel === current) {
                el("channel-empty").textContent = "";
                el("channel-error").textContent = "Assignment unavailable. Retrying…";
            }
        } finally { current.loading = false; }
    }

    function show(key, focus = false) {
        const member = members.get(key);
        if (!member) return;
        const {task, slot, button} = member;
        const id = task.id;
        const version = slot && JSON.stringify([slot.agent, slot.turn, slot.updated, slot.state, slot.turn_state]);
        const changed = key !== channel?.key || version !== channel.version;
        if (changed) {
            if (!channel || graph.clientWidth) graphTop = graph.scrollTop;
            close();
            preferred = key;
            writeTab("channel", {project, key, id});
            channel = {id, key, slot, version, rows:new Map(), first:Infinity, last:0, controller:new AbortController()};
            const position = positions.get(key);
            if (position?.version === version) channel.restore = position;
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
        el("channel-title").textContent = el("channel-title").title = task.title;
        el("channel-detail").textContent = (slot ?
            [owner(slot) + " → Assistant " + slot.slot, model(slot.agent), assistantState(slot), "Turn " + slot.turn, "Updated " + stamp(slot.updated)] :
            ["Supervisor ↔ Worker", model(task.agent), workerState(task), agentCount(task.worker_messages)]).filter(Boolean).join(" · ");
        if (focus || changed) button.scrollIntoView?.({block:"nearest"});
        if (focus) el("channel-title").focus({preventScroll:true});
        if (slot) return loadAssignment(channel);
        if (changed || focus) return refresh();
    }
    function workerState(task) {
        return task.liveness === "running" ? "Running" : standings[task.liveness] || "Worker exited";
    }
    function back() {
        const button = members.get(channel?.key)?.button;
        close();
        preferred = undefined;
        writeTab("channel", {project});
        graph.scrollTop = graphTop;
        button?.focus({preventScroll:true});
        button?.scrollIntoView?.({block:"nearest"});
    }
    el("channel-back").onclick = back;
    el("channel-title").onkeydown = event => {
        // The previous tab stop in a split view is otherwise the last team member.
        if (event.key !== "Tab" || !event.shiftKey || !graph.clientWidth || !channel) return;
        event.preventDefault();
        members.get(channel.key)?.button.focus();
    };

    // Assignment ownership scopes access and stale responses. It does not
    // define a reporting hierarchy or prove that the worker received a result.
    function memberButton(task, slot) {
        const key = slot ? [task.id,slot.owner,slot.slot].join(":") : task.id;
        const button = node("button", "", "channel-node");
        button.dataset.task = task.id;
        button.dataset.slot = slot ? String(slot.slot) : "";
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
        const latest = task.last_exchange;
        const handoff = slot ? "Assigned by " + owner(slot) :
            latest ? (latest.sender === "inner" ? "To Supervisor" : "From Supervisor") : "Supervisor ↔ Worker";
        const at = slot ? slot.updated : latest?.at;
        const note = node("small", handoff, "handoff");
        if (Number.isFinite(at)) {
            const time = node("time", shortStamp(at));
            time.title = stamp(at);
            time.setAttribute("datetime", new Date(at * 1000).toISOString());
            note.append(time);
        }
        if (!slot) {
            const count = node("span", String(task.worker_messages), "channel-edge");
            count.setAttribute("aria-label", agentCount(task.worker_messages));
            count.title = agentCount(task.worker_messages);
            count.prepend(roleIcon("Conversation"));
            line.append(count);
        }
        button.append(line, status, note);
        const exchange = slot ? handoff : latest ?
            (latest.sender === "inner" ? "Worker → Supervisor" : "Supervisor → Worker") : handoff;
        button.title = [task.title, label, agent, state, exchange, Number.isFinite(at) && stamp(at),
            !slot && agentCount(task.worker_messages)].filter(Boolean).join(" · ");
        button.setAttribute("aria-label",button.title);
        button.onclick = () => show(key, true);
        members.set(key, {task, slot, button});
        return button;
    }

    function renderMap() {
        const group = (directory.get(project)?.tasks || []).filter(t => Number.isInteger(t.worker_messages));
        const title = el("workspace-title");
        const name = directory.get(project)?.label || "Projects";
        if (title.textContent !== name) title.textContent = title.title = name;
        document.title = name + " · Autopilot";
        const signature = JSON.stringify([project,group.map(t => [t.id,t.title,t.liveness,t.agent,t.worker_messages,t.last_exchange,t.assistants])]);
        for (const [name, item] of directory) item.button.setAttribute("aria-current", String(name === project));
        if (map.signature === signature) return;
        map.signature = signature;
        const focus = Array.from(members).find(([,m]) => m.button === document.activeElement)?.[0];
        members.clear();
        const teams = [];
        let total = 0;
        const titles = new Set(), duplicates = new Set();
        for (const task of group) {
            if (titles.has(task.title)) duplicates.add(task.title);
            titles.add(task.title);
        }
        for (const source of group) {
            const task = duplicates.has(source.title) ? {...source, title:source.title + " · " + source.id} : source;
            const team = node("section", "", "project-team");
            const heading = node("h3", task.title);
            heading.id = "team-task-" + teams.length;
            team.setAttribute("aria-labelledby", heading.id);
            const peers = node("div", "", "team-members");
            peers.append(memberButton(task));
            for (const slot of task.assistants || []) {
                total++;
                peers.append(memberButton(task, slot));
            }
            team.append(heading, peers);
            teams.push(team);
        }
        const active = group.filter(t => t.liveness === "running").length;
        el("worker-count").textContent = (active === group.length ? "" : active + " active of ") +
            plural(group.length,"worker") + (total ? " · " + plural(total,"assistant") : "");
        map.replaceChildren(...teams);
        el("channel-none").hidden = Boolean(group.length);
        if (focus) (members.get(focus)?.button || directory.get(project)?.button)?.focus({preventScroll:true});
    }
    function update(requested, chosen) {
        if (chosen !== undefined) {
            close();
            preferred = undefined;
            if (chosen !== project) graph.scrollTop = 0;
            project = chosen;
            writeTab("channel", {project});
        }
        const target = requested || channel?.key || preferred;
        const taskId = typeof target === "string" && target.split(":")[0];
        const containsTask = item => item?.tasks.some(task => task.id === taskId);
        if (taskId && !containsTask(directory.get(project))) {
            const match = [...directory].find(([, item]) => containsTask(item));
            if (match) project = match[0];
        }
        if (!directory.has(project)) project = directory.keys().next().value;
        renderMap();
        // A lone worker has no peer to switch to. With a team, keep a stable
        // split view on desktop and drill into a member on smaller screens.
        const single = members.size === 1;
        graph.hidden = el("channel-back").hidden = single;
        if (members.has(target)) return show(target, Boolean(requested));
        if (single || (chosen !== undefined && members.size && el("channels").clientWidth > 800))
            return show(members.keys().next().value, chosen !== undefined);
        if (channel) back();
        else el("channel-thread").hidden = true;
        if (chosen !== undefined) members.values().next().value?.button.focus();
    }
    function offline() {
        if (channel?.slot) {
            channel.loaded = false;
            log.replaceChildren();
        }
        el("channel-error").textContent = "Connection lost. Project information may be out of date.";
    }
    return {update, close, offline, refresh};
}
