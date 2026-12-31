"use strict";

function agentCount(value) {
    return value + (value === 1 ? " agent message" : " agent messages");
}

// A worker belongs to one task. The channel never calls the private conversation
// or inbox endpoints. Pagination follows immutable message IDs, not receipts.
function workerChannels() {
    const map = el("channel-map"), view = el("channel-view"), log = el("channel-log");
    const draft = el("channel-draft"), send = el("channel-send"), join = el("channel-join");
    const posting = new Set(), failures = new Map();
    let channel, workers = [], preferred = readTab("channel").id;
    const endpoint = id => "/api/channel/" + encodeURIComponent(id);

    function close() {
        if (!channel) return;
        channel.controller.abort();
        channel = null;
        log.replaceChildren();
        draft.value = "";
        el("channel-thread").hidden = true;
    }
    function compose(open) {
        el("channel-compose").hidden = !open;
        el("channel-passive").hidden = open;
        send.disabled = posting.has(channel.id);
        el("channel-send-error").textContent = failures.get(channel.id) || "";
    }
    join.onclick = () => { compose(true); draft.focus(); };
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
        if (!current || current.loading) return;
        const query = older ? "?before=" + current.first : current.last ? "?after=" + current.last : "";
        current.loading = true;
        try {
            const result = await readOverview(current, "channel/" + encodeURIComponent(current.id) + query);
            if (channel !== current) return;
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
        if (!current || el("channel-compose").hidden || posting.has(current.id) || !content.trim()) return;
        const id = current.id;
        posting.add(id);
        compose(true);
        // A channel switch only aborts reads. Never retry a write automatically.
        try {
            const response = await fetch(endpoint(id), {method:"POST", headers:{...headers,"Content-Type":"application/json"},
                body:JSON.stringify({content})});
            if (!response.ok) throw Error();
            const message = await response.json();
            failures.delete(id);
            if (readTab("shared." + id).text === content) writeTab("shared." + id, {});
            if (channel?.id === id) {
                if (draft.value === content) draft.value = "";
                insert(channel,[message]);
                view.scrollTop = view.scrollHeight;
            }
        } catch {
            failures.set(id, "Delivery unconfirmed. Check the channel before trying again.");
        } finally {
            posting.delete(id);
            if (channel?.id === id) compose(!el("channel-compose").hidden);
        }
    };

    function show(id, focus) {
        const task = workers.find(t => t.id === id);
        if (!task) return;
        if (id !== channel?.id) {
            close();
            preferred = id;
            writeTab("channel", {id});
            channel = {id, rows:new Map(), first:Infinity, last:0, controller:new AbortController()};
            el("channel-thread").hidden = false;
            el("channel-older").hidden = true;
            el("channel-error").textContent = "";
            el("channel-empty").textContent = "Loading messages…";
            const saved = readTab("shared." + id);
            draft.value = typeof saved.text === "string" ? saved.text : "";
            compose(false);
        }
        for (const button of map.children) button.setAttribute("aria-pressed", String(button.dataset.task === id));
        const live = task.liveness === "running";
        el("channel-title").textContent = task.title;
        el("channel-detail").textContent = "Supervisor ↔ Worker · " +
            (live ? "Running" : standings[task.liveness] || "Worker exited") + " · " + agentCount(task.worker_messages);
        el("channel-detail").title = task.session || task.id;
        if (focus) el("channel-title").focus({preventScroll:true});
        return refresh();
    }
    function update(tasks, requested) {
        workers = tasks.filter(t => t.status === "open" && Number.isInteger(t.worker_messages));
        const active = workers.filter(t => t.liveness === "running").length;
        el("worker-count").textContent = active + " active · " + workers.length + (workers.length === 1 ? " channel" : " channels");
        const byId = new Map(Array.from(map.children).map(b => [b.dataset.task,b]));
        workers.forEach((task, i) => {
            let button = byId.get(task.id);
            if (!button) {
                button = node("button", "", "channel-node");
                button.dataset.task = task.id;
                button.setAttribute("aria-controls","channel-thread");
                const worker = node("span", "", "worker-node");
                worker.append(node("small"), node("strong"));
                button.append(node("span", "", "channel-edge"), worker);
                button.onclick = () => show(task.id,true);
            }
            byId.delete(task.id);
            button.dataset.live = String(task.liveness === "running");
            const [edge, worker] = button.children;
            edge.textContent = String(task.worker_messages);
            edge.title = agentCount(task.worker_messages);
            worker.children[0].textContent = task.liveness === "running" ? "Worker · Running" :
                "Worker · " + (standings[task.liveness] || "Exited");
            worker.children[1].textContent = task.title;
            button.title = [task.title, task.session || task.id, edge.title].join(" · ");
            button.setAttribute("aria-label", button.title);
            if (map.children[i] !== button) map.insertBefore(button,map.children[i] || null);
        });
        for (const old of byId.values()) old.remove();
        el("channel-none").hidden = Boolean(workers.length);
        if (!workers.length) return close();
        const id = requested || channel?.id || preferred;
        return show(workers.some(t => t.id === id) ? id : workers[0].id, Boolean(requested));
    }
    function offline() {
        el("channel-error").textContent = "Connection lost. Channel information may be out of date.";
    }
    return {update, close, offline};
}
