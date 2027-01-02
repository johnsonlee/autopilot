"use strict";
const zh = navigator.language.startsWith("zh");
const t = (en, cn) => zh ? cn : en;
document.documentElement.lang = zh ? "zh" : "en";
const $ = selector => document.querySelector(selector);
const list = $("#channels"), statusLine = $("[role=status]"), bot = $("a"), retry = $("#retry");
$("h1").textContent = t("Channel messages", "频道双向通信");
$("#intro").textContent = t("Post in a channel to message Supervisor. Replies appear in the same channel and are visible to all subscribers.",
    "开启后，直接在频道发消息，Supervisor 就会在原频道回复。所有订阅者都能看到回复。");
$("footer").textContent = t("Only your paired account and this bot can have posting rights. Confirm setting changes in your private bot chat.",
    "仅限配对账号和 Bot 有发帖权限的频道。更改设置时，需在 Bot 私聊中确认。");
const results = {
    pending: t("Confirm in your paired Telegram chat within 3 minutes.", "请在 3 分钟内用已配对的 Telegram 账号确认。"),
    saved: t("Saved.", "已保存。"),
    cancelled: t("Cancelled. Settings unchanged.", "已取消，设置未变。"),
    failed: t("Could not save. Check who can post in this channel.", "保存失败，请检查频道发帖权限。")
};
const errors = new Map([
    ["Only the paired account and this bot may have permission to post in this channel.", "请确保只有配对账号和这个 Bot 有频道发帖权限。"],
    ["Wait 30 seconds before requesting another confirmation.", "请等 30 秒再请求确认。"]
]);
let timer, busy = false, pending = false;
function render(data) {
    const focused = document.activeElement.dataset.version;
    const rows = data.channels.map(({project, title, version, epoch}) => {
        const button = document.createElement("button"), text = document.createElement("span");
        const name = project || t("Default channel", "默认频道");
        button.type = "button";
        button.dataset.version = version;
        button.setAttribute("role", "switch");
        button.setAttribute("aria-checked", String(!!epoch));
        text.textContent = name;
        const detail = document.createElement("small");
        detail.textContent = [title === name ? "" : title, epoch ? t("Two-way", "双向通信") : t("Posts only", "仅推送")].filter(Boolean).join(" · ");
        text.append(detail);
        button.append(text);
        button.onclick = () => load({version, epoch});
        return button;
    });
    list.replaceChildren(...rows);
    rows.find(row => row.dataset.version === focused)?.focus({preventScroll:true});
    const current = data.channels.find(c => c.version === data.version);
    statusLine.textContent = current ? (current.project || current.title) + " · " + results[data.outcome]
        : pending ? t("Request expired. Try again.", "请求已过期，请重试。")
        : rows.length ? "" : t("Set up channel posts in Console first.", "请先在 Console 中配置推送频道。");
    statusLine.classList.toggle("error", data.outcome === "failed");
    pending = data.outcome === "pending";
    bot.hidden = !pending;
    if (pending) {
        bot.href = "https://t.me/" + encodeURIComponent(data.username);
        bot.textContent = t("Open ", "打开 ") + "@" + data.username;
        timer = setTimeout(() => load(), 3000);
    }
}
async function load(change) {
    if (busy || document.hidden) return;
    busy = true;
    clearTimeout(timer);
    retry.hidden = true;
    if (change) {
        bot.hidden = true;
        statusLine.className = "";
        statusLine.textContent = t("Checking channel…", "正在检查频道…");
    }
    try {
        const response = await fetch("./replies", {method:"POST", redirect:"error", mode:"same-origin",
            referrerPolicy:"same-origin", headers:{"Content-Type":"application/json","X-Autopilot-Console":"1"},
            body:JSON.stringify(change || {action:"status"}), signal:AbortSignal.timeout?.(60000)});
        const data = await response.json();
        if (!response.ok) throw new Error(zh && errors.get(data.error) || data.error);
        render(data);
    } catch (error) {
        statusLine.className = "error";
        statusLine.textContent = error.message && !/fetch|load failed|json|unexpected/i.test(error.message)
            ? error.message : t("Connection unavailable. Check Wi-Fi and link expiry.", "无法连接，请检查 Wi-Fi 和链接有效期。");
        retry.textContent = t("Refresh", "刷新");
        retry.hidden = false;
    } finally {
        busy = false;
        for (const button of list.children) button.disabled = pending;
    }
}
retry.onclick = () => load();
document.addEventListener("visibilitychange", () => load());
load();
