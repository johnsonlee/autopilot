"use strict";

function agentCount(value) {
    return value + (value === 1 ? " agent message" : " agent messages");
}

// A worker belongs to one task. The channel never calls the private conversation
// or inbox endpoints. Pagination follows immutable message IDs, not receipts.
function projectTeams() {
    const view = el("channel-view"), log = el("channel-log");
    const draft = el("channel-draft"), send = el("channel-send"), join = el("channel-join");
    const latest = latestMessages(view, el("channel-new"));
    const posting = new Set(), failures = new Map();
    const saved = readTab("channel");
    const positions = new Map();
    let channel, project = saved.project, preferred = saved.key || saved.id;
    const model = id => ({codex:"Codex",claude:"Claude Code",devin:"Devin"})[id] || id || "";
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
        el("channel-heading").hidden = el("channel-thread").hidden = true;
        if (!channel) return;
        channel.button.setAttribute("aria-pressed", "false");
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
    el("channel-prompt").onclick = () => channel && showPrompt(channel.id);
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
        for (const note of messages) renderMessage(note, thread, log);
        if (messages.length) groupMessages(log);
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
                topicTags(head, parts.topics);
                const body = text === "Content withheld" ?
                    node("p", "Sensitive content withheld.", "withheld") : messageBody(row, parts.text, parts.topics);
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

    function show({key, task, slot, button}, focus) {
        const id = task.id;
        const version = slot && JSON.stringify([slot.agent, slot.turn, slot.updated, slot.state, slot.turn_state]);
        const changed = key !== channel?.key || version !== channel.version;
        if (changed) {
            close();
            preferred = key;
            writeTab("channel", {project, key, id});
            const repository = task.projects?.length === 1 ? task.projects[0].toLowerCase() : "";
            channel = {id, key, slot, version, repository, rows:new Map(), first:Infinity, last:0, controller:new AbortController()};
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
        channel.button = button;
        button.setAttribute("aria-pressed", "true");
        el("channel-none").hidden = el("workspace-title").hidden = true;
        el("channel-heading").hidden = false;
        el("channel-title").textContent = el("channel-title").title = task.title;
        const detail = el("channel-detail");
        detail.textContent = (slot ?
            ["Assistant " + slot.slot, assistantState(slot)] :
            ["Worker", model(task.agent), workerState(task)]).filter(Boolean).join(" · ");
        detail.title = (slot ?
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
    el("channel-title").onkeydown = event => {
        if (event.key !== "Tab" || !event.shiftKey || !channel) return;
        const button = channel.button;
        if (button.getClientRects?.().length === 0) return;
        event.preventDefault();
        button.focus();
    };

    function messageCount(total) {
        const count = node("span", String(total), "channel-edge");
        count.setAttribute("aria-label", agentCount(total));
        count.prepend(roleIcon("Conversation"));
        return count;
    }

    // Assignment ownership scopes access and stale responses. It does not
    // define a reporting hierarchy or prove that the worker received a result.
    function memberButton(projectName, task, slot) {
        const key = slot ? [task.id,slot.owner,slot.slot].join(":") : task.id;
        const button = node("button", "", "channel-node");
        button.dataset.task = task.id;
        button.dataset.slot = slot ? String(slot.slot) : "";
        button.setAttribute("aria-controls", "channel-thread");
        button.setAttribute("aria-pressed", "false");
        const label = slot ? "Assistant " + slot.slot : "Worker";
        const agent = model(slot?.agent || task.agent);
        button.append(roleIcon(slot ? "assistant" : "inner"), node("span", label, "member-name"));
        const state = slot ? assistantState(slot) : workerState(task);
        const latest = task.last_exchange;
        const at = slot ? slot.updated : latest?.at;
        const exchange = slot ? "Assigned by " + owner(slot) : latest ?
            (latest.sender === "inner" ? "Worker → Supervisor" : "Supervisor → Worker") : "Supervisor ↔ Worker";
        if (slot) {
            const status = node("small", state, "member-state");
            status.dataset.state = slot.state;
            button.append(status);
        } else button.append(messageCount(task.worker_messages));
        button.title = [task.title, label, agent, state, exchange, Number.isFinite(at) && stamp(at),
            !slot && agentCount(task.worker_messages)].filter(Boolean).join(" · ");
        button.setAttribute("aria-label",button.title);
        button.onclick = () => openHome(true, key, projectName);
        return {key, task, slot, button, label, state, exchange, at};
    }

    // A task started from the global Supervisor chat can have a busy team but
    // no private task messages. Link to the same conversations as the sidebar.
    function taskLink({key, slot, task, label, state, exchange, at, button}) {
        const link = node("button");
        link.dataset.key = key;
        link.title = button.title;
        link.setAttribute("aria-label", button.title);
        link.onclick = button.onclick;
        const name = node("strong", label);
        if (!slot) name.append(messageCount(task.worker_messages));
        const heading = node("span"), detail = node("span");
        heading.append(name, node("span", state));
        detail.append(node("span", exchange), node("time", Number.isFinite(at) ? shortStamp(at) : ""));
        link.append(roleIcon(slot ? "assistant" : "inner"), heading, detail);
        return link;
    }

    let listed;
    function showTaskThreads(id) {
        const group = id && [...directory.values()].find(item => item.members.has(id));
        const worker = group && group.members.get(id);
        const panel = el("task-conversations"), list = el("task-members");
        // renderRow replaces all members of a task together when any of them changes.
        if (worker !== listed) {
            listed = worker;
            const focus = list.contains(document.activeElement) && document.activeElement.dataset.key;
            const buttons = group ? [...group.members.values()]
                .filter(({task, slot}) => task.id === id && (slot || task.worker_messages))
                .map(taskLink) : [];
            panel.hidden = !buttons.length;
            list.replaceChildren(...buttons);
            if (focus) (buttons.find(btn => btn.dataset.key === focus) || viewport).focus({preventScroll:true});
        }
        return !panel.hidden;
    }

    // Each project owns its buttons, even for tasks shared by several projects.
    // Reuse unchanged rows so background polls don't disturb keyboard navigation.
    function renderRow(row, task, name, members) {
        if (task.status === "closed" || !Number.isInteger(task.worker_messages)) {
            row.children[2]?.remove();
            row.signature = row.members = undefined;
            return;
        }
        const signature = JSON.stringify([task.title, task.liveness, task.agent, task.worker_messages,
            task.last_exchange, task.assistants]);
        if (row.signature !== signature) {
            const focus = row.members?.find(member => member.button === document.activeElement);
            row.signature = signature;
            row.members = [memberButton(name, task), ...(task.assistants || []).map(slot => memberButton(name, task, slot))];
            const peers = row.children[2] || node("div", "", "team-members");
            peers.setAttribute("role", "group");
            peers.setAttribute("aria-label", task.title);
            peers.replaceChildren(...row.members.map(member => member.button));
            if (!row.children[2]) row.append(peers);
            if (focus) (row.members.find(m => m.key === focus.key)?.button || row.firstElementChild).focus({preventScroll:true});
        }
        for (const member of row.members) members.set(member.key, member);
    }

    function update(requested, chosen) {
        const explicit = chosen !== undefined || Boolean(requested);
        const target = requested || (chosen === undefined ? channel?.key || preferred : undefined);
        let item = directory.get(chosen ?? project);
        if (target && !item?.members.has(target)) {
            item = [...directory.values()].find(group => group.members.has(target)) || item;
        }
        if (!item) item = [...directory.values()].find(group => group.members.size);
        const member = target ? item?.members.get(target) : item?.members.values().next().value;
        if (item && (explicit || (!channel && member && !preferred))) {
            expandedProjects.add(item.name);
            item.filteredFold = "";
            item.setExpanded(true);
        }
        if (project !== item?.name) {
            close();
            project = item?.name;
        }
        const title = el("workspace-title");
        title.textContent = title.title = item?.label || "Projects";
        document.title = title.textContent + " · Autopilot";
        for (const group of directory.values()) group.button.setAttribute("aria-current", String(group === item));
        if (member) return show(member, explicit);
        // Never silently replace a missing assignment with a different conversation.
        close();
        preferred = target;
        el("channel-none").hidden = el("workspace-title").hidden = false;
    }
    function offline() {
        if (channel?.slot) {
            channel.loaded = false;
            log.replaceChildren();
        }
        el("channel-error").textContent = "Connection lost. Project information may be out of date.";
    }
    function address() {
        return channel ? "#projects/" + encodeURIComponent(project) + "/" + channel.key : "#projects";
    }
    return {update, close, offline, refresh, renderRow, showTaskThreads, address};
}
