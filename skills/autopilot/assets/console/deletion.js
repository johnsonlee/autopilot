"use strict";

// A preview never opens the task conversation. Bind the destructive request
// to this dialog's task even if the sidebar reorders during a poll.
function deletionDialog(onDeleted) {
    const dialog = el("delete-dialog"), input = el("delete-input");
    const confirm = el("delete-confirm"), cancel = el("delete-cancel");
    const status = el("delete-status"), error = el("delete-error");
    const warning = el("delete-discard"), changes = el("delete-discard-list");
    const labels = new Map([["ignored","ignored files"], ["tracked changes","tracked changes"],
        ["untracked","untracked files"]]);
    let current, busy = false;

    function review({worker_dir, worktrees}) {
        if (!Array.isArray(worktrees)) throw Error("Cannot verify task worktrees.");
        const paths = [], losses = [];
        function pathRow(label, path) {
            const line = node("li", label);
            line.append(node("code", path));
            paths.push(line);
        }
        if (worker_dir) pathRow("Worker files and scripts", worker_dir);
        for (const tree of worktrees) {
            if (tree?.state === "blocked") {
                throw Error((tree.path?.split("/").pop() || "Worktree") + " · " + (tree.reason || "Cannot remove worktree."));
            }
            if (!["ready","missing"].includes(tree?.state) || typeof tree.path !== "string" || !tree.path) {
                throw Error("Cannot verify task worktrees.");
            }
            const {path, state, discard = []} = tree;
            if (!Array.isArray(discard) || discard.some(kind => !labels.has(kind)) || (state === "missing" && discard.length)) {
                throw Error("Cannot verify local changes.");
            }
            pathRow(state === "missing" ? "Worktree already absent" : "Worktree", path);
            if (discard.length) {
                losses.push(node("li", path.split("/").pop() + " · " + discard.map(kind => labels.get(kind)).join(", ")));
            }
        }
        el("delete-paths").replaceChildren(...paths);
        el("delete-history").hidden = !worktrees.some(tree => tree.state === "ready");
        changes.replaceChildren(...losses);
        warning.hidden = !losses.length;
        if (losses.length) input.setAttribute("aria-describedby", "delete-discard");
        else input.removeAttribute("aria-describedby");
    }
    function validate() {
        confirm.disabled = busy || input.disabled || !current?.worktrees || input.value !== current.id;
    }
    input.oninput = validate;
    function close() {
        if (busy) return;
        current?.controller.abort();
        current = null;
        dialog.close();
    }
    cancel.onclick = close;
    dialog.oncancel = event => { event.preventDefault(); close(); };

    async function request(item, payload) {
        const query = payload ? "" : "?check=worktrees";
        const response = await fetch("/api/deletion/" + encodeURIComponent(item.id) + query, {
            headers:{...headers, "Content-Type":"application/json"}, cache:"no-store",
            signal:item.controller.signal, ...(payload && {method:"POST", body:JSON.stringify(payload)})
        });
        const data = await response.json();
        if (!response.ok || data.task !== item.id) throw Error(data.error || "Task unavailable. Refresh and try again.");
        return data;
    }
    function finish(title, message) {
        el("delete-title").textContent = title;
        el("delete-impact").hidden = el("delete-preview").hidden = confirm.hidden = true;
        input.value = "";
        input.disabled = confirm.disabled = true;
        status.textContent = "";
        error.textContent = message;
        cancel.disabled = false;
        cancel.textContent = "Close";
        cancel.focus();
    }
    async function open(task) {
        if (busy || dialog.open || !task) return;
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
        status.textContent = "Checking worker and worktrees…";
        dialog.showModal();
        try {
            const data = await request(item);
            if (item !== current) return;
            review(data);
            item.worktrees = data.worktrees;
            el("delete-preview").hidden = false;
            status.textContent = "";
            input.disabled = false;
            input.focus();
        } catch (e) {
            if (current === item) finish("Cannot delete task", e.message);
        }
    }
    confirm.onclick = async () => {
        validate();
        if (confirm.disabled) return;
        const item = current;
        const payload = {confirmation:input.value, worktrees:item.worktrees};
        // A partial cleanup or a changed checkout requires a fresh review.
        item.worktrees = null;
        busy = input.disabled = cancel.disabled = confirm.disabled = true;
        status.textContent = "Deleting task…";
        let result;
        try {
            result = await request(item, payload);
            if (result.deleted !== true) throw Error(result.error || "Check the task before retrying.");
        } catch (e) {
            finish("Deletion not confirmed", e.message);
            return;
        } finally {
            busy = cancel.disabled = false;
            status.textContent = "";
        }
        if (result.warning) finish("Task deleted", result.warning);
        else close();
        onDeleted(item.id);
    };
    return open;
}
