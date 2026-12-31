"use strict";

// A preview never opens the task conversation. Bind the destructive request
// to this dialog's task even if the sidebar reorders during a poll.
function deletionDialog(onDeleted) {
    const dialog = el("delete-dialog"), input = el("delete-input");
    const confirm = el("delete-confirm"), cancel = el("delete-cancel");
    const cleanup = el("delete-worktrees"), error = el("delete-error");
    const backup = el("delete-backup-ignored"), backupOption = el("delete-backup-option");
    const backups = el("delete-backups"), backupPaths = el("delete-backup-paths");
    let current, busy = false;
    function resetBackup() {
        backup.checked = false;
        backupOption.hidden = backup.disabled = backups.hidden = true;
        backupPaths.replaceChildren();
    }
    function validate() {
        confirm.disabled = busy || confirm.hidden || input.disabled || input.value !== current?.id ||
            (cleanup.checked && (!current?.checked || (!backupOption.hidden && !backup.checked)));
    }
    input.oninput = validate;
    function close() {
        if (busy) return;
        current?.controller.abort();
        current?.probe?.abort();
        current = null;
        resetBackup();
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
    backup.onchange = () => {
        if (busy || backup.disabled || !cleanup.checked || !current?.checked) return;
        input.value = "";
        input.disabled = !backup.checked;
        validate();
        if (!input.disabled) input.focus();
    };
    cleanup.onchange = async () => {
        const item = current;
        if (!item || busy || cleanup.disabled) return;
        item.probe?.abort();
        item.checked = false;
        resetBackup();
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
            const blocked = data.worktrees.filter(tree => tree.state === "blocked");
            if (blocked.length) {
                const reasons = blocked.map(tree => tree.path.split("/").pop() + " · " + tree.reason).join(" · ");
                if (!blocked.every(tree => tree.backup_available === true)) throw Error(reasons);
                item.checked = true;
                backupOption.hidden = backup.disabled = false;
                status.textContent = reasons;
                backup.focus();
                return;
            }
            if (!data.worktrees.some(tree => tree.state === "ready")) throw Error("No worktrees left to remove.");
            item.checked = true;
            status.textContent = "Local checks passed. Confirmation also checks published history.";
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
        resetBackup();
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
        if (payload.remove_worktrees && !backupOption.hidden && backup.checked) payload.backup_ignored = true;
        let result;
        busy = input.disabled = cleanup.disabled = backup.disabled = cancel.disabled = confirm.disabled = true;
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
            backup.disabled = backupOption.hidden;
            el("delete-status").textContent = "";
        }
        const saved = (result.worktrees || []).filter(tree => tree.backup);
        if (result.warning || saved.length) {
            el("delete-title").textContent = "Task deleted";
            el("delete-impact").hidden = el("delete-preview").hidden = confirm.hidden = true;
            error.textContent = result.warning || "";
            for (const tree of saved) {
                const line = node("li");
                line.append(node("code", tree.backup));
                backupPaths.append(line);
            }
            backups.hidden = !saved.length;
            cancel.textContent = "Close";
            cancel.focus();
        } else close();
        onDeleted(item.id);
    };
    return open;
}
