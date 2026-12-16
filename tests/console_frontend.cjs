// Run with node --test tests/console_frontend.cjs. No browser or npm dependencies.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assets = path.join(__dirname, "../skills/autopilot/assets/console");
const source = fs.readFileSync(path.join(assets, "console.js"), "utf8");
const html = fs.readFileSync(path.join(assets, "index.html"), "utf8");

function harness(stored=null,denied=false) {
    const document = {};
    class Element {
        constructor(tagName) {
            this.tagName = tagName.toUpperCase();
            this.children = [];
            this.dataset = {};
            this.value = "";
            this.style = {setProperty:(k,v) => this.style[k]=v};
            this.textContent = "";
        }
        append(...items) { for (const item of items) this.insertBefore(item, null); }
        insertBefore(item, before) {
            item.remove();
            item.parent = this;
            this.children.splice(before ? this.children.indexOf(before) : this.children.length, 0, item);
        }
        remove() {
            if (this.parent) this.parent.children.splice(this.parent.children.indexOf(this), 1);
            this.parent = null;
        }
        addEventListener(name, fn) { this["on"+name]=fn; }
        querySelector(selector) {
            return this.children.find(node => "." + node.className === selector || node.querySelector(selector))
                ?.find(selector) || null;
        }
        find(selector) { return "." + this.className === selector ? this : this.querySelector(selector); }
        prepend(...items) { for (const item of items.reverse()) this.insertBefore(item, this.children[0]); }
        getBoundingClientRect() { return this.bounds || {left:0,right:640,width:640}; }
        get firstElementChild() { return this.children[0]; }
        replaceChildren(...items) { this.children = items; this.textContent = ""; }
        setAttribute(key, value) { this[key] = value; }
        removeAttribute(key) { delete this[key]; }
        getAttribute(key) { return this[key]; }
        focus() { document.activeElement = this; }
        contains(el) { return this === el || this.children.some(child => child.contains(el)); }
        text() { return [this.textContent, ...this.children.map(child => child.text())].join(" "); }
        set innerHTML(value) { throw Error("Task data must use text nodes"); }
    }
    const ids = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m => [m[1], new Element("div")]));
    const systemDialog=ids["system-dialog"];
    ids["system-sidebar"].append(ids["system-panel"]);
    systemDialog.open=false;
    systemDialog.showModal=() => { systemDialog.open=true; ids["system-close"].focus(); };
    systemDialog.close=() => { systemDialog.open=false; ids["system-toggle"].focus(); systemDialog.onclose?.(); };
    ids["options-popover"].hidePopover=()=>{};
    ids["toolbar-controls"].append(ids["console-actions"]);
    ids["console-actions"].append(ids.themes);
    ids["conversation-list"].append(ids.sidebar);
    ids["task-picker"].showModal=()=>{ ids["task-picker"].open=true; };
    ids["task-picker"].close=()=>{ ids["task-picker"].open=false; };
    document.body = new Element("body");
    document.body.style = {setProperty:(k,v) => document.body.style[k]=v};
    document.documentElement = new Element("html");
    document.documentElement.clientWidth = 1200;
    document.createElementNS = (ns,tag) => Object.assign(new Element(tag),{namespaceURI:ns});
    document.createElement = tag => new Element(tag);
    document.getElementById = id => ids[id];
    const media = {matches:true,addEventListener(_,fn) { this.change = fn; }};
    const listeners = {};
    let readyFonts;
    const fonts = {ready:new Promise(resolve => readyFonts=resolve),
        addEventListener(event,fn) { this[event]=fn; },removeEventListener(event) { delete this[event]; }};
    document.fonts = fonts;
    const visual = {width:1200,offsetLeft:0,addEventListener(event,fn) { this[event]=fn; },
        removeEventListener(event) { delete this[event]; }};
    const handlers = new Map();
    const window = {innerWidth:1200,visualViewport:visual,addEventListener(event,fn) {
        if (!handlers.has(event)) handlers.set(event,new Set());
        handlers.get(event).add(fn);
        listeners[event]=(...args)=>handlers.get(event).forEach(handler=>handler(...args));
    },removeEventListener(event,fn) { handlers.get(event)?.delete(fn); }};
    const h = {ids, document, media, listeners, window, readyFonts, sockets:[], terms:[], writes:[], tasks:[], system:{}};
    const localStorage = {
        getItem() { if (denied) throw Error(); return stored; },
        setItem(_,value) { if (denied) throw Error(); h.saved=JSON.parse(value); }
    };
    h.chat = {one:[],two:[]};
    h.lists = [];
    h.sent = [];
    const fetch = async (url,options) => {
        if (url.startsWith("/api/summary/")) return h.summary ? h.summary(url,options) : {ok:false};
        if (url.startsWith("/api/topics/")) return h.topics(url,options);
        if (url.startsWith("/api/activity/")) return h.activity(url, options);
        if (url.startsWith("/reports/")) return h.report(url, options);
        if (url.startsWith("/api/messages/")) {
            const name = url.split("/").at(-1).split("?")[0];
            assert.equal(options.headers["X-Autopilot-Console"], "1");
            if (options.method === "POST") {
                const body = JSON.parse(options.body);
                h.sent.push([name,body]);
                if (h.sendFails) return {ok:false};
                const message={id:100, content:body.content, sender:"user", status:"unread", created_at:5};
                h.chat[name].push(message);
                return {ok:true,json:async()=>message};
            }
            return {ok:!h.offline && !h.chatOffline,json:async()=>({messages:h.chat[name],cursor:2})};
        }
        h.lists.push(url);
        const page = typeof h.tasks === "function" ? h.tasks(url) : {tasks:h.tasks};
        return {ok:!h.offline,json:async()=>({...page,system:h.system})};
    };
    vm.runInNewContext(source,{document,window,AbortController,location:{},localStorage,
        matchMedia:()=>media,fetch,setTimeout(fn) { h.tick=fn; }});
    return h;
}

const one = {id:"one", title:"<sample>",session:"autopilot-one",report:true,liveness:"running"};
const two = {...one,id:"two",title:"Second",session:"autopilot-two"};
const settle = () => new Promise(resolve => setImmediate(resolve));

test("four actual meters, pending values, network directions and unavailable samples", async () => {
    const h=harness(), {ids}=h;await settle();
    h.system={cpu:{state:"pending",cores:[{id:0,state:"pending"}]},network:{state:"unavailable"}};await h.tick();
    const row=ids.cores.children[0], meter=row.children[1];
    assert.equal(meter.hidden,true);assert.equal(ids["disk-detail"].textContent,"Unavailable");
    h.system={cpu:{state:"ready",cores:[{id:0,state:"ready",percent:12.3},{id:4,state:"ready",percent:83}]},
        memory:{used:1024,total:4096},disk:{used:512,total:1024,free:512},network:{state:"ready",up:2048,down:350}};
    await h.tick();
    assert.equal(ids.cpu.textContent,"48%");
    assert.equal(ids["cpu-meter"]["aria-valuenow"],"47.7");
    assert.equal(ids["cpu-core-count"].textContent,"2 cores");
    assert.equal(ids.cores.hidden,true);
    ids["cpu-core-count"].onclick();
    assert.equal(ids.cores.hidden,false);
    await h.tick();
    assert.equal(ids.cores.hidden,false);assert.equal(ids.cores.children[0],row);
    assert.equal(row.children[2].textContent,"12%");assert.equal(ids.cores.children[1].children[2].textContent,"83%");
    assert.equal(ids.memory.textContent,"25%");assert.equal(ids["memory-detail"].textContent,"1.0 KiB / 4.0 KiB");
    assert.equal(ids.disk.textContent,"50%");assert.equal(ids["disk-detail"].textContent,"512 B free");
    assert.equal(ids["network-rates"].hidden,false);
    assert.equal(ids["network-upload"].textContent,"2.0 KiB/s");
    assert.equal(ids["network-download"].textContent,"350 B/s");
    assert.equal(meter["aria-valuenow"],"12.3");assert.equal(meter.style["--fill"],"10%");
    assert.equal(ids["memory-meter"].style["--fill"],"25%");assert.equal(ids["disk-meter"].style["--fill"],"50%");
    h.system.cpu.cores=[{id:0,state:"ready",percent:112}];await h.tick();
    assert.equal(ids.cores.children.length,1);assert.equal(meter["aria-valuenow"],"100");assert.equal(meter.dataset.level,"high");
    h.system.cpu.cores[0].percent=-1;await h.tick();assert.equal(meter.style["--fill"],"0%");
    h.offline=true;await h.tick();assert.equal(ids["memory-detail"].textContent,"Unavailable");assert.equal(ids.cores.children.length,0);
});

test("report iframe retains scroll across polls and reopening, handles changes, failures and stale requests", async () => {
    const h=harness('{"reportOpen":true,"reportWidth":380}'), {ids}=h;
    const requests=[];
    h.report=(url,options)=>new Promise(resolve=>requests.push({url,options,finish:(ok=true,size="10")=>resolve({ok,headers:{get:()=>size}})}));
    await settle();
    assert.equal(ids["report-message"].textContent,"No active task.");
    h.tasks=[one,two];await h.tick();
    assert.equal(requests.length,0);
    ids["report-tab"].onclick();
    assert.equal(requests[0].options.method,"HEAD");
    assert.equal(ids["report-message"].textContent,"Loading report…");
    requests[0].finish();await settle();
    const host=ids["report-frame"], frame=host.children[0];
    assert.equal(frame.src,"/reports/one");assert.equal(frame.getAttribute("sandbox"),"");assert.equal(frame.srcdoc,undefined);
    frame.onload();assert.equal(ids["report-message"].textContent,"");
    ids["conversation-tab"].onclick();assert.ok(ids["report-panel"].hidden);
    ids["report-tab"].onclick();await h.tick();assert.equal(host.children[0],frame);assert.equal(requests.length,1);
    h.tasks=[{...one,report_version:"two"},two];await h.tick();assert.equal(host.children.length,0);
    ids.sessions.children[1].onclick();assert.equal(requests[1].options.signal.aborted,true);
    requests[1].finish();requests[2].finish(false);await settle();
    assert.equal(host.children.length,0);assert.match(ids["report-message"].textContent,/unavailable/);
    await h.tick();assert.equal(requests.length,3);
    ids["report-refresh"].onclick();requests[3].finish(true,"0");await settle();assert.match(ids["report-message"].textContent,/empty/);
    ids["report-refresh"].onclick();requests[4].finish();await settle();assert.equal(host.children[0].src,"/reports/two");
    h.tasks=[{...two,report:false}];await h.tick();assert.equal(host.children.length,0);assert.match(ids["report-message"].textContent,/No report/);
    h.tasks=[];await h.tick();assert.match(ids["report-message"].textContent,/No active/);
});

test("workspace tabs keep the task, draft and reading position with keyboard navigation",async () => {
    const h=harness(), {ids}=h;
    await settle();h.tasks=[{...one,report:false},two];await h.tick();
    const viewport=ids.viewport;
    Object.assign(viewport,{scrollTop:200,scrollHeight:1000,clientHeight:300});
    ids.draft.value="draft for this task";
    ids.draft.oninput();
    ids["conversation-tab"].onkeydown({key:"ArrowRight",preventDefault(){}});
    assert.equal(ids["conversation-panel"].hidden,true);
    assert.equal(ids["report-panel"].hidden,false);
    assert.equal(ids["conversation-tab"].tabIndex,-1);
    assert.equal(ids["report-tab"]["aria-selected"],"true");
    assert.equal(h.document.activeElement,ids["report-tab"]);
    await h.tick();
    viewport.scrollTop=0;
    ids["report-tab"].onkeydown({key:"Home",preventDefault(){}});
    assert.equal(ids["conversation-panel"].hidden,false);
    assert.equal(ids["report-panel"].hidden,true);
    assert.equal(ids["report-tab"]["aria-selected"],"false");
    assert.equal(h.document.activeElement,ids["conversation-tab"]);
    assert.equal(ids.draft.value,"draft for this task");
    assert.equal(viewport.scrollTop,200);
});

test("system metrics move between the desktop sidebar and the mobile dialog",async () => {
    const h=harness(), {ids}=h;
    const dialog=ids["system-dialog"], panel=ids["system-panel"];
    await settle();
    assert.equal(ids["system-sidebar"].hidden,false);
    assert.equal(panel.parent,ids["system-sidebar"]);
    assert.equal(ids["system-divider"].hidden,false);
    assert.equal(ids["system-toggle"].hidden,true);
    h.window.innerWidth=390;h.listeners.resize();
    assert.equal(ids["system-sidebar"].hidden,true);
    assert.equal(ids["system-divider"].hidden,true);
    assert.equal(ids["system-toggle"].hidden,false);
    assert.equal(panel.parent,dialog);
    assert.equal(panel.role,"region");
    assert.equal(dialog.open,false);
    ids["system-toggle"].onclick();
    assert.equal(dialog.open,true);
    assert.equal(h.document.activeElement,ids["system-close"]);
    ids["system-close"].onclick();
    assert.equal(dialog.open,false);
    assert.equal(h.document.activeElement,ids["options-toggle"]);
    ids["system-toggle"].onclick();
    h.window.innerWidth=1200;h.listeners.resize();
    assert.equal(dialog.open,false);
    assert.equal(panel.parent,ids["system-sidebar"]);
    assert.equal(panel.role,"tabpanel");
    assert.equal(h.document.activeElement,ids["system-tab"]);
});

test("both desktop sidebar toggles preserve width and collapse state independently",async () => {
    const h=harness('{"width":280,"systemWidth":300}'), {ids}=h;
    await settle();
    ids.toggle.onclick();
    assert.equal(h.document.body.style["--sidebar-width"],"52px");
    assert.equal(ids.toggle["aria-expanded"],"false");
    assert.equal(h.document.body.style["--system-width"],"300px");
    ids["system-rail-toggle"].onclick();
    assert.equal(h.document.body.style["--system-width"],"52px");
    assert.equal(ids["system-rail-toggle"]["aria-expanded"],"false");
    assert.equal(ids["system-panel"].hidden,true);
    assert.equal(ids["system-divider"].hidden,true);
    ids["system-rail-toggle"].onclick();
    assert.equal(h.document.body.style["--system-width"],"300px");
    assert.equal(ids["system-panel"].hidden,false);
    assert.equal(h.saved.collapsed,true);
    assert.equal(h.saved.systemCollapsed,false);
    ids.toggle.onclick();
    assert.equal(h.document.body.style["--sidebar-width"],"280px");
});

test("the default rails respond to width and preserve manual sizing",async () => {
    const h=harness(), {ids}=h;
    await settle();
    const style=h.document.body.style;
    h.window.innerWidth=1400;h.listeners.resize();
    assert.equal(style["--sidebar-width"],"252px");
    assert.equal(style["--system-width"],"252px");
    h.window.innerWidth=970;h.listeners.resize();
    assert.equal(style["--sidebar-width"],"220px");
    assert.equal(style["--system-width"],"220px");
    ids["system-divider"].onkeydown({key:"End",preventDefault(){}});
    const chosen=style["--system-width"];
    h.window.innerWidth=700;h.listeners.resize();
    assert.equal(ids["system-sidebar"].hidden,true);
    assert.equal(ids["task-picker-toggle"].hidden,false);
    h.window.innerWidth=1400;h.listeners.resize();
    assert.equal(style["--system-width"],chosen);
});

test("the phone header opens task selection and keeps actions in the options menu",async () => {
    const h=harness(), {ids}=h;
    await settle();h.tasks=[one,two];await h.tick();
    h.window.innerWidth=390;h.listeners.resize();
    assert.equal(ids.sidebar.parent,ids["task-picker"]);
    assert.equal(ids["console-actions"].parent,ids["options-popover"]);
    ids["task-picker-toggle"].onclick();
    assert.equal(ids["task-picker"].open,true);
    ids.sessions.children[1].onclick();
    assert.equal(ids["task-picker"].open,false);
    assert.equal(h.document.title,two.title + " · Autopilot");
    h.window.innerWidth=1200;h.listeners.resize();
    assert.equal(ids.sidebar.parent,ids["conversation-list"]);
    assert.equal(ids["console-actions"].parent,ids["toolbar-controls"]);
});

test("conversation sends through the supervisor only and renders live messages as text",async () => {
    const h=harness(), {ids}=h;
    await settle();
    assert.equal(ids.empty.textContent,"No open conversations");
    h.tasks=[one,{...two, unread:1}];
    h.chat.one=[{id:1,content:"<b>safe text</b>",sender:"supervisor",status:"read",created_at:3}];
    await h.tick(); await settle();
    assert.equal(ids.messages.children[0].children[1].textContent,"<b>safe text</b>");
    assert.equal(ids.messages.children[0].querySelector(".receipt")["aria-label"],"Read");
    assert.match(ids.sessions.children[1].text(),/1 unread/);
    ids.draft.value="priority update";
    ids.priority.value="urgent";
    await ids.compose.onsubmit({preventDefault() {}});
    assert.deepEqual(h.sent,[["one",{content:"priority update",priority:"urgent"}]]);
    assert.equal(ids.draft.value,"");
    const receipt=ids.messages.children.at(-1).querySelector(".receipt");
    assert.equal(receipt["aria-label"],"Sent");
    assert.equal(receipt.firstElementChild.firstElementChild.href,"#i-sent");
    h.chat.one.at(-1).status="read";
    await h.tick();
    assert.equal(ids.messages.children.at(-1).querySelector(".receipt"),receipt);
    assert.equal(receipt["aria-label"],"Read by supervisor");
    assert.equal(receipt.firstElementChild.firstElementChild.href,"#i-read");
    ids.sessions.children[1].onclick();
    await settle();
    assert.equal(ids.messages.children.length,0);
    assert.equal(h.document.title,"Second · Autopilot");
    ids.draft.value="keep me";
    h.sendFails=true;
    await ids.compose.onsubmit({preventDefault() {}});
    assert.match(ids["send-error"].textContent,/could not be sent/i);
    assert.equal(ids.draft.value,"keep me");
    assert.ok(!html.includes("WebSocket") && !html.includes("vendor/xterm"));
});

test("older closed conversations are asked for a page at a time and can be selected",async () => {
    // What the server does: every closed conversation with an unread reply, then the
    // most recent others, as many as `closed` asks for (20 at first), 45 in all here.
    const h=harness(), {ids}=h;
    const closed = {...one,session:"",status:"closed",liveness:"ended"};
    const waiting = {...closed,id:"old",title:"Old reply",unread:1};
    const others = Array.from({length:45},(_,n) => ({...closed,id:"c"+n,title:"Closed "+n}));
    h.chat.old=[{id:7,content:"the reply",sender:"supervisor",status:"unread",created_at:3}];
    for (const task of others) h.chat[task.id]=[];
    h.tasks = url => {
        const shown = Number(new URL(url,"http://console").searchParams.get("closed") || 20);
        return {tasks:[waiting,...others.slice(0,shown)],older:shown < others.length};
    };
    const more = ids["older-conversations"];
    await settle();await h.tick();await settle();
    assert.equal(h.lists.at(-1),"/api/tasks");
    assert.equal(ids.other.children.length,21);
    assert.match(ids.other.children[0].text(),/Old reply.*1 unread/);
    assert.equal(more.hidden,false);
    await more.onclick();
    assert.equal(h.lists.at(-1),"/api/tasks?closed=40");
    assert.equal(ids.other.children.length,41);
    assert.equal(more.hidden,false);
    await h.tick();await settle();
    assert.equal(h.lists.at(-1),"/api/tasks?closed=40","a later poll keeps the pages already shown");
    await more.onclick();
    assert.equal(h.lists.at(-1),"/api/tasks?closed=60");
    assert.equal(ids.other.children.length,46);
    assert.equal(more.hidden,true);
    const last=ids.other.children.at(-1);
    last.onclick();await settle();
    assert.equal(h.document.title,"Closed 44 · Autopilot");
    assert.equal(last["aria-current"],"true");
    assert.equal(ids["compose-fields"].hidden,true);
    ids.other.children[0].onclick();await settle();
    assert.equal(h.document.title,"Old reply · Autopilot");
    assert.equal(ids.messages.children[0].children[1].textContent,"the reply");
    h.offline=true;
    await more.onclick();
    assert.equal(ids.other.children.length,46,"a failed request leaves the list as it was");
});

test("closed conversations show connection status with sending controls hidden",async () => {
    const h=harness(), {ids}=h;
    await settle();h.tasks=[{...one,status:"closed"}];await h.tick();await settle();
    assert.equal(ids.compose.hidden,false);
    assert.equal(ids["compose-fields"].hidden,true);
    assert.equal(ids.status.dataset.state,"attached");
    assert.equal(ids["connection-notice"].hidden,true);
    h.chatOffline=true;await h.tick();
    assert.equal(ids.status.dataset.state,"lost");
    assert.equal(ids["connection-notice"].hidden,false);
    h.chatOffline=false;await h.tick();
    assert.equal(ids.status.dataset.state,"attached");
    assert.equal(ids["connection-notice"].hidden,true);
    h.offline=true;await h.tick();
    assert.equal(ids.status.dataset.state,"lost");
});

test("reading the report leaves new conversation messages unread until the conversation opens",async () => {
    const h=harness(), {ids}=h;
    await settle();
    h.tasks=[{...one,report:false}];await h.tick();await settle();
    ids["report-tab"].onclick();
    h.chat.one.push({id:3,content:"A new message",sender:"supervisor",status:"unread",created_at:3});
    await h.tick();
    assert.equal(ids.messages.children.length,0);
    ids["conversation-tab"].onclick();
    await settle();
    const receipt=ids.messages.children[0].querySelector(".receipt");
    assert.equal(receipt["aria-label"],"Unread");
    assert.equal(receipt.firstElementChild.firstElementChild.href,"#i-unread");
});

test("conversation preserves theme preferences independently of the open task",async () => {
    const h=harness('{"theme":"light"}'), {ids}=h;
    await settle();h.tasks=[one];await h.tick();
    assert.equal(h.document.documentElement.dataset.theme,"light");
    assert.equal(ids.themes.parent,ids["desktop-theme"]);
    assert.equal(ids["desktop-theme"].hidden,false);
    h.window.innerWidth=800;h.listeners.resize();
    assert.equal(ids.themes.parent,ids["console-actions"]);
    assert.equal(ids["desktop-theme"].hidden,true);
    h.window.innerWidth=390;h.listeners.resize();
    assert.equal(ids["options-popover"].contains(ids.themes),true);
    assert.equal(ids["theme-light"].checked,true);
    h.window.innerWidth=1200;h.listeners.resize();
    assert.equal(ids.themes.parent,ids["desktop-theme"]);
    ids["theme-system"].checked=true; ids["theme-system"].onchange();
    assert.equal(h.document.documentElement.dataset.theme,"dark");
    h.media.matches=false;h.media.change();
    assert.equal(h.document.documentElement.dataset.theme,"light");
    assert.equal(h.document.title,one.title + " · Autopilot");
});

test("activity is opt-in, read-only, paged and discarded on task changes", async () => {
    const h=harness(), {ids}=h, panel=ids.activity, list=ids["activity-list"], calls=[];
    await settle();
    let frame={task:"one",messages:[],todos:[],obstacles:[],more:false};
    h.activity=async (url, options)=>{
        calls.push(url);
        assert.equal(options.headers["X-Autopilot-Console"],"1");
        assert.equal(options.method,undefined);
        return {ok:true,json:async()=>frame};
    };
    h.tasks=[one,two];await h.tick();
    assert.equal(panel.open,false);
    assert.equal(calls.length,0);
    panel.open=true;await panel.ontoggle();
    assert.match(ids["activity-status"].text(),/No supervisor/);
    frame.messages=[{id:4,sender:"inner",receiver:"supervisor",at:12,text:"<img onerror=fail>"}];
    frame.todos=[{id:9,status:"in_progress",at:9,text:"Check"}];
    frame.obstacles=[{status:"resolved",at:10,text:"Build"}];
    frame.more=true;
    await h.tick();await settle();
    assert.match(list.text(),/Worker → Supervisor.*<img onerror=fail>.*resolved.*in progress/);
    assert.match(ids["activity-task"].text(),/one/);
    assert.match(ids["activity-time"].text(),/Latest/);
    assert.equal(ids.messages.children.length,0);
    frame.messages=[{id:1,sender:"supervisor",receiver:"inner",at:1,text:"Start"}];frame.more=false;
    await ids["activity-older"].onclick();
    assert.equal(calls.at(-1),"/api/activity/one?before=4");
    assert.match(list.text(),/Supervisor → Worker.*Start/);
    assert.equal(ids["activity-older"].hidden,true);
    frame.messages=[{id:5,sender:"inner",receiver:"supervisor",at:13,text:"Done"}];
    await h.tick();await settle();
    assert.equal(calls.at(-1),"/api/activity/one?after=4");
    assert.match(list.children[0].text(),/Done/);
    panel.open=false;await panel.ontoggle();
    const count=calls.length;
    await h.tick();assert.equal(calls.length,count);
    h.activity=async()=>({ok:false});
    panel.open=true;await panel.ontoggle();
    assert.match(ids["activity-status"].text(),/unavailable/);
    let finish;
    h.activity=()=>new Promise(resolve=>finish=resolve);
    const pending=panel.ontoggle();
    ids.sessions.children[1].onclick();
    panel.open=true;
    finish({ok:true,json:async()=>frame});await pending;
    assert.equal(list.children.length,0);
    assert.equal(ids["activity-task"].textContent,"");
});

test("only Active starts open and polling retains group choices and unread totals",async()=>{
    assert.match(html,/<details [^>]*id="active-group" open hidden>/);
    assert.match(html,/<details [^>]*id="other-group" hidden>/);
    assert.match(html,/id="other-group"[^>]*>[^]*?id="older-conversations"[^]*?<\/details>/);
    const h=harness(),{ids}=h;await settle();
    const active=ids["active-group"],other=ids["other-group"];
    h.tasks=[one,{...two,liveness:"ended",unread:3}];await h.tick();
    assert.equal(ids["other-count"].textContent,"1");
    assert.equal(ids["other-unread"].textContent,"3 unread");
    other.open=true;active.open=false;
    ids.other.children[0].onclick();await settle();
    await h.tick();
    assert.equal(other.open,true);assert.equal(active.open,false);
    other.open=false;
    h.tasks=[{...two,liveness:"ended",unread:0}];await h.tick();
    assert.equal(active.hidden,true);assert.equal(other.hidden,false);
    assert.equal(other.open,false);assert.equal(ids["other-unread"].textContent,"");
    assert.equal(ids.other.children[0]["aria-current"],"true");
});

test("the overview and shared topic follow the selected task without reading hidden messages",async()=>{
    const h=harness(),{ids}=h;await settle();
    h.tasks=[{...one,supervisor:"running"},two];
    const facts={task:"one",counts:{done:2,in_progress:1,blocked:1,pending:0,cancelled:1},
        time:{elapsed:300,execution:100,unknown:200},last:{supervisor:5}};
    h.summary=async(url,options)=>{
        assert.equal(options.headers["X-Autopilot-Console"],"1");
        return {ok:true,json:async()=>facts};
    };
    h.chat.one=[{id:1,sender:"supervisor",content:"Decision",created_at:2,topics:["#44","release"]}];
    const older={id:1,sender:"supervisor",receiver:"user",at:2,text:"Decision",topics:["#44","release"]};
    const feedback={id:6,sender:"inner",receiver:"supervisor",at:5,text:"Verified",topics:["#44"]};
    const unknown={id:4,sender:"user",receiver:"supervisor",at:6,text:"No references",topics:[]};
    const requests=[];
    h.topics=async(url,options)=>{
        requests.push(url);
        assert.equal(options.headers["X-Autopilot-Console"],"1");
        const messages=url.includes("before")?[older]:url.includes("after")?[feedback]:[unknown];
        return {ok:true,json:async()=>({task:"one",messages,more:!url.includes("?"),todos:[],obstacles:[]})};
    };
    await h.tick();await settle();
    assert.match(ids["todo-counts"].text(),/5 local todos · 2 done · 1 in progress · 1 blocked/);
    assert.equal(ids["todo-progress"].max,5);
    assert.match(ids.Supervisor.text(),/Supervisor 1 · running/);
    assert.match(ids.Worker.text(),/last sent unknown/);
    assert.match(ids["phase-time"].text(),/CI wait unknown.*Unknown 3m/);
    ids.draft.value="follow up";
    ids.messages.children[0].querySelector(".topic-tag").onclick();await settle();
    assert.equal(ids.topic.value,"#44");
    assert.deepEqual(requests,["/api/topics/one","/api/topics/one?before=4"]);
    assert.equal(ids.viewport.hidden,true);
    assert.match(ids["topic-list"].text(),/Supervisor → You.*Decision/);
    assert.doesNotMatch(ids["topic-list"].text(),/No references/);
    h.chat.one.push({id:5,sender:"supervisor",content:"Hidden",created_at:8});
    await h.tick();await settle();
    assert.equal(ids.messages.children.length,1);
    assert.equal(ids.activity.hidden,true);
    assert.match(ids["topic-list"].text(),/Worker → Supervisor.*Verified.*Decision/);
    ids["tag-draft"].onclick();ids["tag-draft"].onclick();
    assert.equal(ids.draft.value,"[topic:#44] follow up");
    ids["all-topics"].onclick();await settle();
    assert.equal(ids.viewport.hidden,false);
    assert.equal(ids.messages.children.length,2);
    ids.messages.children[1].querySelector(".topic-tag").onclick();await settle();
    assert.equal(ids.topic.value,"Unassigned");
    assert.match(ids["topic-list"].text(),/No references/);
    assert.equal(ids["tag-draft"].hidden,true);
    ids.sessions.children[1].onclick();await settle();
    assert.equal(ids.topic.value,"");
    assert.equal(ids["topic-list"].children.length,0);
    assert.equal(ids["summary-data"].hidden,true);
    assert.equal(ids.draft.value,"");
    ids.sessions.children[0].onclick();
    assert.equal(ids.draft.value,"[topic:#44] follow up");
});
