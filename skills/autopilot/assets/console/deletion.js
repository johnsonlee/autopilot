"use strict";

// A preview never opens the task conversation. Bind the destructive request
// to this dialog's task even if the sidebar reorders during a poll.
function deletionDialog(onDeleted) {
    const dialog = el("delete-dialog"), input = el("delete-input");
    const confirm = el("delete-confirm"), cancel = el("delete-cancel");
    const cleanup = el("delete-worktrees"), error = el("delete-error");
    const warning = el("delete-discard"), changes = el("delete-discard-list");
    const labels = new Map([["ignored","ignored files"], ["tracked changes","tracked changes"],
        ["untracked","untracked files"]]);
    let current, busy = false;
    function resetCheck() {
        warning.hidden = true;
        changes.replaceChildren();
    }
    function review(trees) {
        const blocked = trees.filter(tree => tree.state === "blocked");
        if (blocked.length) {
            throw Error(blocked.map(tree => tree.path.split("/").pop() + " · " + tree.reason).join(" · "));
        }
        const ready = trees.filter(tree => tree.state === "ready");
        if (!ready.length) throw Error("No worktrees left to remove.");
        const rows = [];
        for (const tree of ready) {
            if (tree.discard === undefined) continue;
            if (!Array.isArray(tree.discard) || tree.discard.some(kind => !labels.has(kind))) {
                throw Error("Cannot verify local changes.");
            }
            if (!tree.discard.length) continue;
            const kinds = tree.discard.map(kind => labels.get(kind));
            rows.push(node("li", tree.path.split("/").pop() + " · " + kinds.join(", ")));
        }
        changes.replaceChildren(...rows);
        warning.hidden = !rows.length;
        return rows.length ? "discard" : "clean";
    }
    function validate() {
        confirm.disabled = busy || confirm.hidden || input.disabled || input.value !== current?.id ||
            (cleanup.checked && !current?.check);
    }
    input.oninput = validate;
    function close() {
        if (busy) return;
        current?.controller.abort();
        current?.probe?.abort();
        current = null;
        resetCheck();
        dialog.close();
    }
    cancel.onclick = close;
    dialog.oncancel = event => { event.preventDefault(); close(); };

    async function request(item, options, query = "") {
        const response = await fetch("/api/deletion/" + encodeURIComponent(item.id) + query, {
            headers:{...headers, "Content-Type":"application/json"}, cache:"no-store",
            signal:item.controller.signal, ...options
        });
        const data = await response.json();
        if (!response.ok || data.task !== item.id) throw Error(data.error || "Task unavailable. Refresh and try again.");
        return data;
    }
    cleanup.onchange = async () => {
        const item = current;
        if (!item || busy || cleanup.disabled) return;
        item.probe?.abort();
        item.check = null;
        resetCheck();
        input.value = "";
        input.disabled = cleanup.checked;
        validate();
        error.textContent = "";
        const status = el("delete-status");
        if (!cleanup.checked) {
            status.textContent = "";
            input.focus();
            return;
        }
        const probe = item.probe = new AbortController();
        status.textContent = "Checking local files and Git state…";
        try {
            const data = await request(item, {signal:probe.signal}, "?check=worktrees");
            if (item !== current || probe.signal.aborted) return;
            item.check = review(data.worktrees);
            status.textContent = "";
            input.disabled = false;
            input.focus();
        } catch (e) {
            if (item !== current || probe.signal.aborted) return;
            status.textContent = "";
            error.textContent = e.message + " · Uncheck “Also remove worktrees” to keep them.";
        }
    };
    async function open(task) {
        if (busy || dialog.open || !task) return;
        resetCheck();
        const item = current = {id:task.id, controller:new AbortController()};
        cancel.textContent = "Cancel";
        el("delete-title").textContent = "Delete task?";
        el("delete-impact").hidden = confirm.hidden = false;
        el("delete-name").textContent = task.title;
        el("delete-id").textContent = task.id;
        el("delete-preview").hidden = true;
        error.textContent = "";
        input.value = "";
        input.disabled = confirm.disabled = true;
        cleanup.checked = false;
        el("delete-status").textContent = "Checking worker and worktrees…";
        dialog.showModal();
        try {
            const data = await request(item);
            if (item !== current) return;
            const paths = el("delete-paths");
            paths.replaceChildren();
            if (data.worker_dir) {
                const files = node("li", "Worker files and scripts will be deleted");
                files.append(node("code", data.worker_dir));
                paths.append(files);
            }
            for (const tree of data.worktrees) {
                const line = node("li", tree.state === "ready" ? "Worktree" : tree.reason);
                line.append(node("code", tree.path));
                paths.append(line);
            }
            const available = data.worktrees.some(tree => tree.state === "ready");
            el("delete-option").hidden = !available || data.worktrees.some(tree => tree.state === "blocked");
            cleanup.disabled = el("delete-option").hidden;
            el("delete-preview").hidden = false;
            el("delete-status").textContent = "";
            input.disabled = false;
            input.focus();
        } catch (e) {
            if (current === item) {
                el("delete-status").textContent = "";
                error.textContent = e.message;
            }
        }
    }
    confirm.onclick = async () => {
        validate();
        if (confirm.disabled) return;
        const item = current;
        const payload = {confirmation:input.value, remove_worktrees:cleanup.checked && !cleanup.disabled};
        // Explicit false identifies a reviewed clean checkout without authorizing
        // discard if new local changes appear before confirmation.
        if (payload.remove_worktrees) payload.discard_local = item.check === "discard";
        let result;
        busy = input.disabled = cleanup.disabled = cancel.disabled = confirm.disabled = true;
        error.textContent = "";
        el("delete-status").textContent = cleanup.checked ? "Checking and removing worktrees…" : "Deleting task…";
        try {
            result = await request(item, {method:"POST", body:JSON.stringify(payload)});
            if (!result.deleted) throw Error(result.error || "Deletion not confirmed. Check the task before retrying.");
        } catch (e) {
            error.textContent = e.message;
            input.value = "";
            return;
        } finally {
            busy = input.disabled = cancel.disabled = false;
            cleanup.disabled = el("delete-option").hidden;
            el("delete-status").textContent = "";
        }
        if (result.warning) {
            el("delete-title").textContent = "Task deleted";
            el("delete-impact").hidden = el("delete-preview").hidden = confirm.hidden = true;
            error.textContent = result.warning;
            cancel.textContent = "Close";
            cancel.focus();
        } else close();
        onDeleted(item.id);
    };
    return open;
}
