// Run with node --test tests/console_frontend.cjs. No browser or npm dependencies.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assets = path.join(__dirname, "../skills/autopilot/assets/console");
const source = ["channels.js", "deletion.js", "console.js"].map(name => fs.readFileSync(path.join(assets, name), "utf8")).join("\n");
const html = fs.readFileSync(path.join(assets, "index.html"), "utf8");

function harness(stored=null,denied=false,tab=null, fresh=false, hash="", tasks=[]) {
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
        querySelectorAll(tag) {
            return this.children.flatMap(n => [...(n.tagName===tag.toUpperCase()?[n]:[]),...n.querySelectorAll(tag)]);
        }
        querySelector(selector) {
            return this.children.find(node => "." + node.className === selector || node.querySelector(selector))
                ?.find(selector) || null;
        }
        find(selector) { return "." + this.className === selector ? this : this.querySelector(selector); }
        prepend(...items) { for (const item of items.reverse()) this.insertBefore(item, this.children[0]); }
        getBoundingClientRect() { return this.bounds || {left:0,right:640,width:640}; }
        get parentNode() { return this.parent; }
        get firstElementChild() { return this.children[0]; }
        replaceChildren(...items) {
            for (const child of this.children) child.parent = null;
            this.children = [];
            this.textContent = "";
            this.append(...items);
        }
        setAttribute(key, value) { this[key] = value; }
        removeAttribute(key) { delete this[key]; }
        getAttribute(key) { return this[key]; }
        focus() { document.activeElement = this; }
        contains(el) { return this === el || this.children.some(child => child.contains(el)); }
        text() { return [this.textContent, ...this.children.map(child => child.text())].join(" "); }
        set innerHTML(value) { throw Error("Task data must use text nodes"); }
    }
    document.createTextNode=text=>Object.assign(new Element("#text"),{textContent:text});
    const ids = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m => [m[1], new Element("div")]));
    ids.briefing.append(ids["decision-list"],ids["brief-tasks"]);
    for (const [,id] of html.matchAll(/<dialog\b[^>]*\bid="([^"]+)"/g)) {
        const dialog = ids[id];
        dialog.open=false;
        dialog.showModal=()=>{ dialog.open=true;dialog.modal=true; };
        dialog.show=()=>{ dialog.open=true;dialog.modal=false; };
        dialog.close=()=>{ dialog.open=false;dialog.onclose?.(); };
    }
    ids["conversation-list"].append(ids.sidebar);
    document.body = new Element("body");
    document.body.style = {setProperty:(k,v) => document.body.style[k]=v};
    document.documentElement = new Element("html");
    document.documentElement.clientWidth = 1200;
    document.createElementNS = (ns,tag) => Object.assign(new Element(tag),{namespaceURI:ns});
    document.createElement = tag => new Element(tag);
    document.getElementById = id => ids[id];
    const media = {matches:true,addEventListener(_,fn) { this.change = fn; }};
    const landscapePhone = {matches:false};
    const listeners = {};
    let readyFonts;
    const fonts = {ready:new Promise(resolve => readyFonts=resolve),
        addEventListener(event,fn) { this[event]=fn; },removeEventListener(event) { delete this[event]; }};
    document.fonts = fonts;
    document.addEventListener=(name,handler)=>{ document["on"+name]=handler; };
    const visual = {width:1200,offsetLeft:0,addEventListener(event,fn) { this[event]=fn; },
        removeEventListener(event) { delete this[event]; }};
    const handlers = new Map();
    const window = {innerWidth:1200,visualViewport:visual,addEventListener(event,fn) {
        if (!handlers.has(event)) handlers.set(event,new Set());
        handlers.get(event).add(fn);
        listeners[event]=(...args)=>handlers.get(event).forEach(handler=>handler(...args));
    },removeEventListener(event,fn) { handlers.get(event)?.delete(fn); }};
    const h = {ids, document, media, landscapePhone, listeners, window, readyFonts, sockets:[], terms:[], writes:[], tasks, system:{}};
    const localStorage = {
        getItem() { if (denied) throw Error(); return stored; },
        setItem(_,value) { if (denied) throw Error(); h.saved=JSON.parse(value); }
    };
    h.chat = {one:[],two:[],"@supervisor":[]};
    h.lists = [];
    h.sent = [];
    h.endpoints=[];
    // Existing conversation tests resume a conversation. A fresh tab opens the briefing.
    const sessionStorage={getItem:key=>tab?.get(key) ?? (!fresh && key==="autopilot.selection" ? '{"briefing":false}' : null),
        setItem:(key,value)=>tab?.set(key,value),removeItem:key=>tab?.delete(key)};
    const fetch = async (url,options) => {
        if (url.startsWith("/api/telegram/files/")) return h.file(url,options);
        if (url === "/api/telegram") return h.telegram ? h.telegram(options) :
            {ok:true,json:async()=>({state:"disconnected"})};
        const direct=url.split("?")[0]==="/api/supervisor/messages";
        if (direct || url.startsWith("/api/messages/") || url.startsWith("/api/preview/")) h.endpoints.push(url);
        if (url.startsWith("/api/deletion/")) return h.deletion(url,options);
        if (url.startsWith("/api/preview/")) return h.preview ? h.preview(url,options) :
            {ok:true,json:async()=>({messages:[],cursor:0})};
        if (url.startsWith("/api/dispatch/")) return h.dispatch ? h.dispatch(url,options) : {ok:false};
        if (url.startsWith("/api/prompt/")) return h.prompt(url,options);
        if (url.startsWith("/api/channel/")) return h.channel(url,options);
        if (url.startsWith("/api/assistant/")) return h.assistant(url,options);
        if (url.startsWith("/api/summary/")) return h.summary ? h.summary(url,options) : {ok:false};
        if (url.startsWith("/api/topics/")) return h.topics(url,options);
        if (url.startsWith("/api/activity/")) return h.activity(url, options);
        if (url.startsWith("/reports/")) return h.report(url, options);
        if (direct || url.startsWith("/api/messages/")) {
            const name = direct ? "@supervisor" : url.split("/").at(-1).split("?")[0];
            assert.equal(options.headers["X-Autopilot-Console"], "1");
            if (options.method === "POST") {
                const body = JSON.parse(options.body);
                h.sent.push([name,body]);
                if (h.sendFails) return {ok:false};
                if (direct && h.directPost) return h.directPost(body);
                const message={id:100+h.sent.length,task_id:name,content:body.content.trim(),sender:"user",receiver:"supervisor",status:"unread",created_at:5};
                h.chat[name].push(message);
                return {ok:true,json:async()=>message};
            }
            if(h.conversation) return h.conversation(url,options);
            return {ok:!h.offline && !h.chatOffline,json:async()=>({messages:h.chat[name],cursor:2})};
        }
        h.lists.push(url);
        if(h.taskList) return h.taskList(url,options);
        const page = typeof h.tasks === "function" ? h.tasks(url) : {tasks:h.tasks};
        return {ok:!h.offline,json:async()=>({supervisor:h.supervisor,...page,system:h.system})};
    };
    window.clearTimeout=()=>{};
    window.setTimeout=fn=>{ h.resetCopy=fn; };
    const navigator={clipboard:{writeText:async text=>{
        if (h.deniedCopy) throw Error();
        h.copied=text;
    }}};
    const location=h.location={hash,pathname:"/",search:""};
    const stack=[{hash,state:null}];
    let cursor=0;
    function jump(delta) {
        if (!stack[cursor+delta]) return;
        const entry=stack[cursor+=delta];
        location.hash=entry.hash;
        window.history.state=entry.state;
        listeners.popstate?.();
        listeners.hashchange?.();
    }
    window.history={
        replaceState(state,_,hash) { stack[cursor]={hash,state}; location.hash=hash; this.state=state; },
        pushState(state,_,hash) { stack.splice(++cursor); this.replaceState(state,_,hash); },
        back:()=>jump(-1),forward:()=>jump(1)
    };
    h.URL = class extends URL {};
    vm.runInNewContext(source,{document,window,URL:h.URL,Blob,navigator,AbortController,location,localStorage,sessionStorage,
        crypto:require("node:crypto"),matchMedia:query=>query.includes("pointer: coarse")?landscapePhone:media,
        fetch,setTimeout(fn) { h.tick=fn; }});
    return h;
}

const firstProject = ids => ids["project-switcher"].firstElementChild;
const openProject = ids => firstProject(ids).querySelector(".project-label").onclick();
const projectTasks = ids => firstProject(ids).querySelector(".project-tasks");
const taskRow = (ids,id) => projectTasks(ids).children.find(row=>row.dataset.task===id);
const one = {id:"one", title:"<sample>",session:"autopilot-one",report:true,liveness:"running"};
const two = {...one,id:"two",title:"Second",session:"autopilot-two"};
const settle = () => new Promise(resolve => setImmediate(resolve));

test("system readings share the heading above each utilization meter", () => {
    for (const [name,reading] of [["cpu","cpu-core-count"],["memory","memory-detail"],["disk","disk-detail"]]) {
        const section=html.split('aria-labelledby="'+name+'-title">')[1].split("</section>")[0];
        const heading=section.split("</header>")[0];
        assert.ok(heading.includes('<header class="metric-heading">'));
        assert.ok(heading.includes('id="'+reading+'" class="metric-context"'));
        assert.equal(section.split('id="'+reading+'"').length,2);
        assert.ok(section.indexOf('id="'+name+'-meter"')>heading.length);
    }
});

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
    assert.equal(row.querySelector(".meter-value").textContent,"12%");assert.equal(ids.cores.children[1].querySelector(".meter-value").textContent,"83%");
    assert.equal(ids.memory.textContent,"25%");assert.equal(ids["memory-detail"].textContent,"1.0 KiB / 4.0 KiB");
    assert.equal(ids.disk.textContent,"50%");assert.equal(ids["disk-detail"].textContent,"512 B free");
    assert.equal(ids["network-rates"].hidden,false);
    assert.equal(ids["network-upload"].textContent,"2.0 KiB/s");
    assert.equal(ids["network-download"].textContent,"350 B/s");
    assert.equal(meter["aria-valuenow"],"12.3");assert.equal(meter.style["--fill"],"12.3%");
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
    projectTasks(ids).children[1].firstElementChild.onclick();assert.equal(requests[1].options.signal.aborted,true);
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

function telegramHarness() {
    const h = harness(), {ids} = h, requests = [], replies = [];
    let clock = null;
    h.window.setTimeout = (fn,delay) => clock = {fn,delay};
    h.window.clearTimeout = handle => { if (handle === clock) clock = null; };
    h.telegram = options => {
        requests.push({...options,body:JSON.parse(options.body)});
        const item = replies.shift();
        return item instanceof Promise ? item : {ok:!item?.error,json:async()=>item};
    };
    const send = () => {
        let prevented = false;
        const result = ids["telegram-pair"].onsubmit({preventDefault(){ prevented = true; }});
        assert.equal(prevented,true);
        return result;
    };
    return {h,ids,requests,replies,send,poll:()=>clock};
}

const pairing = {state:"pairing",username:"My_TestBot",topics:true,
    link:"https://t.me/My_TestBot?start=ABC-123_a",ticket:"temporary-ticket"};
const approval = {state:"confirm",username:pairing.username,owner:12345,account:"<img> @tester",
    ticket:pairing.ticket,topics:true};
const connected = {state:"connected",username:pairing.username,owner:approval.owner,topics:true};

test("Settings has one active desktop section and moves the same controls into a phone page",async()=>{
    const {h,ids,replies}=telegramHarness();
    await settle();
    replies.push(connected,connected);
    await ids["settings-toggle"].onclick();
    assert.equal(h.location.hash,"#settings/appearance");
    ids["tab-appearance"].onkeydown({key:"End",preventDefault(){}});
    assert.equal(h.location.hash,"#settings/channels");
    assert.equal(ids["tab-channels"].tabIndex,0);
    assert.equal(h.document.activeElement,ids["tab-channels"]);
    assert.equal(ids["settings-account"].hidden,true);
    assert.equal(ids["settings-channels"].hidden,false);
    ids.done.onclick();
    assert.equal(ids.settings.open,false);

    h.window.innerWidth=390;h.listeners.resize();
    ids["task-picker-toggle"].onclick();
    await ids["settings-toggle"].onclick();
    assert.equal(ids["task-picker"].open,false);
    assert.equal(ids.settings.open,false);
    assert.equal(ids["mobile-settings"].hidden,false);
    assert.equal(ids["settings-index"].hidden,false);
    assert.equal(h.location.hash,"#settings");
    ids["open-account"].onclick();
    assert.equal(h.location.hash,"#settings/account");
    assert.equal(ids["settings-heading"].textContent,"Telegram account");
    assert.equal(ids.preferences.parentNode,ids["mobile-settings"]);
    ids["settings-back"].onclick();
    assert.equal(ids["settings-index"].hidden,false);
    h.window.history.forward();
    assert.equal(ids["settings-account"].hidden,false);
    h.window.history.back();
    ids["settings-back"].onclick();
    assert.equal(ids["mobile-settings"].hidden,true);
    assert.equal(ids.preferences.parentNode,ids["settings-body"]);
});

test("Resizing Settings preserves the selected section, form values and single account request",async()=>{
    const {h,ids,replies,requests}=telegramHarness();
    await settle();
    replies.push({...connected,projects:["constructor"]});
    await ids["settings-toggle"].onclick();
    ids["tab-channels"].onclick();
    const project=ids["telegram-channel-project"], target=ids["telegram-channel-target"];
    project.value="constructor";
    project.onchange();
    assert.equal(ids["telegram-channel-setup"].hidden,false);
    target.value="@project_news";
    for(const width of [390,900,320,1280]){
        h.window.innerWidth=width;h.listeners.resize();
        assert.equal(ids.settings.open,width>700);
        assert.equal(ids["mobile-settings"].hidden,width>700);
        assert.equal(ids.preferences.parentNode,ids[width>700?"settings-body":"mobile-settings"]);
        assert.equal(h.location.hash,"#settings/channels");
        assert.equal(ids["settings-channels"].hidden,false);
        assert.equal(project.value,"constructor");
        assert.equal(target.value,"@project_news");
    }
    assert.equal(requests.length,1);
});

test("Phone Settings stays above task details through rotation and restores the inspector on Back",async()=>{
    const {h,ids,replies}=telegramHarness();
    await settle();h.tasks=[one];await h.tick();await ids.details.onclick();await settle();
    assert.equal(ids.inspector.open,true);
    replies.push(connected);
    await ids["settings-toggle"].onclick();
    ids["tab-layout"].onclick();
    for(const width of [390,844,390]){
        h.landscapePhone.matches=width===844;
        h.window.innerWidth=width;h.listeners.resize();
        assert.equal(ids.inspector.open,false);
        assert.equal(ids.settings.open,false);
        assert.equal(ids["mobile-settings"].hidden,false);
        assert.equal(ids["settings-layout"].hidden,false);
        assert.equal(h.location.hash,"#settings/layout");
    }
    ids["settings-back"].onclick();
    assert.equal(h.location.hash,"#tasks/one/conversation/overview");
    assert.equal(ids.inspector.open,true);
    assert.equal(ids["mobile-settings"].hidden,true);
});

test("Moving a default channel selects the bound project and preserves media consent",async()=>{
    const {h,ids,replies,requests}=telegramHarness(), part=name=>ids["telegram-channel-"+name];
    const old={chat:-1001234567890,title:"News",version:"old",files:true};
    const data={...connected,projects:["org/app","org/other"]};
    const moved={...data,project_channels:{"org/app":{...old,version:"new"}}};
    await settle();
    replies.push({...data,channel:old},moved,moved,data);
    await ids["settings-toggle"].onclick();
    ids["tab-channels"].onclick();
    part("move").onclick();
    assert.equal(part("mapping").hidden,false);
    part("assignment").value="org/app";
    part("back").onclick();
    assert.equal(part("assignment").value,"");
    part("move").onclick();
    part("assignment").value="org/app";
    await part("mapping").onsubmit({preventDefault(){}});
    assert.deepEqual(requests[1].body,{action:"channel_move",project:"org/app",version:"old"});
    assert.equal(part("project").value,"org/app");
    assert.equal(part("move").hidden,true);
    assert.match(part("result").textContent,/photos and files/);
    assert.match(part("policy").textContent,/this project/);
    ids.done.onclick();
    await ids["settings-toggle"].onclick();
    assert.equal(part("project").value,"org/app");
    await part("disable").onclick();
    assert.deepEqual(requests.at(-1).body,{action:"channel_disable",version:"new"});
    assert.equal(part("active").hidden,true);
    assert.doesNotMatch(JSON.stringify(h.saved||{}),/org\/app|News/);
});

test("Changing project clears the preview and file checkbox, and enable uses only its checked ticket",async()=>{
    const {ids,replies,requests}=telegramHarness(), part=name=>ids["telegram-channel-"+name];
    const data={...connected,projects:["org/app","org/tool"]};
    const preview={chat:-1001234567890,title:"App",project:"org/app",ticket:"app-ticket"};
    await settle();
    replies.push(data,{...data,preview},{...data,preview},
        {...data,project_channels:{"org/app":{...preview,version:"v1",files:false}}});
    await ids["settings-toggle"].onclick();
    const choose=name=>{part("project").value=name;part("project").onchange();};
    const check=()=>{part("target").value="@app";return part("form").onsubmit({preventDefault(){}});};
    choose("org/app");
    await check();
    assert.deepEqual(requests[1].body,{action:"channel_check",project:"org/app",target:"@app"});
    part("files").checked=true;
    choose("org/tool");
    assert.equal(part("preview").hidden,true);
    assert.equal(part("files").checked,false);
    assert.equal(part("info").text(),"");
    choose("org/app");
    await check();
    await part("enable").onclick();
    assert.deepEqual(requests.at(-1).body,{action:"channel_enable",ticket:"app-ticket",files:false});
    assert.match(part("result").textContent,/Text only/);
});

test("Telegram channel setup verifies the destination and requires explicit publication consent",async()=>{
    const {h,ids,requests,replies} = telegramHarness();
    const channel = name => ids["telegram-channel-" + name];
    const target = channel("target"), check = () => channel("form").onsubmit({preventDefault(){}});
    const chat = {title:"<img> updates",username:"test_updates",chat:-1001234567890};
    const verified = {...connected,preview:{...chat,ticket:"one-use"}};
    const active = {...connected,channel:{...chat,version:"v1",files:true,pending:2}};
    // The task conversation also has cancel and error controls.
    const names = Array.from(html.matchAll(/\bid="([^"]+)"/g), m=>m[1]);
    assert.equal(new Set(names).size,names.length);
    await settle();
    replies.push(connected,{error:"Check the channel."},verified,verified,active,active,connected);
    await ids["settings-toggle"].onclick();
    assert.equal(ids["telegram-channel"].hidden,false);
    assert.equal(channel("add").href,"https://t.me/My_TestBot?startchannel&admin=post_messages");
    assert.equal(channel("preview").hidden,true);
    target.value=" @test_updates ";
    await check();
    assert.match(channel("error").textContent,/Check the channel/);
    assert.equal(channel("setup").hidden,false);
    await check();
    assert.equal(channel("preview").hidden,false);
    assert.equal(channel("info").querySelectorAll("bdi")[0].textContent,chat.title);
    assert.match(channel("info").text(),/-1001234567890/);
    assert.equal(channel("files").checked,false);
    channel("files").checked=true;
    channel("cancel").onclick();
    assert.equal(channel("preview").hidden,true);
    assert.equal(h.document.activeElement,target);
    target.value="https://t.me/c/1234567890/4";
    await check();
    assert.equal(channel("files").checked,false);
    channel("files").checked=true;
    await channel("enable").onclick();
    assert.equal(channel("active").hidden,false);
    assert.match(channel("result").textContent,/photos and files.*2 queued/);
    assert.deepEqual(requests.map(r=>r.body.action),["status","channel_check","channel_check","channel_check","channel_enable"]);
    assert.deepEqual(requests[1].body,{action:"channel_check",target:"@test_updates"});
    assert.deepEqual(requests[4].body,{action:"channel_enable",ticket:"one-use",files:true});
    await channel("test").onclick();
    assert.match(channel("result").textContent,/Test post sent/);
    await channel("disable").onclick();
    assert.deepEqual(requests.slice(-2).map(r=>r.body),[
        {action:"channel_test",version:"v1"},{action:"channel_disable",version:"v1"}]);
    assert.equal(channel("active").hidden,true);
    assert.equal(channel("setup").hidden,false);
    assert.equal(ids["telegram-disconnect"].hidden,false);
    ids["show-system"].onchange();
    assert.doesNotMatch(JSON.stringify(h.saved),/test_updates|one-use|1234567890/);
});

test("Telegram channel checks cannot outlive Settings or replace the paired account on error",async()=>{
    const {ids,replies,requests} = telegramHarness();
    const target=ids["telegram-channel-target"], check=()=>ids["telegram-channel-form"].onsubmit({preventDefault(){}});
    const verified={...connected,preview:{chat:-1001234567890,title:"News",ticket:"ticket"}};
    let finish;
    await settle();
    replies.push(connected,new Promise(resolve=>finish=resolve),connected,verified,{error:"Expired ticket"});
    await ids["settings-toggle"].onclick();
    target.value="@news";
    const pending=check();
    await check();
    assert.equal(requests.length,2);
    ids.settings.close();
    await ids["settings-toggle"].onclick();
    finish({ok:true,json:async()=>verified});
    await pending;
    assert.equal(ids["telegram-channel-preview"].hidden,true);
    target.value="@news";
    await check();
    await ids["telegram-channel-enable"].onclick();
    assert.equal(requests.at(-1).body.files,false);
    assert.match(ids["telegram-channel-error"].textContent,/Expired ticket/);
    assert.match(ids["telegram-status"].textContent,/Connected/);
    assert.equal(ids["telegram-channel-setup"].hidden,false);
});

test("Telegram pairs through Settings and requires approval for the specific account",async()=>{
    const {h,ids,requests,replies,send,poll} = telegramHarness();
    assert.match(html,/<input id="telegram-token" type="password" [^>]*autocomplete="off"/);
    assert.match(html,/<a [^>]*id="telegram-link" target="_blank" rel="noreferrer noopener"/);
    assert.match(html,/control Supervisor[^<]*Supervisor replies, RSI proposals and updates for tasks without a project channel/);
    await settle();
    assert.equal(requests.length,0);
    replies.push({state:"disconnected"},pairing,pairing,approval,connected,{state:"disconnected"});
    await ids["settings-toggle"].onclick();
    assert.equal(ids["telegram-pair"].hidden,false);
    ids["telegram-token"].value = "   ";
    await send();
    assert.equal(requests.length,1);
    ids["telegram-token"].value = "  private-credential  ";
    const started = send();
    assert.equal(ids["telegram-token"].value,"");
    assert.equal(ids["telegram-continue"].disabled,true);
    await started;
    assert.equal(h.document.activeElement,ids["telegram-link"]);
    assert.equal(ids["telegram-link"].href,pairing.link);
    assert.equal(ids["telegram-confirm"].hidden,true);
    assert.equal(poll().delay,2500);
    await poll().fn();
    assert.equal(ids["telegram-confirm"].hidden,true);
    await poll().fn();
    assert.equal(poll(),null);
    assert.equal(ids["telegram-link"].href,undefined);
    assert.equal(ids["telegram-confirm"].hidden,false);
    assert.equal(ids["telegram-access"].hidden,false);
    assert.match(ids["telegram-status"].text(),/<img> @tester .*12345.*My_TestBot/);
    assert.equal(ids["telegram-status"].querySelectorAll("bdi")[0].textContent,approval.account);
    assert.match(ids["telegram-routing"].textContent,/own topic/);
    assert.match(ids["telegram-routing"].textContent,/photos and files up to 20 MB/);
    assert.equal(h.document.activeElement,ids["telegram-status"]);
    await ids["telegram-confirm"].onclick();
    assert.equal(ids["telegram-disconnect"].hidden,false);
    assert.equal(ids["telegram-start"].hidden,true);
    assert.match(ids["telegram-status"].textContent,/Connected.*12345/);
    ids["show-system"].onchange();
    assert.doesNotMatch(JSON.stringify(h.saved),/private-credential|temporary-ticket|t\.me/);
    await ids["telegram-disconnect"].onclick();
    assert.equal(ids["telegram-pair"].hidden,false);
    ids.done.onclick();
    assert.deepEqual(requests.map(r=>r.body),[{action:"status"},{action:"pair",token:"private-credential"},
        {action:"poll",ticket:pairing.ticket},{action:"poll",ticket:pairing.ticket},
        {action:"confirm",ticket:pairing.ticket},{action:"disconnect"}]);
    for (const request of requests) {
        assert.equal(request.method,"POST");
        assert.equal(request.mode,"same-origin");
        assert.equal(request.redirect,"error");
        assert.equal(request.cache,"no-store");
        assert.equal(request.headers["X-Autopilot-Console"],"1");
        assert.equal(request.headers["Content-Type"],"application/json");
    }
});

test("Telegram cancels on close, clears draft tokens and never restores a stale pairing",async()=>{
    for (const phase of ["token","pair","pairing","poll","confirm","cancel","pagehide"]) {
        const {h,ids,requests,replies,send,poll} = telegramHarness();
        let finish;
        const deferred = new Promise(resolve=>finish=value=>resolve({ok:true,json:async()=>value}));
        replies.push({state:"disconnected"},phase==="pair"?deferred:pairing);
        await ids["settings-toggle"].onclick();
        ids["telegram-token"].value = "secret";
        let operation;
        if (phase!=="token") {
            operation = send();
            if (phase!=="pair") await operation;
            if (phase==="poll" || phase==="confirm") {
                replies.push(phase==="poll"?deferred:approval);
                operation = poll().fn();
                if (phase==="confirm") await operation;
            }
        }
        replies.push({state:"disconnected"});
        if (phase==="cancel") await ids["telegram-cancel"].onclick();
        if (phase==="pagehide") h.listeners.pagehide();
        else ids.settings.close();
        assert.equal(ids["telegram-token"].value,"");
        assert.equal(poll(),null);
        assert.equal(ids["telegram-link"].href,undefined);
        if (phase==="poll" || phase==="pair") {
            replies.unshift({state:"disconnected"});
            await ids["settings-toggle"].onclick();
            finish(phase==="poll"?approval:pairing);
            await operation;
            assert.equal(ids["telegram-pair"].hidden,false);
            assert.equal(ids["telegram-confirm"].hidden,true);
        }
        const cancels = requests.filter(r=>r.body.action==="cancel");
        assert.equal(cancels.length,phase==="token"?0:1,phase);
        if (cancels.length) assert.equal(cancels[0].body.ticket,pairing.ticket);
    }
});

test("Telegram rejects untrusted links and renders safe API failures as plain text",async()=>{
    const {h,ids,replies,send,poll} = telegramHarness();
    replies.push({state:"disconnected"},{error:"Invalid <Secret>"});
    await ids["settings-toggle"].onclick();
    ids["telegram-token"].value = "secret";
    await send();
    assert.equal(ids["telegram-error"].textContent,"Invalid <Secret>");
    assert.equal(h.document.activeElement,ids["telegram-token"]);
    for (const link of ["javascript:alert(1)","https://t.me.evil.test/My_TestBot?start=a",
        "https://t.me/OtherBot?start=a",pairing.link+"&redirect=true"]) {
        replies.push({...pairing,link},{state:"disconnected"});
        ids["telegram-token"].value = "secret";
        await send();
        assert.equal(ids["telegram-link"].href,undefined);
        assert.equal(poll(),null);
        assert.match(ids["telegram-error"].textContent,/Invalid Telegram/);
    }
});

test("Telegram ignores queued polls after closing and never accepts a mismatched ticket",async()=>{
    const {ids,requests,replies,send,poll} = telegramHarness();
    replies.push({state:"disconnected"},pairing,{...approval,ticket:"other-ticket"},{state:"disconnected"});
    await ids["settings-toggle"].onclick();
    ids["telegram-token"].value = "secret";
    await send();
    const queued = poll();
    await queued.fn();
    assert.equal(ids["telegram-confirm"].hidden,true);
    assert.equal(ids["telegram-retry"].hidden,false);
    assert.deepEqual(requests.at(-1).body,{action:"cancel",ticket:pairing.ticket});
    ids["settings-close"].onclick();
    await queued.fn();
    assert.equal(requests.length,4);
});

test("Telegram status can be retried and a stopped bridge can be restarted",async()=>{
    for (const state of ["error","stopped"]) {
        const {ids,requests,replies} = telegramHarness();
        replies.push(Promise.reject(Error("private network details")),
            {...connected,state,topics:false,detail:"Check bot access."},connected);
        await ids["settings-toggle"].onclick();
        assert.equal(ids["telegram-retry"].hidden,false);
        assert.doesNotMatch(ids["telegram-error"].textContent,/private/);
        await ids["telegram-retry"].onclick();
        assert.equal(ids["telegram-start"].hidden,false);
        assert.equal(ids["telegram-disconnect"].hidden,false);
        assert.match(ids["telegram-routing"].textContent,/Reply to a task update/);
        assert.equal(ids["telegram-error"].textContent,"Check bot access.");
        await ids["telegram-start"].onclick();
        assert.equal(ids["telegram-start"].hidden,true);
        assert.equal(ids["telegram-error"].textContent,"");
        assert.deepEqual(requests.map(r=>r.body.action),["status","status","start"]);
    }
});

test("settings and rail controls share saved preferences independently of the task",async()=>{
    const h=harness(), {ids}=h;
    await settle();h.tasks=[one,two];await h.tick();
    ids["settings-toggle"].onclick();
    assert.equal(ids.settings.modal,true);
    ids["show-sidebar"].checked=false;ids["show-sidebar"].onchange();
    assert.equal(h.saved.collapsed,true);
    assert.equal(h.document.body.style["--sidebar-width"],"52px");
    ids["show-system"].checked=false;ids["show-system"].onchange();
    assert.equal(ids["system-panel"].hidden,true);
    assert.equal(ids["system-toggle"]["aria-expanded"],"false");
    ids.done.onclick();
    assert.equal(ids.settings.open,false);
    const copy=harness(JSON.stringify(h.saved));
    assert.equal(copy.ids["show-system"].checked,false);
    assert.equal(copy.ids["show-sidebar"].checked,false);
    ids.toggle.onclick();
    ids["system-toggle"].onclick();
    assert.equal(ids["show-system"].checked,true);
    assert.equal(ids["system-panel"].hidden,false);
    assert.equal(ids["show-sidebar"].checked,true);
    ids.search.value="sec";ids.search.oninput();await h.tick();
    assert.equal(projectTasks(ids).children[0].hidden,true);
    assert.equal(projectTasks(ids).children[1].hidden,false);
    assert.equal(projectTasks(ids).children[0].firstElementChild["aria-current"],"true");
});

test("independent keyboard resizing, responsive details, focus and draft recovery",async()=>{
    const h=harness(),{ids}=h, style=h.document.body.style;
    await settle();h.tasks=[one,two];await h.tick();
    h.window.innerWidth=1440;h.listeners.resize();
    ids.divider.onkeydown({key:"End",preventDefault(){}});
    assert.equal(style["--sidebar-width"],"400px");
    ids.draft.value="here";ids.draft.oninput();
    await ids.details.onclick();
    assert.equal(ids.inspector.modal,false);
    ids["inspector-divider"].onkeydown({key:"ArrowLeft",preventDefault(){}});
    assert.equal(style["--details-width"],"362px");
    assert.equal(h.saved.width,400);
    h.window.innerWidth=390;h.listeners.resize();
    assert.equal(ids.inspector.modal,true);
    assert.equal(style["--details-width"],"0px");
    ids.inspector.oncancel({preventDefault(){}});
    assert.equal(h.document.activeElement,ids.details);
    assert.equal(ids.draft.value,"here");
    assert.equal(ids.sidebar.parent,ids["task-picker"]);
    ids["task-picker-toggle"].onclick();
    projectTasks(ids).children[1].firstElementChild.onclick();
    assert.equal(ids["task-picker"].open,false);
    assert.equal(h.document.title,two.title + " · Autopilot");
    h.window.innerWidth=1440;h.listeners.resize();
    assert.equal(ids.sidebar.parent,ids["conversation-list"]);
    ids.details.onclick();
    assert.equal(style["--details-width"],"346px","the second task keeps its own width");
    h.listeners.keydown({key:"Escape"});
    assert.equal(ids.inspector.open,false);
    assert.equal(style["--sidebar-width"],"400px");
});

test("the README carries the console brand and Supervisor has its own shared mark",()=>{
    const logo = fs.readFileSync(path.join(__dirname,"../.github/autopilot.svg"),"utf8");
    const brand = html.match(/<symbol id="i-autopilot"[^>]*><path [^>]*d="([^"]+)"/)[1];
    assert.ok(logo.includes('d="' + brand + '"'));
    assert.match(html,/class="app-brand">\s*<svg[^>]*><use href="#i-autopilot"/);
    assert.match(html,/id="task-picker-title"><svg[^>]*><use href="#i-autopilot"\/><\/svg>Autopilot/);
    assert.match(html,/<symbol id="i-supervisor"/);
    assert.match(html,/class="chat-beacon"[^>]*>\s*<svg[^>]*><use href="#i-supervisor"/);
    assert.doesNotMatch(html, /id="(open-map|channels-link|project-title)"/);
    assert.match(html, /<h1 id="workspace-title" hidden>Briefing<\/h1>/);
});

function composerKey(ids, prefix="") {
    const draft=ids[prefix+"draft"], form=ids[prefix+"compose"];
    draft.form=form;
    form.requestSubmit=submitter=>{
        assert.equal(submitter,ids[prefix+"send"]);
        form.onsubmit({preventDefault(){}});
    };
    return (props={})=>{
        let prevented=false;
        draft.onkeydown({key:"Enter",preventDefault(){prevented=true;},...props});
        return prevented;
    };
}

test("keyboard send preserves newlines and IME confirmation and submits each draft once",async()=>{
    const h=harness(),{ids}=h;await settle();
    h.tasks=[one];await h.tick();await settle();
    const key=composerKey(ids);
    ids.draft.value=" \n ";key();
    ids.draft.value="第一行\n第二行";ids.draft.oninput();ids.priority.value="high";
    for(const props of [{key:"a"},{shiftKey:true},{altKey:true},{metaKey:true,shiftKey:true},
        {isComposing:true},{keyCode:229},{defaultPrevented:true}]) assert.equal(key(props),false);
    assert.equal(key({repeat:true}),true);
    assert.deepEqual(h.sent,[]);
    assert.equal(key(),true);
    assert.equal(ids.send.disabled,true);
    ids.draft.value="next";ids.draft.oninput();key();
    await settle();
    assert.deepEqual(h.sent,[["one",{content:"第一行\n第二行",priority:"high"}]]);
    assert.equal(ids.draft.value,"next");
    h.sendFails=true;key({ctrlKey:true});await settle();
    assert.equal(ids.draft.value,"next");
    h.sendFails=false;key({metaKey:true});await settle();
    assert.equal(h.sent.length,3);assert.equal(ids.draft.value,"");
});

test("Enter respects supervisor availability and the explicit project join boundary",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.supervisor={state:"legacy"};h.tasks=roomTasks;await h.tick();
    ids["supervisor-link"].onclick();await settle();
    const key=composerKey(ids);
    ids.draft.value="Question";ids.draft.oninput();key();await settle();
    assert.deepEqual(h.sent,[]);assert.equal(ids.draft.value,"Question");
    h.supervisor={state:"running"};await h.tick();await settle();
    key();await settle();
    assert.equal(h.sent[0][0],"@supervisor");assert.ok(h.sent[0][1].request);
    const posts=[];
    h.channel=async(url,options)=>{
        if(options.method!=="POST")return channelPage("one");
        posts.push([url,JSON.parse(options.body)]);
        return response({task:"one",...channelNote(7,"Shared","user")});
    };
    await openProject(ids);await settle();
    const shared=composerKey(ids,"channel-");
    ids["channel-draft"].value="Shared";shared();
    ids["channel-join"].onclick();
    assert.equal(shared({shiftKey:true}),false);
    assert.equal(shared({isComposing:true}),false);
    assert.deepEqual(posts,[]);
    shared();await settle();
    assert.deepEqual(posts,[["/api/channel/one",{content:"Shared"}]]);
    assert.equal(h.sent.length,1);
});

test("conversation sends through the supervisor only and renders live messages as text",async () => {
    const h=harness(), {ids}=h;
    await settle();
    assert.equal(ids.empty.textContent,"No open conversations");
    h.tasks=[one,{...two, unread:1}];
    h.chat.one=[{id:1,content:"<b>safe text</b>",sender:"supervisor",status:"read",created_at:3}];
    await h.tick(); await settle();
    assert.equal(ids.messages.firstElementChild.firstElementChild.firstElementChild.href,"#i-supervisor");
    assert.equal(ids.messages.children[0].children[2].text().trim(),"<b>safe text</b>");
    assert.equal(ids.messages.children[0].querySelector(".receipt")["aria-label"],"Read");
    assert.match(projectTasks(ids).children[1].firstElementChild.title,/1 unread/);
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
    projectTasks(ids).children[1].firstElementChild.onclick();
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
    assert.equal(projectTasks(ids).children.length,21);
    assert.match(projectTasks(ids).children[0].firstElementChild.title,/Old reply.*Closed.*1 unread/);
    assert.equal(projectTasks(ids).children[0].firstElementChild.children[1].hidden,true);
    assert.match(projectTasks(ids).children[0].firstElementChild["aria-label"],/Closed/);
    assert.equal(more.hidden,false);
    await more.onclick();
    assert.equal(h.lists.at(-1),"/api/tasks?closed=40");
    assert.equal(projectTasks(ids).children.length,41);
    assert.equal(more.hidden,false);
    await h.tick();await settle();
    assert.equal(h.lists.at(-1),"/api/tasks?closed=40","a later poll keeps the pages already shown");
    await more.onclick();
    assert.equal(h.lists.at(-1),"/api/tasks?closed=60");
    assert.equal(projectTasks(ids).children.length,46);
    assert.equal(more.hidden,true);
    const last=projectTasks(ids).children.at(-1).firstElementChild;
    last.onclick();await settle();
    assert.equal(h.document.title,"Closed 44 · Autopilot");
    assert.equal(last["aria-current"],"true");
    assert.equal(ids["compose-fields"].hidden,true);
    projectTasks(ids).children[0].firstElementChild.onclick();await settle();
    assert.equal(h.document.title,"Old reply · Autopilot");
    assert.equal(ids.messages.children[0].children[2].text().trim(),"the reply");
    h.offline=true;
    await more.onclick();
    assert.equal(projectTasks(ids).children.length,46,"a failed request leaves the list as it was");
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
    assert.equal(ids["theme-light"].checked,true);
    ids["settings-toggle"].onclick();
    ids["theme-system"].checked=true; ids["theme-system"].onchange();
    assert.equal(h.document.documentElement.dataset.theme,"dark");
    h.media.matches=false;h.media.change();
    assert.equal(h.document.documentElement.dataset.theme,"light");
    assert.equal(h.document.title,one.title + " · Autopilot");
});

test("activity is opt-in, read-only, paged and discarded on task changes", async () => {
    const h=harness(), {ids}=h, panel=ids.inspector, list=ids["activity-list"], calls=[];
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
    await ids["show-activity"].onclick();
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
    ids["close-details"].onclick();
    const count=calls.length;
    await h.tick();assert.equal(calls.length,count);
    h.activity=async()=>({ok:false});
    await ids["show-activity"].onclick();
    assert.match(ids["activity-status"].text(),/unavailable/);
    let finish;
    h.activity=()=>new Promise(resolve=>finish=resolve);
    const pending=ids["show-activity"].onclick();
    projectTasks(ids).children[1].firstElementChild.onclick();
    assert.equal(panel.open,false);
    finish({ok:true,json:async()=>frame});await pending;
    assert.equal(list.children.length,0);
    assert.equal(ids["activity-task"].textContent,"");
});

test("a task stays in its project from ending to closure, with decisions ahead of unread replies",async()=>{
    assert.doesNotMatch(html,/id="active-group"|id="other-group"|aria-label="Task history"/);
    const h=harness(),{ids}=h;await settle();
    const ended={...two,liveness:"ended",unread:3,decisions:1};
    h.tasks=[one,ended];await h.tick();
    const list=projectTasks(ids), count=firstProject(ids).querySelector(".project-count");
    assert.equal(count.title,"Needs you · 1");
    assert.equal(list.children.length,2);
    const row=list.firstElementChild;
    assert.equal(row.dataset.task,"two");
    firstProject(ids).querySelector(".project-caret").onclick();
    row.firstElementChild.onclick();await settle();
    h.tasks=[{...ended,status:"closed",liveness:"closed"},one];await h.tick();
    assert.equal(count.title,"2 tasks");
    assert.equal(list.children.length,2);
    assert.equal(list.children[1],row);
    assert.equal(list.hidden,false);
    assert.equal(row.firstElementChild["aria-current"],"true");
    assert.equal(row.dataset.closed,"true");
    assert.match(row.firstElementChild.title,/Closed.*3 unread/);
    assert.equal(row.children[1].hidden,false);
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
    assert.match(ids["todo-counts"].text(),/Done 2.*In progress 1.*Blocked 1/);
    assert.equal(ids["done-count"].textContent,"2/4");
    assert.equal(ids["task-meter"]["aria-valuetext"],"2 of 4 done");
    assert.equal(ids["task-meter"]["aria-valuenow"],"50");
    assert.equal(ids["blocked-count"].textContent,"1 blocked");
    assert.equal(ids.elapsed.textContent,"5m elapsed");
    assert.deepEqual(ids["phase-time"].querySelectorAll("dt").map(el=>el.textContent),["Execution","Unattributed"]);
    assert.deepEqual(ids["phase-time"].querySelectorAll("dd").map(el=>el.textContent),["1m","3m"]);
    ids.draft.value="follow up";
    ids.messages.children[0].querySelector(".topic-tag").onclick();await settle();
    assert.equal(ids.topic.value,"#44");
    assert.equal(ids["changes-heading"].hidden,true);
    assert.equal(ids["all-topics"].hidden,false);
    assert.deepEqual(requests,["/api/topics/one","/api/topics/one?before=4"]);
    assert.equal(ids.viewport.hidden,false);
    assert.equal(ids.inspector.open,true);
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
    assert.equal(ids["changes-heading"].hidden,false);
    assert.equal(ids["all-topics"].hidden,true);
    assert.equal(ids.viewport.hidden,false);
    ids["close-details"].onclick();await h.tick();
    assert.equal(ids.messages.children.length,2);
    assert.equal(ids.messages.children[1].querySelector(".topic-tag"),null);
    assert.doesNotMatch(ids.messages.text(),/Unassigned|No topic/);
    ids.details.onclick();await settle();
    ids["show-activity"].onclick();await settle();
    const noTopic=ids.topic.children.find(option=>option.textContent==="No topic");
    assert.ok(noTopic);
    ids.topic.value=noTopic.value;
    ids.topic.onchange();await settle();
    assert.equal(ids.topic.value,"Unassigned");
    assert.match(ids["topic-list"].text(),/No references/);
    assert.equal(ids["tag-draft"].hidden,true);
    projectTasks(ids).children[1].firstElementChild.onclick();await settle();
    assert.equal(ids.topic.value,"");
    assert.equal(ids["topic-list"].children.length,0);
    assert.equal(ids["summary-data"].hidden,true);
    assert.equal(ids.draft.value,"");
    projectTasks(ids).children[0].firstElementChild.onclick();
    assert.equal(ids.draft.value,"[topic:#44] follow up");
});

test("local completion is never a saturation warning and disappears on missing evidence",async()=>{
    const h=harness(),{ids}=h;await settle();
    const facts={task:"one",counts:{done:12,pending:0,blocked:0,in_progress:0,cancelled:0},last:{},time:{elapsed:60}};
    h.tasks=[one];h.summary=async()=>({ok:true,json:async()=>facts});
    h.system={memory:{used:96,total:100}};
    await h.tick();await settle();
    assert.equal(ids["memory-meter"].dataset.level,"high");
    assert.equal(ids["task-meter"].dataset.level,"normal");
    assert.equal(ids["done-count"].textContent,"12/12");
    assert.equal(ids["phase-time"].children.length,0);
    assert.equal(ids["blocked-count"].textContent,"");
    facts.counts.in_progress=facts.ongoing=1;
    await h.tick();await settle();
    assert.equal(ids["completion-counts"].textContent,"12 done · 1 ongoing");
    assert.equal(ids["task-meter"].hidden,true);
    facts.counts.pending=1;
    await h.tick();await settle();
    assert.equal(ids["task-meter"].hidden,false);
    assert.equal(ids["completion-counts"].textContent,"");
    facts.counts.in_progress=facts.counts.pending=facts.ongoing=0;
    facts.counts.cancelled=1;
    await h.tick();await settle();
    assert.equal(ids["completion-counts"].textContent,"12 done · 1 cancelled");
    assert.equal(ids["task-meter"].hidden,true);
    assert.equal(ids["done-count"].textContent,"");
    facts.counts.cancelled=facts.counts.done=0;
    await h.tick();await settle();
    assert.equal(ids.progress.hidden,true);
    assert.equal(ids["task-meter"].hidden,true);
    assert.equal(ids["todo-total"].textContent,"None recorded");
    h.summary=async()=>({ok:false});
    await h.tick();await settle();
    assert.equal(ids["quick-status"].textContent,"");
    assert.equal(ids["summary-data"].hidden,true);
});

test("dialogs leave incoming replies pending until the user returns",async()=>{
    const h=harness(),{ids}=h;await settle();
    h.tasks=[one];await h.tick();await settle();
    ids["settings-toggle"].onclick();
    h.chat.one.push({id:1,content:"Reply",sender:"supervisor",status:"unread",created_at:7});
    await h.tick();assert.equal(ids.messages.children.length,0);
    ids["settings-close"].onclick();
    ids.details.onclick();
    await h.tick();assert.equal(ids.messages.children.length,0);
    ids["close-details"].onclick();await h.tick();
    assert.equal(ids.messages.children.length,1);
});

test("only default details width is capped, manual sizing reserves a readable thread",async()=>{
    const h=harness(),{ids}=h,style=h.document.body.style,bar=ids["inspector-divider"];
    await settle();h.tasks=[one];await h.tick();
    const resize=width=>{h.window.innerWidth=width;h.listeners.resize();};
    resize(3840);ids.details.onclick();
    assert.equal(style["--details-width"],"620px");
    resize(2560);
    assert.equal(style["--details-width"],"614px");
    assert.equal(bar["aria-valuemax"],"1744");
    bar.hasPointerCapture=()=>true;
    bar.onpointermove({pointerId:1,clientX:1360});
    bar.onlostpointercapture();
    assert.equal(h.saved["detailsWidth.one"],1200);
    assert.equal(style["--details-width"],"1200px");
    resize(1100);
    assert.equal(style["--details-width"],"378px");
    resize(800);
    assert.equal(ids.inspector.modal,true);
    assert.equal(style["--details-width"],"0px");
    resize(2560);
    assert.equal(style["--details-width"],"1200px");
    bar.onkeydown({key:"End",preventDefault(){}});
    assert.equal(style["--details-width"],"1744px");
    ids.toggle.onclick();
    assert.equal(bar["aria-valuemax"],"2002");
    bar.onkeydown({key:"Home",preventDefault(){}});
    assert.equal(style["--details-width"],"328px");
});

test("sidebar toggle sits on the divider side, clear of the brand, and details follows the tabs",()=>{
    const toolbar=html.slice(html.indexOf('<header class="toolbar">'),html.indexOf('</header>'));
    assert.deepEqual([...toolbar.matchAll(/<button id="([^"]+)"/g)].map(match=>match[1]),
        ["toggle","rsi-status","task-picker-toggle","conversation-tab","report-tab","details"]);
    assert.match(toolbar,/<div class="app-brand">\s*<svg[^>]*>.*<\/svg><span>Autopilot<\/span>\s*<\/div>\s*<button id="toggle"/);
    assert.equal([...html.matchAll(/id="toggle"/g)].length,1);
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.match(toolbar,/id="toggle"[^>]*>.*href="#i-sidebar"/);
    assert.match(css,/\.app-brand,#toggle \{grid-area:1 \/ 1\}/);
    assert.doesNotMatch(css,/#toggle\s*\{[^}]*position:absolute/);
    assert.doesNotMatch(css,/\.app-brand[^{}]*svg[^{]*\{[^}]*display:none/);
});

test("collapsed desktop navigation keeps the mark and the phone menu is independent",async()=>{
    const h=harness(JSON.stringify({collapsed:true})), {ids}=h;
    await settle();
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.match(css,/body\[data-collapsed=true\] \.app-brand > span\s*\{[^}]*clip-path/);
    assert.equal(ids.toggle["aria-expanded"],"false");
    ids.toggle.onclick();
    assert.equal(ids.toggle["aria-expanded"],"true");
    ids.toggle.onclick();
    assert.equal(ids.toggle["aria-label"],"Expand navigation sidebar");
    assert.doesNotMatch(css,/\.app-brand\s*\{[^}]*display:none/);
    for (const width of [700,320]) {
        h.window.innerWidth=width;
        h.listeners.resize();
        assert.equal(ids["task-picker-toggle"].hidden,false);
        ids["task-picker-toggle"].onclick();
        assert.equal(ids.sidebar.parent,ids["task-picker"]);
        h.window.innerWidth=701;
        h.listeners.resize();
        assert.equal(ids["task-picker"].open,false);
        assert.equal(ids["task-picker-toggle"].hidden,true);
        assert.equal(ids.sidebar.parent,ids["conversation-list"]);
        assert.equal(h.document.body.dataset.collapsed,"true");
    }
});

// The DOM stub does not fire the native details toggle event.
function disclose(group,open=true) {
    group.open=open;
    group.ontoggle();
}

test("dispatch separates the selected plan, issue snapshot and multi-topic evidence",async()=>{
    const h=harness(),{ids}=h;await settle();
    h.tasks=[{...one,status:"open"},{...two,status:"open"}];
    const plan={task:"one",todos:[
        {id:1,status:"blocked",text:"[needs-user] [owner:worker] #42 change",topics:["#42"],at:10},
        {id:2,status:"in_progress",text:"Monitor #99 CI",topics:["#99"],at:20},
        {id:3,status:"pending",text:"[next] [depends:todo-1] Publish",topics:[],at:30}],
        queue:{repo:"org/name",issues:{"42":"API","67":"Release"},at:4},blocks:[],phase:null,pr:null};
    h.dispatch=async(url,options)=>{
        assert.equal(url,"/api/dispatch/one");
        assert.equal(options.headers["X-Autopilot-Console"],"1");
        return {ok:true,json:async()=>plan};
    };
    h.topics=async url=>({ok:true,json:async()=>({task:"one",more:!url.includes("?"),messages:url.includes("before")?
        [{id:1,at:4,sender:"supervisor",receiver:"user",topics:["#42"],text:"Approve?"}]:
        [{id:3,at:8,sender:"inner",receiver:"supervisor",topics:["#42","#99"],text:"[verification] <img>"},
         {id:2,at:7,sender:"inner",receiver:"supervisor",topics:[],text:"Other work"}]})});
    await h.tick();await ids.details.onclick();
    assert.equal(ids["task-scope"],undefined);
    assert.equal(ids["detail-name"].textContent,one.title);
    assert.equal(ids["fallback-plan"].hidden,true);
    assert.doesNotMatch(ids.coverage.text(),/monitoring|queued/i);
    assert.equal(ids.issues.hidden,false);
    assert.equal(ids["issues-count"].textContent,"2");
    assert.equal(ids["issues-list"].children.length,0);
    assert.equal(ids.past.hidden,true);
    assert.match(ids.schedule.text(),/Next · Publish.*#3 needs #1/);
    const work=ids["work-list"];
    assert.match(work.text(),/Needs you.*Owner · worker.*Approve.*Trace #42/s);
    assert.match(work.text(),/Monitor #99 CI.*Publish/s);
    assert.doesNotMatch(work.text(),/Monitoring|In progress|Todo #|todo-2/i);
    const monitor=work.children[1];
    assert.equal(monitor.dataset.state,"In progress");
    assert.equal(monitor.children[0].querySelector(".work-meta"),null);
    assert.equal(monitor.querySelector(".topic-tag").textContent,"Trace Task #2");
    assert.equal(work.children.length,3);
    assert.equal(work.querySelector(".work-group"),null);
    assert.doesNotMatch(work.children[0].children[0].text(),/<img>/);
    assert.doesNotMatch(work.text(),/Waiting for CI/);
    work.children[0].open=true;
    disclose(ids.issues);
    assert.equal(ids["issues-list"].children.length,2);
    assert.match(ids["issues-list"].text(),/Release/);
    assert.match(ids["issue-source"].text(),/org\/name/);
    assert.doesNotMatch(work.text(),/Release|\[needs-user\]|\[owner:|\[next\]|\[depends:/);
    assert.equal(ids.subjects,undefined);
    assert.match(ids.topic.text(),/Filter by topic.*#42.*#99.*No topic/);
    assert.doesNotMatch(work.text(),/Other work|<img>|Last report/);
    disclose(ids.issues,false);
    assert.equal(work.children[0].open,true);
    projectTasks(ids).children[1].firstElementChild.onclick();await settle();
    assert.equal(ids.dispatch.hidden,true);assert.equal(work.children.length,0);
});

test("messages and Activity omit missing topics without inheriting the surrounding PR",async()=>{
    const h=harness(),{ids}=h;await settle();
    h.tasks=[{...one,projects:["org/graphite"]}];
    const notes=[
        {sender:"user",content:"Check #302",topics:["#302"]},
        {sender:"user",content:"Is a worker following up?",topics:[]},
        {sender:"supervisor",content:"[topic:#302] Yes",topics:["#302"]},
        {sender:"user",content:"How will you avoid this?"},
        {sender:"supervisor",content:"I will review it.",topics:[]}
    ].map((note,i)=>({...note,id:i+1,created_at:i+1,status:"read"}));
    h.chat.one=notes;
    h.activity=async()=>response({task:"one",more:false,todos:[],obstacles:[],messages:[
        {id:6,sender:"inner",receiver:"supervisor",at:6,text:"Working",topics:[]},
        {id:7,sender:"supervisor",receiver:"inner",at:7,text:"Verified",topics:["#302"]}]});
    await h.tick();await settle();
    const badges=container=>container.querySelectorAll("button").filter(x=>x.className==="topic-tag").map(x=>x.textContent);
    assert.deepEqual(badges(ids.messages),["#302","#302"]);
    for(const i of [1,3,4])assert.equal(ids.messages.children[i].querySelector(".topic-tag"),null);
    ids.details.onclick();await settle();
    ids["show-activity"].onclick();await settle();
    assert.deepEqual(badges(ids["activity-list"]),["#302"]);
    assert.equal(ids.topic.children.filter(item=>item.textContent==="No topic").length,1);
    assert.doesNotMatch(ids["activity-list"].text(),/Unassigned|No topic/);
});

const liveReply = id => ({id,sender:"supervisor",content:"Reply "+id,status:"read",created_at:id});

test("the docked overview and activity follow revisions without advancing the inbox cursor",async()=>{
    const h=harness(),{ids}=h;await settle();
    h.tasks=[one];
    h.conversation=async()=>response({messages:[liveReply(1)],cursor:14});
    h.dispatch=async()=>response({task:"one",todos:[],blocks:[]});
    h.topics=async()=>response({task:"one",messages:[],more:false});
    h.activity=async()=>response({task:"one",messages:[],more:false});
    await h.tick();await settle();
    const paths=h.endpoints.length;
    const second={...liveReply(2),status:"unread"},third={...liveReply(3),status:"unread"};
    h.preview=async url=>url.endsWith("after=14")?response({messages:[second],cursor:25}):
        url.endsWith("after=25")?response({messages:[third],cursor:42}):response({messages:[],cursor:42});
    ids.details.onclick();await h.tick();await settle();
    assert.equal(ids.messages.children.length,2);
    ids["show-activity"].onclick();await h.tick();await settle();
    await h.tick();await settle();
    assert.deepEqual(h.endpoints.slice(paths),["/api/preview/one?after=14","/api/preview/one?after=25",
        "/api/preview/one?after=42"]);
    const rows=ids.messages.children;
    assert.match(ids.messages.text(),/Reply 1.*Reply 2.*Reply 3/);
    assert.equal(rows[1].querySelector(".receipt")["aria-label"],"Unread");
    const beforeClose=h.endpoints.length;
    h.conversation=async()=>response({messages:[liveReply(2),liveReply(3),liveReply(4)],cursor:50});
    ids["close-details"].onclick();await h.tick();await settle();
    assert.equal(h.endpoints[beforeClose],"/api/messages/one?after=14");
    assert.equal(ids.messages.children.length,4);
    assert.equal(rows[1].querySelector(".receipt")["aria-label"],"Read");
    assert.match(ids.messages.text(),/Reply 3.*Reply 4/);
});

test("a restored nonempty preview catches up over a page then acknowledges the exact displayed history",async()=>{
    const tab=new Map([["autopilot.selection",JSON.stringify({id:"one"})],
        ["autopilot.desk.one",JSON.stringify({section:"overview"})]]);
    const h=harness(null,false,tab),{ids}=h;await settle();
    h.tasks=[one];
    const responses=(url,status)=>{
        const [first,count,cursor]=url.endsWith("after=99")?[3,50,175]:
            url.endsWith("after=175")?[53,1,190]:[1,2,status==="read"?200:99];
        const messages=Array.from({length:count},(_,i)=>({...liveReply(first+i),status}));
        return response({messages,cursor});
    };
    h.preview=url=>responses(url,"unread");
    h.conversation=url=>responses(url,"read");
    await h.tick();await settle();
    assert.equal(ids.messages.children.length,2);
    await h.tick();await settle();
    assert.deepEqual(h.endpoints,["/api/preview/one","/api/preview/one?after=99","/api/preview/one?after=175"]);
    assert.equal(ids.messages.children.length,53);
    assert.ok(ids.messages.children.every(row=>row.querySelector(".receipt").dataset.state==="unread"));
    ids["close-details"].onclick();await h.tick();await settle();
    assert.deepEqual(h.endpoints.slice(3),["/api/messages/one?before=3","/api/messages/one?after=99",
        "/api/messages/one?after=175"]);
    assert.equal(ids.messages.children.length,53);
    assert.ok(ids.messages.children.every(row=>row.querySelector(".receipt").dataset.state==="read"));
});

test("a pending task list does not stall the selected conversation or duplicate list requests",async()=>{
    const h=harness(),{ids}=h;await settle();
    h.tasks=[one];await h.tick();await settle();
    let finish;
    h.taskList=()=>new Promise(resolve=>finish=resolve);
    const lists=h.lists.length;
    const pending=h.tick();await settle();
    h.chat.one.push(liveReply(1));
    await h.tick();await settle();
    assert.equal(h.lists.length,lists+1);
    assert.equal(ids.messages.children.length,1);
    finish(response({tasks:[one],system:{}}));
    await pending;
});

test("a fast local send does not suppress an earlier reply in a previously empty conversation",async()=>{
    const h=harness(),{ids}=h;await settle();
    h.tasks=[one];await h.tick();await settle();
    ids.draft.value="Sent locally";ids.draft.oninput();
    await ids.compose.onsubmit({preventDefault(){}});
    assert.equal(h.chat.one[0].id,101);
    h.conversation=async()=>response({messages:[liveReply(100),h.chat.one[0]],cursor:45});
    await h.tick();await settle();
    assert.equal(ids.messages.children.length,2);
    assert.match(ids.messages.text(),/Reply 100.*Sent locally/);
});

test("late replies respect the reading position at render time and receipts do not count as new",async()=>{
    const h=harness(),{ids}=h,{viewport,messages}=ids;await settle();
    h.tasks=[one];
    viewport.clientHeight=300;
    let offset=0;
    Object.defineProperties(viewport,{
        scrollHeight:{get:()=>messages.children.length*100},
        scrollTop:{get:()=>offset,set:value=>offset=Math.max(0,Math.min(value,viewport.scrollHeight-300))}
    });
    const sent={...liveReply(8),sender:"user",status:"unread",content:"My message"};
    h.chat.one=[...Array.from({length:7},(_,i)=>liveReply(i+1)),sent];
    await h.tick();await settle();
    const button=ids["new-messages"];
    assert.equal(viewport.scrollTop,500);
    const request=async(top,updates,cursor)=>{
        let finish;
        h.conversation=()=>new Promise(resolve=>finish=resolve);
        const pending=h.tick();await settle();
        viewport.scrollTop=top;
        viewport.onscroll?.();
        finish(response({messages:updates,cursor}));
        await pending;await settle();
    };
    await request(120,[{...sent,status:"read"}],10);
    assert.equal(viewport.scrollTop,120);
    assert.equal(button.hidden,true);
    assert.equal(messages.children[7].querySelector(".receipt")["aria-label"],"Read by supervisor");
    viewport.scrollTop=500;
    await request(110,[liveReply(9)],11);
    assert.equal(viewport.scrollTop,110);
    assert.equal(button.hidden,false);
    button.onclick();
    assert.equal(viewport.scrollTop,600);
    assert.equal(button.hidden,true);
    viewport.scrollTop=110;
    await request(600,[liveReply(10)],12);
    assert.equal(viewport.scrollTop,700);
    assert.equal(button.hidden,true);
});

test("a hidden tab pauses automatic inbox reads until it becomes visible",async()=>{
    const h=harness(),{ids}=h;await settle();
    h.tasks=[one];await h.tick();await settle();
    const before=h.endpoints.length;
    h.document.hidden=true;
    h.chat.one=[liveReply(1)];
    await h.tick();await settle();
    assert.equal(h.endpoints.length,before);
    assert.equal(ids.messages.children.length,0);
    h.document.hidden=false;
    h.document.onvisibilitychange();await settle();
    assert.equal(ids.messages.children.length,1);
});

test("restoring an open panel uses preview and preserves drafts without reading the conversation",async()=>{
    const tab=new Map([["autopilot.selection",JSON.stringify({id:"two",other:true})],
        ["autopilot.desk.two",JSON.stringify({section:"overview",scope:"issues"})],
        ["autopilot.reading.two",JSON.stringify({draft:"keep me",priority:"high"})]]);
    const h=harness(null,false,tab),{ids}=h;await settle();
    h.tasks=[one,two];await h.tick();await settle();
    assert.equal(ids.inspector.open,true);
    assert.equal(taskRow(ids,"two").firstElementChild["aria-current"],"true");
    assert.equal(ids.draft.value,"keep me");
    assert.equal(ids.priority.value,"high");
    assert.deepEqual(h.endpoints,["/api/preview/two"]);
    ids["close-details"].onclick();await h.tick();
    assert.equal(h.endpoints.at(-1),"/api/messages/two?after=0");
    h.listeners.pagehide();
    assert.equal(JSON.parse(tab.get("autopilot.desk.two")).section,"");
    assert.equal(JSON.parse(tab.get("autopilot.reading.two")).draft,"keep me");
});

test("late dispatch, mismatched response and empty restored plan stay within the selected task",async()=>{
    const tab=new Map(), h=harness(null,false,tab), {ids}=h;
    await settle();
    h.tasks=[one,two];
    const plan=task=>({task,todos:[],blocks:[],queue:null,phase:null,pr:null});
    let release;
    h.dispatch=url=>url.endsWith("one")?new Promise(resolve=>release=resolve):
        {ok:true,json:async()=>plan("two")};
    h.topics=async url=>({ok:true,json:async()=>({task:url.split("/").pop(),more:false,messages:[]})});
    await h.tick();
    const delayed=ids.details.onclick();
    projectTasks(ids).children[1].firstElementChild.onclick();
    await ids.details.onclick();
    release({ok:true,json:async()=>({...plan("one"),phase:{name:"foreign phase",at:12}})});
    await delayed;
    assert.equal(ids["detail-name"].textContent,two.title);
    assert.equal(ids.coverage.hidden,true);
    assert.equal(ids["work-list"].children.length,0);
    for(const id of ["past","issues","pr-status","progress"]) assert.equal(ids[id].hidden,true,id);
    assert.doesNotMatch(ids.phase.text(),/foreign/);
    assert.equal(ids["dispatch-roles"],undefined);
    h.listeners.pagehide();
    const restored=harness(null,false,tab);
    await settle();
    restored.tasks=h.tasks;
    restored.topics=h.topics;
    restored.dispatch=async()=>({ok:true,json:async()=>plan("one")});
    await restored.tick();await settle();
    assert.equal(restored.ids["detail-name"].textContent,two.title);
    assert.equal(restored.ids.dispatch.hidden,true);
    assert.match(restored.ids["dispatch-error"].text(),/unavailable/);
    assert.equal(restored.ids["work-list"].children.length,0);
});

test("Activity shows every original report and each failure in full",async()=>{
    const h=harness(),{ids}=h; await settle();
    h.tasks=[one];
    const note=(id,text,topics=["#44"])=>({id,text,topics,at:id,sender:"inner",receiver:"supervisor"});
    const report="refresh · pending "+"检查 ".repeat(180)+"end";
    const messages=[note(9,"12:10 KST "+report),note(8,"12:09 KST "+report),
        note(7,"refresh · pending",["#45"]),note(6,"refresh · pending"),note(5,"CI failed"),note(4,"CI failed"),
        note(3,"[decision] retry"),note(2,"pending",[]),note(1,"pending",[])];
    h.activity=async()=>({ok:true,json:async()=>({task:"one",messages,todos:[],obstacles:[],more:false})});
    await h.tick();await ids["show-activity"].onclick();
    const rows=ids["activity-list"].children;
    assert.equal(rows.length,9);
    assert.ok(rows[0].text().includes("12:10 KST "+report));
    assert.ok(rows[1].text().includes("12:09 KST "+report));
    assert.equal(ids["activity-list"].querySelectorAll("details").length,0);
    assert.equal(rows[4].dataset.tone,"alert");
    assert.equal(rows[5].dataset.tone,"alert");
    assert.match(rows[6].text(),/Decision/);
    assert.equal(ids.messages.children.length,0);
});

test("the single inspector header keeps its name, view order and keyboard navigation",async()=>{
    const head=html.match(/<header class="inspector-head">([\s\S]*?)<\/header>/)[1];
    assert.match(head,/class="sr" id="inspector-title"[\s\S]*show-overview[\s\S]*show-activity[\s\S]*close-details/);
    const h=harness(),{ids}=h;await settle();
    h.tasks=[one];await h.tick();await ids.details.onclick();
    ids["show-overview"].onkeydown({key:"ArrowRight",preventDefault(){}});
    assert.equal(h.document.activeElement,ids["show-activity"]);
    assert.equal(ids["show-activity"]["aria-pressed"],"true");
    ids["show-activity"].onkeydown({key:"Home",preventDefault(){}});
    assert.equal(h.document.activeElement,ids["show-overview"]);
    assert.equal(ids["show-overview"]["aria-pressed"],"true");
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.doesNotMatch(css,/var\(--lane\)/);
});

test("local progress shares the conversation toolbar with a single bottom rule",()=>{
    const toolbar=html.slice(html.indexOf('<header class="toolbar">'),html.indexOf('</header>'));
    assert.match(toolbar,/id="task-name"[\s\S]*id="task-meter"[\s\S]*id="details"/);
    assert.equal(html.match(/id="progress"/g).length,1);
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.doesNotMatch(css,/#progress\s*\{[^}]*border-bottom/);
});

test("appearance previews match the workspace and explicit system mode follows the OS",async()=>{
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    const [dark,light]=css.split(":root[data-theme=light] {",2);
    const colors=source=>[...source.split("}")[0].matchAll(/--(terminal|rail):(#[a-f0-9]+)/g)].map(match=>match[2]);
    const check=(palette,preview)=>{
        const [surface,rail]=colors(palette);
        assert.ok(surface && rail && surface!==rail);
        assert.ok(preview.includes("--bg:"+surface+";") && preview.includes("--panel:"+rail+";"));
    };
    check(dark,css.split(".dark-card .mini,.system-card .mini:last-child{")[1].split("}")[0]);
    check(light,css.split(".mini{")[1].split("}")[0]);
    const fresh=harness(),system=harness('{"theme":"system"}');await settle();
    for(const h of [fresh,system]) { h.media.matches=false;h.media.change(); }
    assert.equal(fresh.ids["theme-dark"].checked,true);
    assert.equal(fresh.document.documentElement.dataset.theme,"dark");
    assert.equal(system.document.documentElement.dataset.theme,"light");
    assert.match(css,/prefers-reduced-motion: *no-preference/);
});

test("the one-pixel toolbar rule crosses the full interactive details divider",()=>{
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.match(css,/#inspector-divider::before\s*\{[^}]*inset:calc\(var\(--toolbar-height\) - 1px\) 0 auto;[^}]*height:1px;[^}]*pointer-events:none/);
});

test("acceptance orders gaps first and never promotes PR checks to round acceptance",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const plan={task:"one",todos:[],blocks:[],queue:null,phase:null,
        pr:{topic:"#22",state:"OPEN",checks:{passing:4,pending:0,failing:0},unresolved:0,at:14},
        acceptance:{round:3,items:[
            {criterion:"Output",at:12,report:'{"scope":"round","status":"met","evidence":"Replayed"}'},
            {criterion:"Latency",at:14,report:'{"scope":"round","status":"unmet","gap":"220 ms","fix":"Cache","retest":"Run again"}'},
            {criterion:"Review",at:14,report:'{"scope":"pr","status":"met","evidence":"Only one PR"}'},
            {criterion:"Coverage",at:14,report:'{"scope":"round","status":"unverified","pending":"Test ARM"}'},
            {criterion:"Migration",at:14,report:'{"scope":"round","status":"unmet","gap":"No reader"}'},
            {criterion:"No evidence",report:'{"scope":"round","status":"met"}'},
            {criterion:"Malformed",report:"Content withheld"}]}};
    h.dispatch=async()=>({ok:true,json:async()=>plan});
    h.topics=async()=>({ok:true,json:async()=>({task:"one",more:false,messages:[]})});
    await h.tick();await ids.details.onclick();
    assert.deepEqual(ids.criteria.children.map(x=>x.dataset.result),
        ["Unmet","Unmet","Unverified","Unverified","Unverified","Unverified","Met"]);
    assert.match(ids.criteria.text(),/220 ms.*Cache.*Run again.*No reader.*Test ARM/s);
    assert.doesNotMatch(ids.criteria.text(),/Only one PR/);
    assert.equal(ids["accept-source"].text(),"2 gaps · 4 unverified");
    const headings=ids.criteria.children.map(row=>row.firstElementChild.text());
    assert.match(headings[0],/Latency.*Gap · 220 ms/);
    assert.match(headings[1],/Migration.*Gap · No reader/);
    assert.match(headings.at(-1),/Output/);
    assert.doesNotMatch(headings.join(" "),/Cache|Run again|Replayed/);
    const details=ids.criteria.querySelectorAll("details");
    assert.deepEqual(details.map(row=>row.dataset.result),["Unmet","Met"]);
    assert.ok(details.every(row=>!row.open));
    assert.match(details[1].text(),/Output.*Replayed/s);
    assert.match(ids["pr-status"].text(),/#22 only.*Review decision unknown.*0 unresolved/);
    assert.doesNotMatch(ids["work-list"].text(),/Needs you/);
    plan.acceptance=null;plan.pr=null;await h.tick();await settle();
    assert.equal(ids.criteria.children.length,0);
    assert.equal(ids["accept-round"].text(),"");
    assert.equal(ids["more-criteria"],undefined);
    assert.match(ids["accept-source"].text(),/No verified list/);
    assert.equal(ids["pr-status"].hidden,true);
});

test("ordinary blocks are distinct from explicitly outstanding user decisions",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const plan={task:"one",todos:[{id:1,at:2,text:"Format #42",status:"blocked",topics:["#42"]}],blocks:[]};
    const note=(id,text)=>({id,text,at:id,topics:["#42","#43"],sender:"supervisor",receiver:"user"});
    const messages=[note(1,"Do you approve the format for #42? Also tracking #43.")];
    h.dispatch=async()=>({ok:true,json:async()=>plan});
    h.topics=async()=>({ok:true,json:async()=>({task:"one",more:false,messages})});
    await h.tick();await ids.details.onclick();
    assert.doesNotMatch(ids["work-list"].text(),/Needs you/);
    assert.match(ids["work-list"].text(),/Blocked/);
    messages.push(note(2,"#42 still awaiting your decision. #43 is ready."));
    await h.tick();await settle();
    assert.match(ids["work-list"].text(),/Needs you.*Do you approve the format for #42/s);
    assert.equal(ids["work-list"].children.length,1);
    messages.push({...note(3,"Confirmed"),sender:"user",receiver:"supervisor"});
    await h.tick();await settle();
    assert.doesNotMatch(ids["work-list"].text(),/Needs you/);
});

test("all native selects reserve a non-interactive trailing chevron",()=>{
    const selects = ["priority","topic","telegram-channel-project","telegram-channel-assignment"];
    assert.equal(html.match(/<select /g).length,selects.length);
    for(const id of selects) assert.match(html,new RegExp('class="[^"]*select-control"[^>]*>[^<]*<select id="'+id+'"[^]*?</select>\\s*<svg aria-hidden="true"'));
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.match(css,/\.select-control > svg \{[^}]*right:12px[^}]*pointer-events:none/);
    assert.match(css,/\.topic-select > svg \{right:13px/);
});

test("read-only checklist marks require counts for partial work and scoped acceptance evidence",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const todos=["done","pending","in_progress","in_progress","blocked"].map((status,id)=>({
        status,id,at:4,text:["Complete","Queue","[progress:2/3] Restore","Monitor #4","[progress:0/3] Wait"][id],topics:[]}));
    const report={scope:"round",status:"partial",progress:"1/3",gap:"Two readers",fix:"Add both",retest:"Replay",evidence:"One passed"};
    const items=[report,{...report,evidence:""},{...report,progress:"3/3"},{...report,status:"unmet",progress:"0/3"},
        {...report,status:"met",progress:""}].map((r,i)=>({criterion:"Check "+i,report:JSON.stringify(r),at:2}));
    h.dispatch=async()=>({ok:true,json:async()=>({task:"one",todos,blocks:[],acceptance:{round:1,items}})});
    h.topics=async()=>({ok:true,json:async()=>({task:"one",messages:[],more:false})});
    await h.tick();await ids.details.onclick();
    const marks=root=>root.querySelectorAll("i").map(mark=>mark.dataset.fill);
    assert.deepEqual(marks(ids.criteria),["empty","partial","unknown","unknown","complete"]);
    assert.deepEqual(marks(ids["work-list"]).sort(),["empty","empty","partial","unknown"]);
    assert.match(ids.criteria.text(),/1\/3.*Two readers.*Add both.*Replay/s);
    assert.match(ids["work-list"].text(),/2\/3/);
    assert.equal(ids["dispatch-roles"],undefined);
    assert.equal(ids["fallback-agents"],undefined);
    for (const root of [ids.criteria,ids["work-list"]]) {
        for (const mark of root.querySelectorAll("i")) {
            assert.equal(mark.role,"img");
            assert.ok(mark["aria-label"]);
        }
        assert.doesNotMatch(root.text(),/Completed|Progress unknown|Partial|Unverified|Unmet|\bMet\b/);
    }
    assert.equal(ids["past-list"].children.length,0);
    disclose(ids.past);
    assert.deepEqual(marks(ids["past-list"]),["complete"]);
    assert.deepEqual(marks(ids["work-list"]).sort(),["empty","empty","partial","unknown"]);
    const completed=ids["past-list"].firstElementChild;
    assert.equal(completed.dataset.state,"Completed");
    assert.equal(completed.children[0].querySelector(".work-meta"),null);
});

test("topic prefixes become filter chips while copying and grouping retain the exact source",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const tag="[topic:example/project#300]",content=tag+" [topic:release] ## Merged";
    h.chat.one=[{id:1,sender:"supervisor",created_at:1,content,topics:["#300","release"]},
        {id:2,sender:"supervisor",created_at:2,content:"[topic:#300] ## Merged",topics:["#300"]}];
    h.topics=async()=>response({task:"one",messages:[
        {id:1,sender:"supervisor",receiver:"user",at:1,text:content,topics:["#300","release"]},
        {id:2,sender:"inner",receiver:"supervisor",at:2,text:tag+" [verification] Passed",topics:["#300"]},
        {id:3,sender:"inner",receiver:"supervisor",at:3,text:"[topic:other] Different",topics:["other"]}
    ],todos:[],obstacles:[],more:false});
    await h.tick();await settle();
    const first=ids.messages.children[0];
    assert.doesNotMatch(ids.messages.text(),/\[topic:/i);
    assert.equal(first.querySelector(".markdown").querySelectorAll("h2").length,1);
    const chips=first.querySelectorAll("button").filter(node=>node.className==="topic-tag");
    assert.deepEqual(chips.map(button=>button.textContent),["#300","release"]);
    assert.equal(first.querySelector(".repeat-toggle"),null);
    await first.querySelector(".copy-source").onclick();
    assert.equal(h.copied,content);
    chips[0].onclick();await settle();
    assert.equal(ids.topic.value,"#300");
    assert.match(ids["topic-list"].text(),/Passed.*Merged/s);
    assert.doesNotMatch(ids["topic-list"].text(),/\[topic:|Different/);
    ids["tag-draft"].onclick();
    assert.equal(ids.draft.value,"[topic:#300] ");
});

test("literal topic examples and links stay intact, even after a real header",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const content=["[topic:build]","\x60[topic:inline]\x60","~~~","[topic:literal]","~~~",
        "Use [topic:tag] here"].join("\n");
    h.chat.one=[content,"[topic:read](https://example.org/)", "[topic:<img>] literal", "[topic:todo-7]"]
        .map((content,i)=>({id:i+1,sender:"supervisor",created_at:1,content}));
    await h.tick();await settle();
    const [example,link,bad,only]=ids.messages.children;
    const body=example.querySelector(".markdown");
    assert.deepEqual(body.querySelectorAll("code").map(el=>el.textContent),["[topic:inline]","[topic:literal]"]);
    assert.match(body.text(),/Use \[topic:tag\] here/);
    assert.doesNotMatch(body.text(),/\[topic:build\]/);
    assert.equal(link.querySelectorAll("a")[0].textContent,"topic:read");
    assert.match(bad.text(),/\[topic:<img>\] literal/);
    assert.equal(bad.querySelectorAll("img").length,0);
    assert.equal(only.querySelector(".topic-tag").textContent,"Task #7");
});

test("progress titles keep the task and omit its routing metadata",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    h.dispatch=async()=>response({task:"one",blocks:[],todos:[
        {id:1,status:"in_progress",at:1,topics:["#300"],text:"[topic:example/project#300] [owner:worker] Verify"}]});
    h.topics=async()=>response({task:"one",messages:[],more:false});
    await h.tick();await ids.details.onclick();await settle();
    assert.match(ids["work-list"].text(),/Verify.*Trace #300/s);
    assert.doesNotMatch(ids["work-list"].text(),/\[topic:/i);
});

test("Conversation renders a safe Markdown subset from text nodes and keeps code literal",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const content=["## Results","","**Passed** and `**literal**`","","- [x] Done","- [ ] Pending","> Context",
        "1. First","2. Second","| Check | Status |","| --- | --- |","| A | Good |",
        "```html","<img> **literal** [unsafe](javascript:alert)","```",
        "[OK](https://example.com/result) [bad](JaVaScRiPt:alert) [data](data:text/html,bad)",
        "![pixel](https://example.com/blob) <script>bad</script> <img onerror=bad>"].join("\n");
    h.chat.one=[{id:1,sender:"supervisor",created_at:1,content}];await h.tick();await settle();
    const message=ids.messages.children[0], body=message.querySelector(".markdown");
    for(const tag of ["h2","strong","ol","ul","blockquote","pre","table"])assert.equal(body.querySelectorAll(tag).length,1,tag);
    assert.deepEqual(body.querySelectorAll("input").map(x=>[x.checked,x.disabled]),[[true,true],[false,true]]);
    assert.deepEqual(body.querySelectorAll("code").map(x=>x.textContent),["**literal**","<img> **literal** [unsafe](javascript:alert)"]);
    assert.equal(body.querySelectorAll("td").length,2);
    assert.equal(body.querySelectorAll("img").length+body.querySelectorAll("script").length,0);
    assert.deepEqual(body.querySelectorAll("a").map(a=>a.href),["https://example.com/result"]);
    const copy=message.querySelector(".copy-source");
    assert.equal(copy["aria-label"],"Copy original Markdown");
    await copy.onclick();
    assert.equal(h.copied,content);
    assert.equal(copy.title,"Copied");
    h.resetCopy();
    assert.equal(copy.title,"Copy original Markdown");
    h.deniedCopy=true;
    await copy.onclick();
    assert.equal(copy.title,"Copy failed");
    assert.doesNotMatch(copy.text(),/Copied/);
});

test("a large plan exposes every block and next step and keeps all work retrievable",async()=>{
    const tab=new Map(),h=harness(null,false,tab),{ids}=h;await settle();h.tasks=[one];
    const todos=Array.from({length:57},(_,i)=>({id:i+1,status:i<28?"done":i<54?"in_progress":i===54?"pending":"blocked",
        text:(i===56?"[needs-user] ":i===54?"[next] ":"")+"Work "+(i+1),topics:[],at:i}));
    h.dispatch=async()=>({ok:true,json:async()=>({task:"one",todos,blocks:[]})});
    h.topics=async()=>({ok:true,json:async()=>({task:"one",messages:[],more:false})});
    await h.tick();await ids.details.onclick();
    const visible=()=>ids["work-list"].children.filter(r=>!r.hidden);
    assert.equal(visible().length,5);
    assert.equal(visible()[0].dataset.state,"Needs you");
    assert.deepEqual(visible().map(r=>r.dataset.key).sort(),["t53","t54","t55","t56","t57"]);
    ids["all-work"].onclick();
    assert.equal(visible().length,29);
    assert.equal(h.document.activeElement,visible()[5].firstElementChild);
    assert.equal(ids["jump-checks"].hidden,false);
    assert.equal(ids["past-count"].text(),"28");
    assert.equal(ids["past-list"].children.length,0);
    assert.equal(ids["all-work"]["aria-expanded"],"true");
    h.listeners.pagehide();
    assert.ok(JSON.parse(tab.get("autopilot.desk.one")).expanded.includes("all-work"));
    ids["all-work"].onclick();assert.equal(visible().length,5);
    assert.equal(h.document.activeElement,ids["all-work"]);
    assert.equal(ids["jump-checks"].hidden,true);
    const restored=harness(null,false,tab);await settle();
    restored.tasks=h.tasks;restored.dispatch=h.dispatch;restored.topics=h.topics;
    await restored.tick();await settle();
    assert.equal(restored.ids["work-list"].children.filter(r=>!r.hidden).length,29);
    disclose(restored.ids.past);
    assert.equal(restored.ids["past-list"].children.length,28);
    assert.equal(restored.ids["work-list"].children.length,29);
    assert.equal(restored.ids["all-work"]["aria-expanded"],"true");
});

test("CI waits stay visible alongside all explicit next steps without inflating the running count",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const todos=["[wait-ci] Verify build","Work A","Work B","Work C","[next] Publish","[next] Notify","Later"]
        .map((text,i)=>({id:i+1,text,status:i<4?"in_progress":"pending",topics:[],at:i+1}));
    h.dispatch=async()=>({ok:true,json:async()=>({task:"one",todos,blocks:[]})});
    h.topics=async()=>({ok:true,json:async()=>({task:"one",messages:[],more:false})});
    await h.tick();await ids.details.onclick();
    const rows=ids["work-list"].children.filter(r=>!r.hidden);
    assert.deepEqual(rows.map(r=>r.dataset.key).sort(),["t1","t3","t4","t5","t6"]);
    assert.equal(rows[0].dataset.state,"Waiting for CI");
    assert.equal(ids["in-flight"].hidden,false);
    assert.match(ids["in-flight"].text(),/3 in progress/i);
    const active=rows.find(r=>r.dataset.key==="t4").querySelector(".check-mark");
    assert.equal(active.dataset.active,"true");
    assert.equal(active.dataset.fill,"unknown");
    assert.match(active["aria-label"],/In progress/i);
});

test("pending or failed history cannot delay plan refresh or discard the latest criteria",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    let plan={task:"one",todos:[{id:1,status:"blocked",text:"Import fixture",topics:["#1"],at:6}],blocks:[],
        acceptance:{round:1,items:[{criterion:"Check both readers"}]}};
    h.dispatch=async()=>({ok:true,json:async()=>plan});
    let release;
    const history=new Promise(resolve=>release=resolve);
    h.topics=()=>history;
    await h.tick();const request=ids.details.onclick();await settle();
    assert.equal(ids.dispatch.hidden,false);assert.match(ids.criteria.text(),/Check both readers/);
    assert.doesNotMatch(ids.schedule.text(),/unknown/i);
    plan={...plan,todos:[{...plan.todos[0],text:"Import revised fixture",at:7}],
        acceptance:{round:2,items:[{criterion:"Check replay"}]}};
    await h.tick();await settle();
    assert.match(ids["work-list"].text(),/Import revised fixture/);
    assert.match(ids.criteria.text(),/Check replay/);
    release({ok:false});await request;await settle();
    assert.match(ids["history-error"].text(),/unavailable|incomplete/i);
    assert.equal(ids["dispatch-error"].text(),"");
    assert.match(ids["work-list"].text(),/Import revised fixture/);
    assert.doesNotMatch(ids["work-list"].text(),/Needs you/);
    assert.match(ids.criteria.text(),/Check replay/);
    assert.equal(ids.criteria.children[0].dataset.result,"Unverified");
});

test("an empty history does not rebuild unchanged task and acceptance rows on every poll",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const plan={task:"one",todos:[{id:1,status:"pending",text:"Publish",topics:[],at:3}],blocks:[],
        acceptance:{round:1,items:[{criterion:"Package installs"}]}};
    h.dispatch=async()=>({ok:true,json:async()=>plan});
    h.topics=async()=>({ok:true,json:async()=>({task:"one",messages:[],more:false})});
    await h.tick();await ids.details.onclick();await settle();
    const work=ids["work-list"].firstElementChild,criterion=ids.criteria.firstElementChild;
    assert.ok(work && criterion);
    await h.tick();await settle();
    assert.ok(ids["work-list"].firstElementChild===work,"poll replaced the task row");
    assert.ok(ids.criteria.firstElementChild===criterion,"poll replaced the criterion");
    assert.equal(ids["more-notes"].hidden,true);
});

test("an older page failure survives a successful incremental poll and retries the same cursor",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const plan={task:"one",todos:[{id:1,status:"pending",text:"Publish",topics:["#21"],at:4}],blocks:[]};
    const note=id=>({id,at:id,text:"Progress",sender:"inner",receiver:"supervisor",topics:["#21"]});
    h.dispatch=async()=>({ok:true,json:async()=>plan});
    const history=(messages,more)=>({ok:true,json:async()=>({task:"one",messages,more})});
    const requests=[];
    let retry=false;
    h.topics=async url=>{
        requests.push(url);
        if (url.includes("?before=")) return retry ? history([note(2)],false) : {ok:false};
        return url.includes("?after=") ? history([],false) : history([note(5)],true);
    };
    await h.tick();await ids.details.onclick();await settle();
    assert.match(ids["history-error"].text(),/unavailable|incomplete/i);
    assert.equal(ids["more-notes"].hidden,false);
    await h.tick();await settle();
    assert.ok(requests.includes("/api/topics/one?after=5"));
    assert.match(ids["history-error"].text(),/unavailable|incomplete/i);
    assert.equal(ids["more-notes"].hidden,false);
    retry=true;
    await ids["more-notes"].onclick();await settle();
    assert.equal(requests.at(-1),"/api/topics/one?before=5");
    assert.equal(ids["history-error"].text(),"");
    assert.equal(ids["more-notes"].hidden,true);
    assert.match(ids["work-list"].text(),/2 linked messages/);
});

test("switching tasks drops the old paging control and ignores late history even when the new plan fails",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one,two];
    h.dispatch=async url=>({ok:url.endsWith("one"),json:async()=>({task:"one",todos:[],blocks:[]})});
    h.topics=async url=>({ok:!url.includes("?before="),json:async()=>({
        task:"one",messages:[{id:5,at:5,topics:["#21"],text:"Progress"}],more:true})});
    await h.tick();await ids.details.onclick();await settle();
    assert.equal(ids["more-notes"].hidden,false);
    let release,retryURL;
    const late=new Promise(resolve=>release=resolve);
    h.topics=async url=>{
        if (url.includes("one")) { retryURL=url;return late; }
        return {ok:true,json:async()=>({task:"two",messages:[],more:false})};
    };
    const retry=ids["more-notes"].onclick();await settle();
    assert.equal(retryURL,"/api/topics/one?before=5");
    projectTasks(ids).children[1].firstElementChild.onclick();await ids.details.onclick();await settle();
    assert.equal(ids["more-notes"].hidden,true);
    assert.equal(ids["history-error"].text(),"");
    release({ok:true,json:async()=>({task:"one",messages:[{id:1,at:1,topics:["#99"],text:"Prior work"}],more:false})});
    await retry;await settle();
    assert.equal(ids["more-notes"].hidden,true);
    assert.doesNotMatch(ids.topic.text(),/#99|#21/);
    assert.match(ids["dispatch-error"].text(),/unavailable/i);
});

const freshBrief = (tab=new Map()) => harness(null,false,tab,true);
const running = {...one,status:"open",supervisor:"running"};
const todo = (id,text,status="in_progress",topics=[]) => ({id,at:id,text,status,topics});
const response = json => ({ok:true,json:async()=>json});

test("pending decisions outrank historical unread activity without reading the inbox",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const routine={...running,unread:311};
    h.tasks=[routine,{...two,status:"open",decisions:2},{...two,id:"closed",liveness:"closed",status:"closed",decisions:4}];
    h.dispatch=async url=>response({task:url.split("/").at(-1),blocks:[],todos:[]});
    await h.tick();await settle();
    const count=firstProject(ids).querySelector(".project-count");
    assert.equal(count.textContent,"2");
    assert.equal(count.dataset.needs,"true");
    assert.equal(count.title,"Needs you · 2");
    assert.match(firstProject(ids).querySelector(".project-label")["aria-label"],/Needs you · 2/);
    assert.equal(projectTasks(ids).children.length,3);
    assert.match(projectTasks(ids).firstElementChild.text(),/Second.*Needs you · 2/);
    assert.doesNotMatch(projectTasks(ids).text(),/unread|311/);
    assert.match(projectTasks(ids).children[1].firstElementChild.title,/311 unread/);
    h.tasks=[routine,{...two,status:"open",decisions:0}];
    await h.tick();await settle();
    assert.equal(count.textContent,"2");assert.equal(count.dataset.needs,"false");
    assert.match(projectTasks(ids).firstElementChild.text(),/<sample>/);
    assert.deepEqual(h.endpoints,[]);
});

test("inactive task deletion checks worktrees on open, needs a fresh exact ID and never reads the conversation",async()=>{
    const tab=new Map(),h=freshBrief(tab),{ids}=h;await settle();
    const ended={...two,liveness:"ended",status:"open",unread:4};
    const health={progress:[{task:"two",level:"warning",summary:"Waiting for a worker"}]};
    h.tasks=()=>({tasks:[running,ended,{...running,id:"lost",liveness:"unknown"}],health});
    h.dispatch=async url=>response({task:url.split("/").at(-1),blocks:[],todos:[]});
    const reads=[],writes=[],worktrees=[{path:"<tree>",state:"ready",reason:"Checked"}];
    h.deletion=async(url,options)=>{
        assert.equal(options.headers["X-Autopilot-Console"],"1");
        if(!options.method){
            reads.push(url);
            return response({task:"two",worker_dir:"<local>",worktrees});
        }
        assert.equal(url,"/api/deletion/two");
        assert.equal(options.method,"POST");writes.push(JSON.parse(options.body));
        return response({task:"two",deleted:true});
    };
    await h.tick();await settle();
    assert.equal(projectTasks(ids).firstElementChild.children[1].hidden,true);
    assert.match(ids["brief-tasks"].text(),/Waiting for a worker/);
    assert.match(ids["health-alerts"].textContent,/1 alert/);
    assert.equal(taskRow(ids,"lost").children[1].hidden,true);
    const button=taskRow(ids,"two").children[1],dialog=ids["delete-dialog"],input=ids["delete-input"];
    const confirm=ids["delete-confirm"];
    assert.equal(button.hidden,false);
    assert.deepEqual(reads,[]);
    await button.onclick();
    assert.deepEqual(reads,["/api/deletion/two?check=worktrees"]);
    assert.ok(dialog.open);assert.match(ids["delete-paths"].text(),/<local>.*<tree>/);
    assert.equal(ids["delete-history"].hidden,false);
    assert.doesNotMatch(html.split('<dialog id="delete-dialog"')[1].split("</dialog>")[0],/checkbox/);
    input.value="two ";input.oninput();
    assert.ok(confirm.disabled);await confirm.onclick();
    input.value="two";input.oninput();ids["delete-cancel"].onclick();
    assert.equal(dialog.open,false);assert.deepEqual(writes,[]);
    await button.onclick();assert.equal(input.value,"");assert.ok(confirm.disabled);
    assert.deepEqual(reads,Array(2).fill("/api/deletion/two?check=worktrees"));
    input.value="two";input.oninput();assert.equal(confirm.disabled,false);
    tab.set("autopilot.shared.two","old");tab.set("autopilot.reading.one","other");
    await confirm.onclick();
    await h.tick();await settle();
    assert.equal(ids["unlisted-progress"].hidden,true);
    assert.doesNotMatch(ids["brief-tasks"].text(),/Waiting for a worker/);
    assert.deepEqual(writes,[{confirmation:"two",worktrees}]);
    assert.equal(dialog.open,false);
    assert.equal(tab.has("autopilot.shared.two"),false);
    assert.equal(tab.get("autopilot.reading.one"),"other");
    assert.equal(taskRow(ids,"two"),undefined,"stale polling frame cannot restore the deleted row");
    assert.deepEqual(h.endpoints,[]);
});

test("worktree checks reject blockers, unknown changes, malformed results and wrong tasks without a fallback",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...two,status:"closed",liveness:"closed"}];
    const ready={path:"/tree/repo",state:"ready",discard:["ignored"]},writes=[];
    const preview=worktrees=>response({task:"two",worktrees});
    await h.tick();await settle();
    const input=ids["delete-input"],confirm=ids["delete-confirm"];
    for(const [result,reason] of [
        [preview([ready,{path:"/tree/other",state:"blocked",reason:"worktree in use"}]),/other.*worktree in use/],
        [preview([{...ready,discard:["private-file.txt"]}]),/Cannot verify local changes/],
        [preview([{...ready,discard:"ignored"}]),/Cannot verify local changes/],
        [preview([{...ready,state:"missing"}]),/Cannot verify local changes/],
        [preview([{...ready,state:"unknown"}]),/Cannot verify task worktrees/],
        [preview([{state:"ready"}]),/Cannot verify task worktrees/],
        [preview(null),/Cannot verify task worktrees/],
        [response({task:"one",worktrees:[]}),/Task unavailable/],
        [{ok:false,json:async()=>({error:"Worker still running"})},/Worker still running/]
    ]){
        h.deletion=async(url,options)=>{
            if(options.method)writes.push(options.body);
            return result;
        };
        await taskRow(ids,"two").children[1].onclick();
        assert.match(ids["delete-error"].textContent,reason);
        assert.doesNotMatch(ids["delete-error"].textContent,/private-file/);
        assert.ok(ids["delete-preview"].hidden);assert.ok(input.disabled);
        input.value="two";input.oninput();await confirm.onclick();
        assert.ok(confirm.disabled);assert.deepEqual(writes,[]);
        ids["delete-cancel"].onclick();
    }
    assert.deepEqual(h.endpoints,[]);
});

test("late worktree checks cannot authorize or overwrite a reopened dialog",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...two,status:"closed",liveness:"closed"}];
    const pending=[],writes=[];
    h.deletion=async(url,options)=>{
        if(options.method){
            writes.push(JSON.parse(options.body));
            return response({task:"two",deleted:true});
        }
        return new Promise(resolve=>pending.push({resolve,signal:options.signal}));
    };
    await h.tick();await settle();
    const open=taskRow(ids,"two").children[1].onclick,input=ids["delete-input"],confirm=ids["delete-confirm"];
    const first=open();
    assert.ok(input.disabled);assert.ok(confirm.disabled);
    ids["delete-dialog"].oncancel({preventDefault(){}});
    const second=open();
    assert.equal(pending[0].signal.aborted,true);
    ids["delete-cancel"].onclick();
    const next=open();
    assert.equal(pending[1].signal.aborted,true);
    pending[0].resolve(response({task:"two",worktrees:[{path:"old",state:"ready",discard:["ignored"]}]}));await first;
    assert.ok(input.disabled);assert.ok(confirm.disabled);
    const worktrees=[{path:"fresh",state:"ready"}];
    pending[2].resolve(response({task:"two",worktrees}));await next;
    pending[1].resolve({ok:false,json:async()=>({error:"Stale"})});await second;
    assert.equal(ids["delete-error"].textContent,"");assert.equal(input.disabled,false);
    assert.doesNotMatch(ids["delete-paths"].text(),/old/);assert.ok(ids["delete-discard"].hidden);
    input.value="two";input.oninput();await confirm.onclick();
    assert.deepEqual(writes,[{confirmation:"two",worktrees}]);
});

test("one confirmation includes each reviewed checkout and warns about irreversible losses before typing",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...two,status:"closed",liveness:"closed"}];
    const worktrees=[{path:"/work/first",state:"ready",discard:["ignored","untracked"],fingerprint:"opaque-checkout-state"},
        {path:"/work/clean",state:"ready",reason:"Checked"},{path:"/work/other",state:"ready",discard:["tracked changes"]},
        {path:"/work/gone",state:"missing",reason:"Worktree already absent"}];
    const writes=[];
    h.deletion=async(url,options)=>{
        if(options.method){
            writes.push(JSON.parse(options.body));
            return response({task:"two",deleted:true});
        }
        return response({task:"two",worktrees});
    };
    await h.tick();await settle();
    const input=ids["delete-input"],confirm=ids["delete-confirm"];
    await taskRow(ids,"two").children[1].onclick();
    assert.equal(ids["delete-discard"].hidden,false);
    assert.deepEqual(ids["delete-discard-list"].children.map(n=>n.textContent),
        ["first · ignored files, untracked files","other · tracked changes"]);
    assert.equal(input.getAttribute("aria-describedby"),"delete-discard");
    assert.match(ids["delete-paths"].text(),/first.*clean.*other.*already absent.*gone/);
    assert.doesNotMatch(ids["delete-paths"].text(),/opaque-checkout-state/);
    assert.equal(input.disabled,false);assert.equal(input.value,"");
    input.value="two ";input.oninput();await confirm.onclick();assert.deepEqual(writes,[]);
    input.value="two";input.oninput();await confirm.onclick();
    assert.deepEqual(writes,[{confirmation:"two",worktrees}]);
    assert.equal(ids["delete-dialog"].open,false);
});

test("a worktree refusal consumes the preview, prevents double submit and requires a fresh review",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...two,status:"closed",liveness:"closed"}];
    const dirty=[{path:"git",state:"ready",discard:["ignored"]}],missing=[{path:"git",state:"missing"}],writes=[];
    let finish;
    h.deletion=async(url,options)=>{
        if(!options.method)return response({task:"two",worktrees:writes.length?missing:dirty});
        writes.push(JSON.parse(options.body));
        if(writes.length===1)return new Promise(resolve=>finish=resolve);
        return response({task:"two",deleted:true,warning:"Check staging folder"});
    };
    await h.tick();await settle();
    const button=taskRow(ids,"two").children[1],input=ids["delete-input"],confirm=ids["delete-confirm"];
    await button.onclick();assert.equal(ids["delete-discard"].hidden,false);
    input.value="two";input.oninput();
    const pending=confirm.onclick();
    await confirm.onclick();ids["delete-dialog"].oncancel({preventDefault(){}});
    assert.deepEqual(writes,[{confirmation:"two",worktrees:dirty}]);assert.equal(ids["delete-dialog"].open,true);
    const error="Worktrees changed. Reopen the dialog and review the current files.";
    finish({ok:false,json:async()=>({error})});await pending;
    assert.equal(ids["delete-error"].textContent,error);assert.equal(ids["delete-cancel"].textContent,"Close");
    assert.equal(projectTasks(ids).children.length,1);assert.equal(input.value,"");assert.ok(input.disabled);
    input.value="two";input.oninput();await confirm.onclick();
    assert.equal(writes.length,1);assert.ok(confirm.disabled);
    ids["delete-cancel"].onclick();await button.onclick();
    assert.ok(ids["delete-history"].hidden);assert.ok(ids["delete-discard"].hidden);
    assert.equal(ids["delete-discard-list"].children.length,0);assert.equal(input.getAttribute("aria-describedby"),undefined);
    assert.equal(input.value,"");assert.ok(confirm.disabled);
    input.value="two";input.oninput();await confirm.onclick();
    assert.deepEqual(writes[1],{confirmation:"two",worktrees:missing});
    assert.equal(ids["project-switcher"].children.length,0);
    assert.equal(ids["delete-dialog"].open,true);
    assert.match(ids["delete-error"].textContent,/staging/);
    ids["delete-cancel"].onclick();assert.equal(ids["delete-dialog"].open,false);
});

test("deleting the selected task without worktrees returns to Briefing without opening another inbox",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[running,{...two,liveness:"closed",status:"closed"}];
    const writes=[];
    h.deletion=async(url,options)=>{
        if(options.method)writes.push(JSON.parse(options.body));
        return response({task:"two",deleted:!!options.method,worktrees:[]});
    };
    await h.tick();await settle();
    const [button,remove]=taskRow(ids,"two").children;
    button.onclick();await settle();
    assert.deepEqual(h.endpoints,["/api/messages/two"]);
    await remove.onclick();
    assert.ok(ids["delete-history"].hidden);assert.ok(ids["delete-discard"].hidden);
    ids["delete-input"].value="two";ids["delete-input"].oninput();
    await ids["delete-confirm"].onclick();await settle();await h.tick();
    assert.deepEqual(writes,[{confirmation:"two",worktrees:[]}]);
    assert.equal(ids.briefing.hidden,false);
    assert.deepEqual(h.endpoints,["/api/messages/two"]);
});

test("an ambiguous deletion response never removes the sidebar entry or reuses consent",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...two,status:"closed",liveness:"closed"}];
    await h.tick();await settle();
    const input=ids["delete-input"],confirm=ids["delete-confirm"];
    for(const result of [{task:"one",deleted:true},{task:"two",deleted:"true"},{task:"two",deleted:false}]){
        let writes=0;
        h.deletion=async(url,options)=>{
            if(!options.method)return response({task:"two",worktrees:[]});
            writes++;
            return response(result);
        };
        await taskRow(ids,"two").children[1].onclick();
        input.value="two";input.oninput();await confirm.onclick();
        assert.equal(ids["delete-title"].textContent,"Deletion not confirmed");
        assert.ok(taskRow(ids,"two"));assert.ok(input.disabled);assert.equal(input.value,"");
        await confirm.onclick();assert.equal(writes,1);
        ids["delete-cancel"].onclick();
    }
});

test("a removed task never falls through to a different inbox across tabs or reload",async()=>{
    const tab=new Map(),h=freshBrief(tab);await settle();
    h.tasks=[running,{...two,status:"closed",liveness:"closed"}];await h.tick();await settle();
    taskRow(h.ids,"two").firstElementChild.onclick();await settle();
    const stale=new Map([["autopilot.selection", JSON.stringify({id:"two"})]]);
    h.tasks=[running];await h.tick();await settle();
    assert.equal(h.ids.briefing.hidden,false);
    // The task list refresh runs in parallel with the previously selected
    // transcript. After removal is known, no inbox should be polled.
    assert.deepEqual(h.endpoints,["/api/messages/two","/api/messages/two?after=2"]);
    await h.tick();await settle();
    assert.equal(h.endpoints.length,2);
    const other=freshBrief(stale);await settle();other.tasks=[running];await other.tick();await settle();
    assert.equal(other.ids.briefing.hidden,false);
    assert.deepEqual(other.endpoints,[]);
});

test("one Briefing list keeps unstarted and exited work visible when workers change",async()=>{
    assert.doesNotMatch(html,/id="inactive"|id="following"|id="brief-inactive"/);
    const h=freshBrief(),{ids}=h;await settle();
    const past={...one,id:"old",title:"Closed",status:"closed",liveness:"closed"};
    const waiting={...two,status:"open",liveness:"not launched"};
    const exited={...running,liveness:"ended"};
    let needs=false;
    h.dispatch=async url=>response({task:url.split("/").pop(),blocks:[],
        todos:needs&&url.endsWith("two") ? [todo(1,"[needs-user] Resume review?","blocked")] : []});
    const rows=async tasks=>{
        h.tasks=[past,...tasks];await h.tick();await settle();
        return ids["brief-tasks"].querySelectorAll("article").map(row=>row.firstElementChild.firstElementChild.text());
    };
    let list=await rows([waiting,running]);
    assert.equal(list.length,2);
    assert.match(list[0],/<sample>.*Running/);
    assert.match(list[1],/Second.*Not launched/);
    needs=true;
    list=await rows([exited,waiting]);
    assert.equal(list.length,2);
    assert.match(list[0],/Second.*Needs you/);
    assert.match(list[1],/<sample>.*Worker exited/);
    assert.match(ids["decision-list"].text(),/Resume review\?/);
    list=await rows([exited,{...waiting,liveness:"running"}]);
    assert.match(list[0],/Second/);
    assert.equal((await rows([running])).length,1);
    assert.equal((await rows([])).length,0);
    assert.match(ids["brief-tasks"].text(),/No open tasks/i);
    assert.deepEqual(h.endpoints,[]);
});

test("Briefing dates actual work and folds long descriptions and queues",async()=>{
    const h=freshBrief(), {ids}=h;await settle();
    h.tasks=[running];
    const long="Investigate ".repeat(20);
    const todos=[todo(1,long),...Array.from({length:7},(_,i)=>todo(i+2,"Later "+i,"pending"))];
    h.dispatch=async()=>response({task:"one",todos,blocks:[]});
    await h.tick();await settle();
    const list=ids["brief-tasks"];
    assert.equal(list.querySelectorAll("time")[0].getAttribute("datetime"),new Date(8000).toISOString());
    assert.doesNotMatch(list.querySelectorAll("summary")[0].text(),/Investigate/);
    assert.match(list.text(),/Investigate/);
    const folds=list.querySelectorAll("details");
    assert.equal(folds.length,3);
    assert.equal(folds[1].dataset.key,"description:one:1");
    assert.equal(folds[2].dataset.key,"queue:one");
    assert.match(folds[2].text(),/5 more queued items.*Later 0/);
    assert.doesNotMatch(list.text(),/No estimate/);
    assert.deepEqual(h.endpoints,[]);
});

test("search finds closed tasks under their project without changing folds or reading inboxes",async()=>{
    const tab=new Map(),h=freshBrief(tab),{ids}=h;await settle();
    h.tasks=[running,{...two,status:"closed",liveness:"closed",projects:["Org/Second"]}];
    h.dispatch=async url=>response({task:url.split("/").at(-1),blocks:[],todos:[]});
    await h.tick();await settle();
    const closed=ids["project-switcher"].children[1];
    const label=closed.querySelector(".project-label"), list=closed.querySelector(".project-tasks");
    assert.equal(list.hidden,true);
    assert.equal(label["aria-controls"],undefined);
    label.onclick();
    assert.equal(label["aria-expanded"],"true");
    assert.equal(list.hidden,false);
    assert.equal(ids.channels.hidden,true);
    label.onclick();
    assert.equal(list.hidden,true);
    assert.equal(projectTasks(ids).hidden,true);
    ids.search.value="org/second";ids.search.oninput();
    assert.equal(list.hidden,false);
    assert.equal(list.children[0].hidden,false);
    ids.search.onkeydown({key:"Enter",preventDefault(){}});
    assert.equal(h.document.activeElement,list.firstElementChild.firstElementChild);
    assert.equal(firstProject(ids).hidden,true);
    ids.search.value="sample";ids.search.oninput();
    assert.equal(projectTasks(ids).hidden,false);
    ids.search.onkeydown({key:"Escape",preventDefault(){}});
    assert.equal(projectTasks(ids).hidden,true);
    assert.equal(list.hidden,true);
    firstProject(ids).querySelector(".project-caret").onclick();
    h.listeners.pagehide();
    const restored=freshBrief(tab);await settle();
    restored.tasks=[running];await restored.tick();
    assert.equal(projectTasks(restored.ids).hidden,false);
    assert.deepEqual(h.endpoints,[]);
});

test("the toolbar has one title when switching between Briefing, Supervisor and a worker",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...running,projects:["org/app"],worker_messages:1}];h.supervisor={state:"running"};
    await h.tick();
    const title=ids["workspace-title"];
    assert.equal(title.textContent,"Briefing");
    ids["supervisor-link"].onclick();await settle();
    assert.equal(title.textContent,"Supervisor");assert.equal(title.hidden,false);
    await openProject(ids);
    assert.equal(title.hidden,true);
    assert.equal(ids["channel-heading"].hidden,false);
    assert.equal(ids["channel-title"].textContent,running.title);
    assert.equal(ids["task-heading"].hidden,true);
    assert.match(ids["channel-detail"].textContent,/Worker/);
    assert.equal(firstProject(ids).querySelector(".project-label")["aria-current"],"true");
    ids.toggle.onclick();ids["find-project"].onclick();
    assert.equal(h.document.activeElement,ids.search);
    assert.equal(title.textContent,"org/app");
    ids["brief-link"].onclick();await settle();
    assert.equal(title.textContent,"Briefing");assert.equal(title.hidden,false);
    assert.equal(ids["channel-heading"].hidden,true);
    assert.equal(firstProject(ids).querySelector(".project-label")["aria-current"],"false");
});

test("slash opens project search without stealing typing or changing selection",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const key=(props={})=>{
        let handled=false;
        h.listeners.keydown({key:"/",preventDefault(){handled=true;},...props});
        return handled;
    };
    for(const tagName of ["INPUT","TEXTAREA","SELECT"]) assert.equal(key({target:{tagName}}),false);
    for(const props of [{altKey:true},{ctrlKey:true},{isComposing:true},{target:{isContentEditable:true}}])
        assert.equal(key(props),false);
    ids["settings-toggle"].onclick();assert.equal(key(),false);ids["settings-close"].onclick();
    ids.toggle.onclick();
    assert.equal(key(),true);assert.equal(h.document.activeElement,ids.search);
    assert.equal(ids.toggle["aria-expanded"],"true");
    h.window.innerWidth=390;h.listeners.resize();
    assert.equal(key(),true);assert.equal(ids["task-picker"].open,true);
    assert.equal(h.document.activeElement,ids.search);
    assert.deepEqual(h.endpoints,[]);
});

test("task rings exclude ongoing and cancelled work and never round an open step to complete",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...running,projects:["example/One"]},{...two,status:"open"}];
    let steps=[todo(1,"Ship","done"),todo(2,"Review"),todo(3,"[ongoing] Watch"),
        todo(4,"Retired","cancelled")];
    h.dispatch=async url=>response({task:url.split("/").at(-1),todos:url.endsWith("one")?steps:[],blocks:[]});
    await h.tick();await settle();
    const rows=()=>ids["brief-tasks"].querySelectorAll("article");
    const ring=()=>rows()[0].querySelector(".brief-progress");
    const squares=()=>ring().firstElementChild.children;
    const lit=()=>squares().filter(block=>block.fill==="currentColor").length;
    assert.ok(squares().length>0);
    assert.ok(squares().every(block=>block.width===block.height && block.transform.startsWith("rotate(")));
    assert.equal(lit(),squares().length/2);
    assert.equal(ring().text().trim(),"50%");
    assert.match(rows()[0].text(),/example\/One.*1\/2 done/);
    const project=rows()[0].querySelector(".brief-project");
    const item=ids["project-switcher"].querySelectorAll("button").find(b=>b.dataset.project==="example/One");
    assert.equal(project.firstElementChild["data-color"],item.firstElementChild["data-color"]);
    assert.notEqual(rows()[1].querySelector(".brief-progress").firstElementChild["class"],"step-ring");
    steps=Array.from({length:201},(_,i)=>todo(i+1,"Step "+i,i===200?"pending":"done"));
    h.tasks[0].worker_messages=1;await h.tick();await settle();
    assert.equal(ring().text().trim(),"99%");
    assert.equal(lit(),squares().length-1);
    steps[200].status="done";
    h.tasks[0].worker_messages=2;await h.tick();await settle();
    assert.equal(ring().text().trim(),"100%");
    assert.equal(lit(),squares().length);
    steps=[todo(1,"[ongoing] Monitor")];
    h.tasks[0].worker_messages=3;await h.tick();await settle();
    assert.notEqual(ring().firstElementChild["class"],"step-ring");
    assert.doesNotMatch(ring().text().trim(),/%/);
});

test("primary navigation, projects, tasks and footer actions highlight the entire sidebar width",()=>{
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.match(css,/#brief-link,#supervisor-link,#system-toggle,#settings-toggle,#find-project \{[^}]*margin-inline:calc\(-1 \* var\(--inset\)\)[^}]*border-radius:0/);
    assert.match(css,/\.groups \{[^}]*margin:8px calc\(-1 \* var\(--inset\)\) 0/);
    assert.match(css,/#sidebar > button,#sidebar :is\(\.project-head,\.channel-node,#older-conversations\) \{\s*border-radius:0;/);
    assert.match(css,/&:is\(:hover,:focus-visible,:has\(:focus-visible\)\) \{background:var\(--hover\)/);
    assert.match(css,/&:is\(\[aria-current=true\],\[aria-pressed=true\]\) \{[^}]*background:var\(--current\)/);
    assert.match(css,/\.project-label\[aria-current=true\] \{color:var\(--accent\)\}/);
    assert.doesNotMatch(css,/:has\(\[aria-current=true\]\)[^{]*\{[^}]*background:var\(--current\)/);
    assert.match(css,/\.task-row:has\(>button:is\(:hover,:focus-visible\)\)>button \{background:var\(--hover\)/);
    assert.match(css,/\.task-row:has\(>button\[aria-current=true\]\)>button \{background:var\(--current\)/);
});

test("long sidebar labels stay on one line without shortening names in search or accessible text",async()=>{
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.match(css,/nav button strong,\.project-label span:first-of-type\s*\{[^}]*white-space:nowrap;[^}]*text-overflow:ellipsis/);
    const h=freshBrief(),{ids}=h;await settle();
    const title="重审 report 通用标准，隔离场景用例并逐轮独立盲测";
    const project="example/release-engineering-and-regression-testing";
    h.tasks=[{...two,status:"closed",liveness:"closed",title,projects:[project]}];
    await h.tick();
    ids.search.value="逐轮独立盲测";ids.search.oninput();
    const label=firstProject(ids).querySelector(".project-label"), row=taskRow(ids,"two");
    assert.equal(row.hidden,false);
    assert.equal(row.firstElementChild.firstElementChild.textContent,title);
    assert.ok(row.firstElementChild["aria-label"].startsWith(title));
    assert.ok(row.firstElementChild.title.startsWith(title));
    assert.ok(label["aria-label"].startsWith(project));
    assert.deepEqual(h.endpoints,[]);
});

test("50 projects are searchable by repository or task and choosing a team never reads its inbox",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=Array.from({length:50},(_,i)=>({...running,worker_messages:1,id:"task-"+i,title:"Job "+i,
        projects:["Acme/Repo-"+i],created:60-i}));
    h.tasks[49].last_exchange={at:500,sender:"inner"};
    const paths=[];
    h.channel=async url=>{paths.push(url);return channelPage("task-39");};
    h.dispatch=async url=>response({task:url.split("/").at(-1),blocks:[],todos:[]});
    await h.tick();await settle();
    const groups=ids["project-switcher"].children;
    assert.equal(groups.length,50);
    assert.match(firstProject(ids).text(),/Repo-49/);
    for (const query of ["acme/REPO-39","Job 39","task-39"]) {
        ids["project-scroll"].scrollTop=840;
        ids.search.value=query;ids.search.oninput();
        assert.equal(ids["project-scroll"].scrollTop,0);
        assert.equal(groups.filter(g=>!g.hidden).length,1);
        assert.match(groups.find(g=>!g.hidden).text(),/Repo-39/);
    }
    assert.deepEqual(paths,[]);
    ids.search.onkeydown({key:"Enter",preventDefault(){}});
    await settle();
    assert.deepEqual(paths,["/api/channel/task-39"]);
    assert.equal(ids["workspace-title"].textContent,"Acme/Repo-39");
    assert.equal(projectMembers(ids).length,50);
    assert.deepEqual(projectMembers(ids).filter(button=>button["aria-pressed"]==="true").map(button=>button.dataset.task),["task-39"]);
    ids.search.value="missing";ids.search.oninput();
    assert.equal(ids["search-empty"].hidden,false);
    await h.tick();assert.equal(ids["workspace-title"].textContent,"Acme/Repo-39");
    assert.deepEqual(h.endpoints,[]);
});

test("Enter on a task search targets only the matching project member, never a private inbox",async()=>{
    for (const width of [390,1280]) {
        const h=freshBrief(),{ids}=h,paths=[];await settle();
        h.window.innerWidth=width;h.listeners.resize();
        h.tasks=[...roomTasks.map(t=>({...t,projects:["Org/Repo"]})),
            {...running,id:"other",title:"No channel",projects:["Org/Repo"]}];
        h.channel=async(url,options)=>{
            paths.push([url,options.method||"GET"]);
            return channelPage(url.split("?")[0].split("/").at(-1));
        };
        await h.tick();
        const enter=async query=>{
            if(width===390&&!ids["task-picker"].open) ids["task-picker-toggle"].onclick();
            ids.search.value=query;ids.search.oninput();
            await ids.search.onkeydown({key:"Enter",preventDefault(){}});await settle();
        };
        await enter("second");
        assert.equal(ids["workspace-title"].textContent,"Org/Repo");
        assert.equal(projectMember(ids,"two")["aria-pressed"],"true");
        assert.equal(h.document.activeElement,ids["channel-title"]);
        assert.equal(ids["channel-compose"].hidden,true);
        await enter("TWO");
        await enter("No channel");
        assert.equal(h.document.activeElement,taskRow(ids,"other").firstElementChild);
        assert.deepEqual(paths,[["/api/channel/two","GET"],["/api/channel/two?after=0","GET"]]);
        await enter("ORG/repo");
        assert.equal(ids["channel-thread"].hidden,false);
        assert.equal(ids["task-picker"].open,false);
        assert.equal(projectMember(ids,"one")["aria-pressed"],"true");
        assert.equal(projectMember(ids,"two")["aria-pressed"],"false");
        assert.equal(paths.length,3);
        assert.deepEqual(paths.at(-1),["/api/channel/one","GET"]);
        assert.deepEqual(h.endpoints,[]);
        assert.deepEqual(h.sent,[]);
    }
});

test("returning to a team member preserves scroll and keyboard focus independently",async()=>{
    const h=freshBrief(),{ids}=h,view=ids["channel-view"];await settle();
    h.tasks=roomTasks;
    h.channel=async url=>channelPage(url.split("/").at(-1),[channelNote(1,"Earlier"),channelNote(2,"Latest")]);
    Object.assign(view,{clientHeight:300,scrollHeight:1200});
    await h.tick();await openProject(ids);
    assert.equal(ids["channel-title"].textContent,one.title);
    const second=projectMember(ids,"two");
    await second.onclick();
    assert.equal(h.document.activeElement,ids["channel-title"]);
    let prevented=false;
    ids["channel-title"].onkeydown({key:"Tab",shiftKey:true,preventDefault(){prevented=true;}});
    assert.equal(prevented,true);
    assert.equal(h.document.activeElement,second);
    view.scrollTop=118;
    await projectMember(ids).onclick();
    assert.equal(view.scrollTop,view.scrollHeight);
    await second.onclick();
    assert.equal(view.scrollTop,118);
    assert.equal(ids["channel-title"].textContent,two.title);
    assert.equal(h.document.activeElement,ids["channel-title"]);
    assert.deepEqual(h.endpoints,[]);
});

test("Briefing keeps steps in the task disclosure and separates blockers from work",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[running];
    assert.equal(ids["show-steps"],undefined);
    h.dispatch=async()=>response({task:"one",blocks:[{title:"Missing approval",reason:"Review <pending>"}],
        todos:[todo(1,"Compile"),todo(2,"Wait for permission","blocked"),todo(3,"Deploy","pending")]});
    await h.tick();await settle();
    assert.equal(ids.decisions.hidden,true);
    const list=ids["brief-tasks"];
    const blocks=list.querySelector(".brief-blocks");
    assert.match(blocks.text(),/Missing approval.*Review <pending>.*Wait for permission/);
    assert.doesNotMatch(blocks.text(),/Compile|Deploy/);
    assert.match(list.text(),/Wait for permission.*Current work.*Compile.*Deploy/);
    assert.doesNotMatch(list.querySelectorAll("summary")[0].text(),/Review <pending>|Wait for permission|Compile|Deploy/);
    assert.deepEqual(h.endpoints,[]);
});

test("Briefing keeps focus on the same task across duplicate titles, including when a worker exits",async()=>{
    const h=freshBrief(),{ids,document}=h;await settle();
    const other={...running,id:"other"};
    h.tasks=[running,other];
    h.dispatch=async url=>response({task:url.split("/").at(-1),blocks:[],todos:[]});
    const chat=()=>ids["brief-tasks"].querySelectorAll("button").find(b=>b.dataset.action==="other:read:");
    await h.tick();await settle();
    chat().focus();
    h.tasks=[running,{...other,worker_messages:1}];
    await h.tick();await settle();
    assert.equal(document.activeElement,chat());
    h.tasks=[running,{...other,liveness:"ended"}];
    await h.tick();await settle();
    assert.equal(document.activeElement,chat());
    h.tasks=[running];await h.tick();await settle();
    assert.equal(document.activeElement,ids.briefing);
    assert.deepEqual(h.endpoints,[]);
});

test("a task jumps directly to its decision without opening a conversation or sending a receipt",async()=>{
    const h=freshBrief(),{ids,document}=h;await settle();
    h.tasks=[running,{...two,status:"open"}];
    h.dispatch=async url=>response({task:url.split("/").at(-1),blocks:[],
        todos:(url.endsWith("one")?[1,2]:[3]).map(n=>todo(n,"[needs-user] Choose "+n,"blocked"))});
    await h.tick();await settle();
    const list=ids["decision-list"];
    assert.equal(ids.decisions.hidden,false);
    assert.equal(ids["decision-count"].textContent,"Needs you · 3");
    const row=ids["brief-tasks"].querySelectorAll("article")[1];
    assert.doesNotMatch(row.text(),/No other work/);
    assert.equal(list.querySelectorAll("details").length,0);
    row.querySelectorAll("button").find(b=>b.dataset.action==="two:decisions").onclick();
    assert.equal(document.activeElement,list.querySelectorAll("button")[2]);
    h.tasks=[running,{...two,status:"open",worker_messages:3}];
    await h.tick();await settle();
    assert.equal(document.activeElement,list.querySelectorAll("button")[2]);
    assert.deepEqual(h.endpoints,[]);
    assert.deepEqual(h.sent,[]);
});

test("briefing rows keep work and evidence behind a stable, keyboard-accessible summary",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const active=ids["brief-tasks"];
    h.tasks=[running,{...two,status:"open",liveness:"ended"}];
    h.dispatch=async url=>url.endsWith("one") ? response({task:"one",blocks:[],todos:[
        todo(1,"[ongoing] Monitor feed"),todo(2,"Latest result","done")],
        queue:{issues:{},at:1,repo:"sample/repo"}}) :
        response({task:"two",blocks:[{title:"External dependency"}],todos:[]});
    await h.tick();await settle();
    const panel=()=>active.querySelectorAll("details")[0];
    const summary=()=>panel().firstElementChild;
    assert.equal(active.querySelectorAll("article").length,2);
    assert.equal(panel().open,false);
    assert.match(summary().text(),/<sample>.*1 done.*Running.*Ongoing/);
    assert.doesNotMatch(summary().text(),/Monitor feed|Latest result|sample\/repo|lessons/i);
    assert.match(panel().text(),/Monitor feed.*Latest result.*sample\/repo/);
    assert.match(active.querySelectorAll("summary")[1].text(),/Exited · 1 block/);
    const previous=panel();
    previous.open=true;summary().focus();
    h.tasks=[{...running,worker_messages:3}];
    await h.tick();await settle();
    assert.notEqual(panel(),previous);
    assert.equal(panel().open,true);
    assert.equal(h.document.activeElement,summary());
    assert.deepEqual(h.endpoints,[]);
});

test("briefing shows all decisions and full questions without hiding any reply actions",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[running,{...two,status:"open"}];
    const question="Approve "+"this change ".repeat(30)+"today?";
    h.dispatch=async url=>url.endsWith("two") ? response({task:"two",blocks:[],
        todos:[question,"Which branch?","Proceed?","When?"].map((q,i)=>todo(i+1,"[needs-user] "+q,"blocked"))}) :
        response({task:"one",blocks:[],todos:[todo(1,"Other work")]});
    await h.tick();await settle();
    const list=ids["decision-list"];
    assert.equal(ids["decision-label"].textContent,"Needs you · 4");
    assert.equal(list.children.length,4);
    assert.equal(list.querySelectorAll("details").length,0);
    assert.ok(list.firstElementChild.text().includes(question));
    assert.match(list.text(),/Proceed.*When/);
    assert.equal(list.querySelectorAll("button").length,4);
    const top=ids["brief-tasks"].querySelectorAll("summary")[0].text();
    assert.match(top,/Second.*Needs you/);
    assert.doesNotMatch(top,/Approve|Proceed|Which branch/);
    assert.deepEqual(h.endpoints,[]);
});

test("a withheld blocker leaves decision coverage uncertain without inventing a question",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[running];
    h.dispatch=async url=>url.endsWith("one") ?
        response({task:"one",blocks:[],todos:[todo(1,"Content withheld","blocked")]}) :
        response({task:"two",blocks:[],todos:[todo(2,"[needs-user] Ship?","blocked")]});
    await h.tick();await settle();
    assert.match(ids["decision-list"].text(),/Decision status incomplete/);
    assert.equal(ids["decision-list"].querySelectorAll("button").length,0);
    h.tasks=[running,{...two,status:"open"}];
    await h.tick();await settle();
    assert.equal(ids["decision-label"].textContent,"Needs you · 1 (partial)");
    assert.equal(ids["decision-list"].querySelectorAll("button").length,1);
    assert.deepEqual(h.endpoints,[]);
});

test("only a sole outstanding item can supply the task estimate",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const future=new Date(Date.now()+91*60000).toISOString().slice(0,16)+"Z";
    h.tasks=[running,{...two,status:"open"},{...running,id:"three"},{...running,id:"four"}];
    const plans={
        one:[todo(1,"[eta:"+future+"] Publish"),todo(2,"Build","done")],
        two:[todo(1,"[eta:"+future+"] Test"),todo(2,"Deploy","pending")],
        three:[todo(1,"[eta:2020-01-01T07:00Z] Late")],
        four:[todo(1,"[wait-ci] Build","blocked")]
    };
    h.dispatch=async url=>{
        const task=url.split("/").at(-1);
        return response({task,blocks:[],todos:plans[task]});
    };
    await h.tick();await settle();
    const rows=ids["brief-tasks"].querySelectorAll("summary").map(row=>row.text());
    assert.match(rows[0],/~1h \d+m left/);
    assert.doesNotMatch(rows[1],/No estimate|left/);
    assert.match(rows[2],/Estimate expired/);
    assert.match(rows[3],/Waiting for CI/);
});

test("a fresh briefing lists open work, separates decisions, and never acknowledges unread replies",async()=>{
    const tab=new Map(),h=freshBrief(tab),{ids}=h;await settle();
    const queries=[];
    h.tasks=[running,{...two,status:"open",liveness:"ended"},{...two,id:"three",status:"closed"}];
    h.dispatch=async(url,options)=>{
        queries.push(url); assert.equal(options.headers["X-Autopilot-Console"],"1");
        if(url.endsWith("two")) return response({task:"two",todos:[],blocks:[{title:"External dependency"}]});
        return response({task:"one",todos:[todo(1,"[needs-user] Ship #9?","blocked",["#9"]),
            todo(2,"Unrelated blocker","blocked"),todo(3,"[ongoing] Monitor queue"),
            todo(4,"Cancelled","cancelled"),todo(5,"<last done>","done")],blocks:[],
            queue:{issues:{},repo:"org/repo",at:10}});
    };
    await h.tick();await settle();
    assert.deepEqual(queries,["/api/dispatch/one","/api/dispatch/two"]);
    assert.deepEqual(h.endpoints,[]);
    assert.match(ids["decision-list"].text(),/Ship #9/);
    assert.doesNotMatch(ids["decision-list"].text(),/Unrelated blocker|External dependency/);
    assert.match(ids["brief-tasks"].text(),/1 unresolved block.*External dependency/);
    const list=ids["brief-tasks"];
    assert.match(list.text(),/1\/3 done.*1 cancelled.*Unrelated blocker.*Ongoing.*<last done>.*0 open issues/);
    assert.doesNotMatch(list.text(),/\[ongoing\]|Ship #9/);
    await h.tick();assert.equal(queries.length,2);
    firstProject(ids).querySelector(".project-caret").onclick();
    h.listeners.pagehide();
    const restored=freshBrief(tab);await settle();
    restored.tasks=[running];await restored.tick();
    assert.equal(projectTasks(restored.ids).hidden,false);
    firstProject(restored.ids).querySelector(".project-caret").onclick();
    await restored.tick();assert.equal(projectTasks(restored.ids).hidden,true);
});

test("briefing inspection is read-only, explicit conversation exits Details, and Reply keeps drafts",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[running];
    const plan={task:"one",todos:[todo(7,"[needs-user] Choose","blocked")],blocks:[]};
    h.dispatch=async()=>response(plan);
    h.topics=async()=>response({task:"one",messages:[],more:false});
    await h.tick();await settle();
    const buttons=()=>ids["brief-tasks"].querySelectorAll("button");
    buttons().find(button=>button.dataset.action==="one:inspect:").onclick();await settle();
    assert.equal(ids.inspector.open,true);
    assert.deepEqual(h.endpoints,["/api/preview/one"]);
    ids["brief-link"].onclick();await settle();
    buttons().find(button=>button.dataset.action==="one:read:").onclick();await settle();
    assert.equal(ids.inspector.open,false);
    assert.equal(h.endpoints.at(-1),"/api/messages/one");
    ids["brief-link"].onclick();await settle();
    const reply=()=>ids["decision-list"].querySelectorAll("button")[0].onclick();
    reply();await settle();assert.equal(ids.draft.value,"[topic:todo-7] ");
    assert.equal(h.document.activeElement,ids.draft);
    ids.draft.value="existing draft";ids.draft.oninput();ids.priority.value="urgent";
    ids["brief-link"].onclick();await settle();reply();await settle();
    assert.equal(ids.draft.value,"existing draft");assert.equal(ids.priority.value,"urgent");
    assert.deepEqual(h.sent,[]);
});

test("briefing hides ratios for multiple monitors, inactive sessions and cancelled history",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=[running];
    const todos=[todo(1,"Last change","done"),todo(2,"[ongoing] Watch issues"),
        {...todo(3,"Watch builds"),ongoing:true}];
    h.dispatch=async()=>response({task:"one",blocks:[],todos});
    const title=()=>ids["brief-tasks"].querySelectorAll("summary")[0].text();
    await h.tick();await settle();
    assert.match(title(),/1 done.*Ongoing/);
    h.tasks=[{...running,liveness:"ended"}];
    await h.tick();await settle();
    assert.match(title(),/1 done · 2 ongoing/);
    todos[1].status=todos[2].status="cancelled";
    h.tasks=[{...running,liveness:"ended",worker_messages:1}];
    await h.tick();await settle();
    assert.match(title(),/1 done · 2 cancelled/);
    assert.doesNotMatch(title(),/1\/3/);
});

test("time left needs an explicit future UTC estimate, stale and open-ended work remain distinct",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=[running];
    const future=new Date(Date.now()+91*60000).toISOString().slice(0,16)+"Z";
    h.dispatch=async()=>response({task:"one",blocks:[],todos:[
        todo(1,"[progress:2/3] [eta:"+future+"] Build"),
        todo(2,"[eta:2020-01-01T07:00Z] Old"),todo(3,"[eta:2032-02-31T02:00Z] Invalid"),
        todo(4,"[wait-ci] Check","blocked"),todo(5,"[ongoing] Watch"),todo(6,"Waiting","pending")]});
    await h.tick();await settle();
    const list=ids["brief-tasks"];
    assert.match(list.text(),/2\/3.*~1h \d+m left/);
    assert.match(list.text(),/Old.*Estimate expired/);
    assert.match(list.text(),/Invalid/);
    assert.doesNotMatch(list.text(),/No estimate/);
    assert.match(list.text(),/Waiting for CI/);
    assert.equal(list.querySelectorAll("details").length,1);
    assert.doesNotMatch(list.text(),/eta:|progress:/);
});

test("Briefing reports delivery and criterion gaps without equating lesson activity or a merge with acceptance",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const retro={sample:10,closed:25,needed:true,at:20,avoided:2,hits:13,repeated:1};
    h.tasks=()=>({tasks:[running],retro});
    const plan={task:"one",blocks:[],todos:[],compounding:{started:2,applied:1,avoided:2},
        pr:{topic:"#89",state:"MERGED",at:5},acceptance:{round:1,items:[
            {criterion:"Tests",report:JSON.stringify({scope:"round",status:"met",evidence:"CI passed"})},
            {criterion:"Release",report:JSON.stringify({scope:"round",status:"unmet",gap:"Publish package"})},
            {criterion:"Docs",report:JSON.stringify({scope:"round",status:"met"})}]}};
    h.dispatch=async()=>response(plan);
    await h.tick();await settle();
    assert.match(ids["brief-tasks"].text(),/PR #89 merged · 1\/3 criteria met · Publish package/);
    assert.doesNotMatch(ids["brief-tasks"].text(),/Retrospective|Compounding|avoided|lessons|Scripts in prompts|All criteria met/i);
    assert.doesNotMatch(html,/learning-summary|review-results|health-compounding/);
    plan.acceptance.items=[{criterion:"Release"}];
    plan.pr=null;
    h.tasks=()=>({tasks:[{...running,title:"Review changes"}]});
    await h.tick();await settle();
    assert.doesNotMatch(ids["brief-tasks"].text(),/criterion met|criteria met/);
});

test("a late plan cannot restore a removed task, failed decision history stays visibly incomplete",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    let finish;
    h.dispatch=async url=>url.endsWith("one")?new Promise(resolve=>finish=resolve):
        response({task:"two",todos:[todo(1,"External block","blocked",["#4"])],blocks:[]});
    h.topics=async()=>({ok:false});
    h.tasks=[running];await h.tick();
    h.tasks=[{...two,status:"open"}];await h.tick();await settle();
    finish(response({task:"one",blocks:[],todos:[todo(1,"[needs-user] Old","blocked")]}));await settle();
    assert.match(ids["brief-notice"].text(),/unavailable/);
    assert.match(ids["decision-list"].text(),/incomplete/);
    assert.match(ids["brief-tasks"].text(),/Second.*External block/);
    assert.doesNotMatch(ids["decision-list"].text(),/Old/);
    assert.deepEqual(h.endpoints,[]);
});

test("a slow legacy decision lookup never holds up progress or explicit decisions",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=[running];
    const plan={task:"one",todos:[todo(1,"[needs-user] Choose size","blocked"),
        todo(2,"Format #42","blocked",["#42"]),todo(3,"Publish","done")],blocks:[]};
    h.dispatch=async()=>response(plan);
    let finish;
    h.topics=async()=>new Promise(resolve=>finish=resolve);
    await h.tick();await settle();
    assert.match(ids["brief-tasks"].text(),/1\/3 done.*Format #42/);
    assert.match(ids["decision-list"].text(),/Choose size/);
    const note=(id,text)=>({id,text,sender:"supervisor",receiver:"user",topics:["#42"]});
    finish(response({task:"one",messages:[note(1,"Do you approve the format for #42?"),
        note(2,"#42 still awaiting your decision.")]}));
    await settle();
    assert.match(ids["decision-list"].text(),/Choose size.*Do you approve/);
    assert.equal(ids["decision-list"].children.length,2);
    // A fresh heartbeat must not remove a verified decision while history loads.
    h.tasks=[{...running,worker_messages:4}];
    await h.tick();await settle();
    assert.equal(ids["brief-notice"].textContent,"");
    assert.match(ids["decision-list"].text(),/Choose size.*Do you approve/);
    finish(response({task:"one",messages:[{id:3,text:"Yes",sender:"user",topics:["#42"]}]}));
    await settle();
    assert.doesNotMatch(ids["decision-list"].text(),/Do you approve/);
    assert.deepEqual(h.endpoints,[]);
});

const channelNote=(id,text,sender="inner")=>({id,text,sender,at:100+id});
const roomTasks=[{...running,worker_messages:240},{...two,status:"open",liveness:"ended",worker_messages:1}];
const channelPage=(task,messages=[],more=false)=>response({task,messages,more});
const projectMembers=ids=>ids["project-switcher"].querySelectorAll("button").filter(button=>button.className==="channel-node");
function projectMember(ids,task="one",slot="") {
    const found=projectMembers(ids).filter(button=>button.dataset.task===task && button.dataset.slot===String(slot));
    assert.equal(found.length,1,"Expected one member for "+task+" / "+(slot||"worker"));
    return found[0];
}

const promptPage=(task,text,options={})=>response({task,text,command:"/goal",file_backed:false,submitted:true,...options});

test("Briefing and Details render the initial prompt as safe Markdown on demand without a read receipt",async()=>{
    const tab=new Map(),h=freshBrief(tab),{ids}=h,reads=[];await settle();
    const source=["## Initial","**Scope** <img src=x>","- [link](https://example.org)","- [unsafe](javascript:bad)",
        "![tracker](https://example.org/image)","~~~html","<script>**literal**</script>","~~~"].join("\n");
    h.tasks=[{...running,unread:3}];
    h.dispatch=async()=>response({task:"one",blocks:[],todos:[]});
    h.topics=async()=>response({task:"one",messages:[],more:false});
    h.prompt=async(url,options)=>{
        reads.push([url,options.method||"GET",options.headers["X-Autopilot-Console"],options.cache]);
        return promptPage("one",source,{command:reads.length===1?"/goal":""});
    };
    await h.tick();await settle();
    const panel=ids["brief-tasks"].querySelectorAll("details").find(d=>d.dataset.key==="task:one");
    panel.open=true;
    assert.deepEqual(reads,[]);
    const dialog=ids["prompt-dialog"],text=ids["prompt-text"],copy=ids["prompt-copy"];
    await panel.querySelector(".brief-prompt").onclick();await settle();
    const request=["/api/prompt/one","GET","1","no-store"];
    assert.deepEqual(reads,[request]);
    assert.ok(dialog.open && dialog.modal);
    const toggle=ids["prompt-source"];
    assert.equal(toggle.hidden,false);
    assert.match(ids["prompt-status"].textContent,/\/goal/);
    assert.equal(text.querySelectorAll("h2")[0].text().trim(),"Initial");
    assert.equal(text.querySelectorAll("strong").length,1);
    assert.equal(text.querySelectorAll("li").length,2);
    assert.deepEqual(text.querySelectorAll("a").map(a=>a.href),["https://example.org/"]);
    assert.equal(text.querySelectorAll("img").length+text.querySelectorAll("script").length,0);
    assert.equal(text.querySelectorAll("code")[0].textContent,"<script>**literal**</script>");
    toggle.onclick();
    assert.equal(toggle["aria-pressed"],"true");
    assert.equal(text.firstElementChild.textContent,"/goal "+source);
    toggle.onclick();
    assert.equal(toggle["aria-pressed"],"false");
    assert.equal(text.querySelectorAll("h2").length,1);
    assert.equal(copy.querySelector(".copy-source")["aria-label"],"Copy initial prompt");
    await copy.querySelector(".copy-source").onclick();
    assert.equal(h.copied,"/goal "+source);
    await h.tick();await settle();
    assert.deepEqual(reads,[request]);
    assert.deepEqual(h.endpoints,[]);
    ids["prompt-close"].onclick();await settle();
    assert.equal(dialog.open,false);
    assert.equal(text.textContent,"");
    assert.equal(copy.children.length,0);
    ids["brief-tasks"].querySelectorAll("button").find(b=>b.dataset.action==="one:inspect:").onclick();await settle();
    assert.equal(ids.inspector.open,true);
    assert.deepEqual(reads,[request]);
    const overview=html.slice(html.indexOf('id="overview"'),html.indexOf('id="topic-bar"'));
    assert.match(overview,/<button [^>]*id="task-prompt"/);
    await ids["task-prompt"].onclick();await settle();
    assert.deepEqual(reads,[request,request]);
    assert.equal(text.querySelectorAll("h2").length,1);
    toggle.onclick();
    assert.equal(text.firstElementChild.textContent,source);
    assert.deepEqual(h.endpoints,["/api/preview/one"]);
    assert.deepEqual(h.sent,[]);
    h.listeners.pagehide();
    assert.equal(dialog.open,false);
    assert.equal(text.textContent,"");
    assert.equal(copy.children.length,0);
    assert.equal(text.children.length,0);
    assert.equal(toggle.hidden,true);
    assert.equal(toggle.onclick,null);
    assert.doesNotMatch(JSON.stringify([...tab,h.saved]),/\*\*Scope\*\*/);
});

test("initial prompts format only a recognized final quality bar and copy the exact dispatch",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[running];await h.tick();await settle();
    const button=ids["brief-tasks"].querySelector(".brief-prompt"),body=ids["prompt-text"];
    const bar={deliverable:"**Report**",minimum:"No failures",comparison:"Benchmark",
        criteria:["First","Second"],sources:[{kind:"benchmark",reference:"A",observation:"Measured",
            comparable_because:"Same load",adoption:"Widespread"}]};
    const footer="- Frozen quality bar: "+JSON.stringify(bar);
    let source="## Acceptance criteria\n- Verify\n"+footer;
    h.prompt=async()=>promptPage("one",source);
    await button.onclick();await settle();
    assert.equal(body.querySelectorAll("li").length,3);
    assert.equal(body.querySelectorAll("strong").length,1);
    assert.match(body.querySelector(".prompt-bar").text(),/Report.*No failures.*Benchmark.*First.*Second.*Widespread.*Same load/s);
    assert.doesNotMatch(body.text(),/"criteria"/);
    await ids["prompt-copy"].querySelector(".copy-source").onclick();
    assert.equal(h.copied,"/goal "+source);
    ids["prompt-close"].onclick();
    for(const raw of ["~~~\n"+footer+"\n~~~","~~~\n"+footer,footer+" extra",
        footer+"\n- More",footer.replace('{"deliverable"','{"extra":2,"deliverable"')]){
        source=raw;
        await button.onclick();await settle();
        assert.equal(body.querySelector(".prompt-bar"),null);
        assert.match(body.text(),/"criteria"/);
        ids["prompt-close"].onclick();
    }
});

test("a late shared prompt cannot replace another task's file-backed, unconfirmed dispatch",async()=>{
    const h=freshBrief(),{ids}=h,paths=[];await settle();
    h.tasks=roomTasks;
    h.channel=async url=>channelPage(url.split("/").at(-1));
    let release,signal;
    h.prompt=(url,options)=>{
        paths.push(url);
        if (url.endsWith("one")) {
            signal=options.signal;
            return new Promise(resolve=>release=resolve);
        }
        return promptPage("two","Full second brief",{file_backed:true,submitted:false});
    };
    await h.tick();await openProject(ids);await settle();
    assert.deepEqual(paths,[]);
    const pending=ids["channel-prompt"].onclick();
    assert.equal(ids["prompt-dialog"].open,true);
    await projectMember(ids,"two").onclick();await settle();
    assert.equal(signal.aborted,true);
    assert.equal(ids["prompt-dialog"].open,false);
    await ids["channel-prompt"].onclick();await settle();
    assert.deepEqual(paths,["/api/prompt/one","/api/prompt/two"]);
    release(promptPage("one","Obsolete first brief"));await pending;await settle();
    assert.equal(ids["prompt-text"].text().trim(),"Full second brief");
    assert.match(ids["prompt-status"].text(),/file/i);
    assert.match(ids["prompt-status"].text(),/unconfirmed/i);
    await ids["prompt-copy"].querySelector(".copy-source").onclick();
    assert.equal(h.copied,"Full second brief");
    ids["prompt-dialog"].close();await settle();
    assert.equal(ids["prompt-text"].textContent,"");
    assert.equal(ids["prompt-copy"].children.length,0);
    assert.deepEqual(h.endpoints,[]);
    assert.deepEqual(h.sent,[]);
});

test("missing, mismatched and failed prompt reads expose neither prompt text nor copy actions",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[roomTasks[0]];
    h.channel=async()=>channelPage("one");
    await h.tick();await openProject(ids);await settle();
    for(const [result,status] of [[promptPage("one",null),/no initial prompt/i],
        [promptPage("two","Wrong task"),/unavailable/i],[promptPage("one",{}),/unavailable/i],
        [{ok:false},/unavailable/i]]) {
        h.prompt=async()=>result;
        await ids["channel-prompt"].onclick();await settle();
        assert.match(ids["prompt-status"].text(),status);
        assert.equal(ids["prompt-text"].textContent,"");
        assert.equal(ids["prompt-copy"].children.length,0);
        ids["prompt-close"].onclick();await settle();
    }
    assert.deepEqual(h.endpoints,[]);
});

test("a project without a worker channel only toggles its tasks and never reads a private inbox",async()=>{
    const h=freshBrief(),{ids}=h,requests=[];await settle();
    h.tasks=[running,{...two,status:"closed",worker_messages:20,liveness:"closed"}];
    h.channel=async url=>{requests.push(url);return channelPage("one");};
    await h.tick();await settle();
    const label=firstProject(ids).querySelector(".project-label");
    assert.equal(projectMembers(ids).length,0);
    for (const expanded of [true,false]) {
        await label.onclick();await settle();
        assert.equal(projectTasks(ids).hidden,!expanded);
        assert.equal(label["aria-expanded"],String(expanded));
        assert.equal(ids.channels.hidden,true);
        assert.equal(ids.briefing.hidden,false);
    }
    assert.deepEqual(requests,[]);
    assert.deepEqual(h.endpoints,[]);
});

test("the sidebar alone opens workers and assistants on desktop and phone without touching private replies",async()=>{
    for (const width of [390,1280]) {
        const h=freshBrief(),{ids}=h,paths=[],team=projectTeam();await settle();
        h.window.innerWidth=width;h.listeners.resize();
        const nav=()=>{if(width===390) ids["task-picker-toggle"].onclick();};
        const unavailable={...running,id:"offline",projects:team.projects,title:"Not launched",liveness:"not launched",worker_messages:null};
        h.tasks=[unavailable,team];
        h.channel=async url=>{paths.push(url);return channelPage("one",[channelNote(4,"Shared only")]);};
        h.assistant=async url=>{paths.push(url);return response({task:"one",...team.assistants[1],answer:"Second result"});};
        await h.tick();await settle();nav();
        const caret=firstProject(ids).querySelector(".project-caret");
        for (const expanded of [true,false]) {
            caret.onclick();
            assert.equal(projectTasks(ids).hidden,!expanded);
            assert.equal(caret["aria-expanded"],String(expanded));
            assert.equal(ids["task-picker"].open,width===390);
            assert.deepEqual(paths,[]);
        }
        await openProject(ids);await settle();
        assert.equal(projectTasks(ids).hidden,false);
        assert.equal(ids["task-picker"].open,false);
        assert.equal(ids["workspace-title"].textContent,"org/alpha");
        assert.equal(ids["channel-title"].textContent,team.title);
        assert.equal(h.document.activeElement,ids["channel-title"]);
        assert.match(ids["channel-log"].text(),/Shared only/);
        assert.equal(ids["channel-compose"].hidden,true);
        assert.equal(projectMembers(ids).length,3);
        assert.equal(projectMember(ids)["aria-pressed"],"true");
        assert.deepEqual(paths,["/api/channel/one"]);
        nav();await projectMember(ids,"one",2).onclick();await settle();
        assert.equal(ids["task-picker"].open,false);
        assert.equal(ids["channel-title"].textContent,team.title);
        assert.equal(h.document.activeElement,ids["channel-title"]);
        assert.match(ids["channel-log"].text(),/Second result/);
        assert.doesNotMatch(ids["channel-log"].text(),/Shared only/);
        assert.deepEqual(paths,["/api/channel/one","/api/assistant/one?slot=2"]);
        assert.deepEqual(h.endpoints,[]);
        assert.deepEqual(h.sent,[]);
        nav();taskRow(ids,"one").firstElementChild.onclick();await settle();
        assert.equal(ids.channels.hidden,true);
        assert.equal(ids["task-picker"].open,false);
        assert.deepEqual(h.endpoints,["/api/messages/one"]);
    }
});

test("a member selected from Briefing opens its own shared thread without loading the default worker",async()=>{
    const h=freshBrief(),{ids}=h,paths=[];await settle();
    h.tasks=roomTasks;
    h.channel=async url=>{paths.push(url);return channelPage("two",[channelNote(9,"Only the second thread")]);};
    await h.tick();await settle();
    const caret=firstProject(ids).querySelector(".project-caret");
    caret.onclick();
    await projectMember(ids,"two").onclick();await settle();
    assert.deepEqual(paths,["/api/channel/two"]);
    assert.equal(ids["workspace-title"].textContent,"Unassigned");
    assert.equal(ids["channel-title"].textContent,two.title);
    assert.equal(projectMember(ids,"two")["aria-pressed"],"true");
    caret.onclick();
    assert.equal(projectTasks(ids).hidden,true);
    assert.match(ids["channel-log"].text(),/Only the second thread/);
    assert.equal(ids["channel-thread"].hidden,false);
    caret.onclick();
    assert.equal(projectTasks(ids).hidden,false);
    assert.equal(projectMember(ids,"two")["aria-pressed"],"true");
    assert.deepEqual(paths,["/api/channel/two"]);
    assert.deepEqual(h.endpoints,[]);
});

test("an initially empty project conversation polls after zero instead of taking a new tail page",async()=>{
    const h=freshBrief(),{ids}=h,paths=[];await settle();
    h.tasks=[{...running,worker_messages:0}];
    h.channel=async url=>{
        paths.push(url);
        return channelPage("one",url.endsWith("?after=0")?[channelNote(75,"First reply")]:[]);
    };
    await h.tick();await openProject(ids);await settle();
    for (const id of ["channel-graph","channel-map","channel-back","worker-count"]) assert.equal(ids[id],undefined);
    assert.equal(projectMembers(ids).length,1);
    assert.equal(projectMember(ids)["aria-pressed"],"true");
    assert.equal(ids["channel-thread"].hidden,false);
    assert.equal(ids["channel-log"].children.length,0);
    await h.tick();await settle();
    assert.deepEqual(paths,["/api/channel/one","/api/channel/one?after=0"]);
    assert.match(ids["channel-log"].text(),/First reply/);
    assert.deepEqual(h.endpoints,[]);
});

test("project assessments group adjacent verdicts by round and keep the original for copy",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=[roomTasks[0]];
    const report=(id,round,n,fields)=>({...channelNote(id,"[acceptance:"+round+":"+n+"] "+
        JSON.stringify({scope:"round",...fields}),"supervisor"),at:898+id});
    const notes=[report(1,5,1,{status:"met",evidence:"[topic:report-general-0101] Verified."}),
        report(2,5,2,{status:"unverified",pending:"[topic:#307] Review the report."}),
        report(3,5,3,{status:"unmet",gap:"Label mismatch.",fix:"Use the original.",retest:"Compare."}),
        report(4,6,1,{status:"met",evidence:"One passed."}),
        {...channelNote(5,"Working."),at:903},report(6,6,2,{status:"met"}),
        {...channelNote(7,"[acceptance:6:3] "+JSON.stringify({scope:"round",status:"met",evidence:"Worker claim"})),at:905}];
    h.channel=async()=>channelPage("one",notes);
    await h.tick();await openProject(ids);await settle();
    const log=ids["channel-log"],rows=log.children;
    assert.deepEqual(rows.map(r=>r.dataset.follow),["false","true","true","false","false","false","false"]);
    assert.match(rows[0].querySelector(".message-break").text(),/Acceptance · Round 5/);
    assert.equal(rows[1].querySelector(".message-break"),null);
    assert.equal(rows[1].dataset.sameTime,"false");
    assert.equal(rows[2].dataset.sameTime,"true");
    assert.match(rows[3].querySelector(".message-break").text(),/Round 6/);
    assert.match(rows[5].querySelector(".message-break").text(),/Round 6/);
    assert.match(rows[0].text(),/Criterion 1 · Met.*Verified/s);
    assert.match(rows[1].text(),/Unverified.*Review the report/s);
    assert.equal(log.querySelectorAll("details").length,0);
    assert.match(rows[2].text(),/Unmet.*Label mismatch.*Remedy.*Use the original.*Recheck.*Compare/s);
    assert.match(rows[5].text(),/Unverified/);
    assert.equal(rows[6].querySelector(".assessment"),null);
    for (const row of rows.slice(0,6)) assert.doesNotMatch(row.text(),/\[acceptance:|\[topic:|"scope"/);
    await rows[0].querySelector(".copy-source").onclick();
    assert.equal(h.copied,notes[0].text);
    assert.deepEqual(h.endpoints,[]);
});

test("direct chat presents tagged assessments without granting a PR or malformed record a round verdict",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.supervisor={state:"running"};
    const scoped="[topic:#7] [acceptance:2:1] "+JSON.stringify({scope:"pr",status:"met",evidence:"PR only."});
    const claim="[acceptance:2:3] "+JSON.stringify({scope:"round",status:"met",evidence:"Untrusted"});
    const send=(id,content,sender="supervisor")=>({id,sender,content,created_at:id});
    h.chat["@supervisor"]=[send(1,scoped),send(2,"[acceptance:2:2] {invalid"),send(3,claim,"user"),
        send(4,"Quoted prefix [acceptance:2:3]"),send(5,"[decision] [topic:#7] Release today?")];
    await h.tick();await ids["supervisor-link"].onclick();await settle();
    const rows=ids.messages.children;
    assert.match(rows[0].text(),/#7.*Unverified.*PR only/s);
    assert.match(rows[1].text(),/Unverified/);
    for(const row of rows.slice(0,2))assert.doesNotMatch(row.text(),/\[acceptance:|"scope"|invalid|· Met/);
    assert.equal(rows[2].querySelector(".assessment"),null);
    assert.ok(rows[2].text().includes(claim));
    assert.match(rows[3].text(),/Quoted prefix \[acceptance:2:3\]/);
    assert.match(rows[4].text(),/Decision.*Release today/s);
    assert.doesNotMatch(rows[4].text(),/\[topic:|\[decision\]/);
    await rows[0].querySelector(".copy-source").onclick();
    assert.equal(h.copied,scoped);
});

test("routine capacity directives are compact events with an exact copy source and no disclosures",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=[roomTasks[0]];
    const order=(id,workload,delay,sender="supervisor")=>({
        ...channelNote(id,"[capacity:123456789012345678901234567890ab] Workload instruction "+id,sender),
        workload,delay,priority:2
    });
    const notes=[order(1,"hold"),order(2,"serial"),order(3,"release",60),order(4,"custom"),
        order(5,"release"),order(6,undefined),order(7,"release",60,"user"),order(8,"hold",0,"inner")];
    h.channel=async()=>channelPage("one",notes);
    await h.tick();await openProject(ids);await settle();
    const rows=ids["channel-log"].children;
    assert.equal(rows.length,notes.length);
    const summaries=["Pause new heavy jobs","One heavy job at a time, single-threaded","Resume heavy work gradually after 60s"];
    for (const [i,row] of rows.entries()) {
        const detail=row.querySelector(".workload");
        if (i<summaries.length) {
            assert.equal(detail?.tagName,"P");
            assert.equal(detail.text(),"Supervisor · "+summaries[i]);
            assert.equal(row.querySelectorAll("details").length,0);
            assert.equal(row.querySelectorAll("time").length,1);
            assert.doesNotMatch(row.text(),/\[capacity:|Workload instruction|Drain your inbox|AP progress/);
        } else {
            assert.equal(detail,null);
            assert.match(row.text(),/Workload instruction/);
        }
        await row.querySelector(".copy-source").onclick();
        assert.equal(h.copied,notes[i].text);
    }
    // The same event in Activity never exposes the machine instructions inline.
    let messages=[{...notes[0],receiver:"inner"}];
    h.activity=async()=>response({task:"one",messages,todos:[],obstacles:[],more:false});
    await taskRow(ids,"one").firstElementChild.onclick();await settle();
    await ids["show-activity"].onclick();
    const list=ids["activity-list"],pause=list.querySelector(".workload");
    assert.match(pause.text(),/Pause new heavy jobs/);
    messages=[{...notes[2],receiver:"inner"}];
    await h.tick();await settle();
    assert.match(list.text(),/Resume heavy work gradually after 60s.*Pause new heavy jobs/s);
    assert.equal(list.querySelectorAll("details").length,0);
    assert.doesNotMatch(list.text(),/Workload instruction/);
    await list.querySelector(".copy-source").onclick();
    assert.equal(h.copied,notes[2].text);
});

test("workload history keeps every event visible when older events are loaded",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=[roomTasks[0]];
    const prefix="[capacity:123456789012345678901234567890ab] ";
    const order=id=>({...channelNote(id,prefix+"Standard instruction "+id,"supervisor"),workload:"hold"});
    const reply=id=>channelNote(id,prefix+"applied jobs=0");
    const pages=[channelPage("one",[order(2),reply(3),order(4),channelNote(5,prefix+"blocked jobs=0 Reason"),
        order(6),reply(7),order(8)],true),channelPage("one",[order(1)])];
    h.channel=async()=>pages.shift();
    await h.tick();await openProject(ids);await settle();
    const log=ids["channel-log"],visible=()=>log.children.filter(row=>!row.hidden).map(row=>row.dataset.message);
    assert.deepEqual(visible(),[2,3,4,5,6,7,8]);
    assert.match(log.children[3].text(),/Reason/);
    await ids["channel-older"].onclick();
    assert.deepEqual(visible(),[1,2,3,4,5,6,7,8]);
    assert.equal(log.querySelector(".workload-history"),null);
    assert.equal(log.children[0].querySelector(".message-break").getAttribute("role"),"heading");
});

test("only bare worker confirmations become events, preserving blockers and additional updates",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=[roomTasks[0]];
    const prefix="[capacity:123456789012345678901234567890ab] ";
    const messages=["applied jobs=0","applied jobs=1 [topic:#302] CI failed","blocked jobs=0 Waiting for review",
        "applied jobs=1","applied jobs=0"].map((text,i)=>({...channelNote(i+1,prefix+text,i===4?"user":"inner"),
        priority:i===3?3:1}));
    h.channel=async()=>channelPage("one",messages);
    await h.tick();await openProject(ids);await settle();
    const rows=ids["channel-log"].children;
    assert.equal(rows[0].querySelector(".workload").text(),"Worker · Confirmed · 0 heavy jobs");
    await rows[0].querySelector(".copy-source").onclick();
    assert.equal(h.copied,prefix+"applied jobs=0");
    assert.match(rows[1].text(),/#302.*CI failed/s);
    assert.match(rows[2].text(),/Blocked.*Waiting for review/s);
    assert.match(rows[3].text(),/Urgent/);
    for(const row of rows.slice(1)) assert.equal(row.querySelector(".workload"),null);
});

test("a worker capacity report keeps its outcome, load, topic and exact copy source",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=[roomTasks[0]];
    const source="[capacity:123456789012345678901234567890ab] blocked jobs=2 [topic:#7] Build still running.";
    h.channel=async()=>channelPage("one",[channelNote(1,source)]);
    await h.tick();await openProject(ids);await settle();
    const row=ids["channel-log"].children[0];
    assert.match(row.text(),/Workload.*Blocked.*2 heavy jobs.*#7.*Build still running/s);
    assert.doesNotMatch(row.text(),/\[capacity:|\[topic:/);
    await row.querySelector(".copy-source").onclick();
    assert.equal(h.copied,source);
});

test("activity shows the verdict with its evidence and formats agent and task updates",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const report="[acceptance:5:2] "+JSON.stringify({scope:"round",status:"unmet",gap:"Fix the title.",
        evidence:"[topic:#25] Title missing.",fix:"Restore it."});
    const messages=[{id:3,text:report,at:3,sender:"supervisor",receiver:"inner"},
        {id:2,text:"**Checked**",at:2,sender:"inner",receiver:"supervisor"}];
    h.activity=async()=>response({task:"one",messages,todos:[
        {id:1,status:"blocked",at:1,text:"[owner:worker] [needs-user] Approve release"}],obstacles:[],more:false});
    await h.tick();await ids["show-activity"].onclick();
    const list=ids["activity-list"];
    assert.match(list.text(),/Round 5.*Unmet.*Fix the title.*Title missing.*Restore it.*Checked.*Approve release/s);
    assert.doesNotMatch(list.text(),/\[acceptance:|"scope"|\[topic:|\*\*|\[owner:|\[needs-user\]/);
    assert.equal(list.querySelectorAll("details").length,0);
});

test("channel and activity keep masked reports separate and only link intact destinations",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=[roomTasks[0]];
    const text="[topic:build] **Passed** [run](https://example.org/jobs/[REDACTED:token]) [docs](https://example.org/help)";
    const messages=[1,2].map(id=>({...channelNote(id,text),receiver:"supervisor"}));
    h.channel=async()=>channelPage("one",messages);
    h.activity=async()=>response({task:"one",messages,todos:[],obstacles:[],more:false});
    const check=list=>{
        assert.equal(list.children.length,2);
        for(const row of list.children){
            assert.ok(!row.hidden);
            assert.match(row.text(),/Passed.*\[REDACTED:token\].*docs/);
            assert.deepEqual(row.querySelectorAll("a").map(link=>link.href),["https://example.org/help"]);
        }
    };
    await h.tick();await openProject(ids);await settle();
    const log=ids["channel-log"];
    check(log);
    const copy=log.querySelector(".copy-source");
    assert.equal(copy["aria-label"],"Copy redacted Markdown");
    await copy.onclick();
    assert.equal(h.copied,text);
    await taskRow(ids,"one").firstElementChild.onclick();await settle();
    await ids["show-activity"].onclick();
    check(ids["activity-list"]);
});

test("multi-repository worker channels label explicit topics and keep the source for copy",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...roomTasks[0],projects:["example/project","other/project"]}];
    const source="[topic:example/project#300] [topic:build] **Verified**";
    h.channel=async()=>channelPage("one",[channelNote(1,source,"supervisor")]);
    await h.tick();await openProject(ids);await settle();
    const row=ids["channel-log"].children[0];
    assert.doesNotMatch(row.text(),/\[topic:/);
    assert.match(row.querySelector(".markdown").text(),/Verified/);
    assert.deepEqual(row.querySelectorAll("span").filter(n=>n.className==="topic-tag").map(n=>n.textContent),
        ["example/project#300","build"]);
    await row.querySelector(".copy-source").onclick();
    assert.equal(h.copied,source);
    assert.deepEqual(h.endpoints,[]);
});

test("the project label opens only the first shared conversation and preserves its full count while paging",async()=>{
    const h=freshBrief(),{ids}=h,paths=[];await settle();
    h.tasks=[...roomTasks,{...running,id:"closed",title:"Old task",status:"closed",worker_messages:55}];
    h.channel=async(url,options)=>{
        assert.equal(options.headers["X-Autopilot-Console"],"1");
        paths.push(url);
        if(url.includes("two")) return channelPage("two",[channelNote(9,"Second only")]);
        if(url.includes("?before=3")) return channelPage("one",[channelNote(1,"Earlier")]);
        if(url.includes("?after=4")) return channelPage("one",[channelNote(5,"Newest")]);
        return channelPage("one",[channelNote(4,"Latest"),channelNote(3,"Request","supervisor")],true);
    };
    await h.tick();await openProject(ids);await settle();
    const log=ids["channel-log"];
    assert.equal(ids["workspace-title"].textContent,"Unassigned");
    assert.equal(projectMembers(ids).length,2);
    assert.equal(projectMember(ids).querySelector(".channel-edge").textContent,"240");
    assert.match(projectMember(ids,"two")["aria-label"],/Worker exited|Ended|Exited/);
    assert.equal(projectMember(ids)["aria-pressed"],"true");
    assert.equal(projectMember(ids,"two")["aria-pressed"],"false");
    assert.equal(ids["channel-thread"].hidden,false);
    assert.equal(ids["channel-compose"].hidden,true);
    assert.equal(ids["channel-title"].textContent,one.title);
    assert.deepEqual(paths,["/api/channel/one"]);
    assert.match(log.text(),/Supervisor.*Request.*Worker.*Latest/);
    assert.equal(ids["channel-older"].hidden,false);
    await ids["channel-older"].onclick();await h.tick();await settle();
    assert.match(log.text(),/Earlier.*Request.*Latest.*Newest/);
    assert.equal(ids["channel-older"].hidden,true);
    assert.deepEqual(paths,["/api/channel/one","/api/channel/one?before=3","/api/channel/one?after=4"]);
    await projectMember(ids,"two").onclick();await settle();
    assert.match(log.text(),/Second only/);assert.doesNotMatch(log.text(),/Earlier/);
    assert.deepEqual(h.endpoints,[]);
    h.tasks=[];await h.tick();assert.equal(ids["channel-thread"].hidden,true);
    assert.equal(projectMembers(ids).length,0);
});

test("joining a channel uses an isolated draft and never posts into private conversations",async()=>{
    const tab=new Map(),h=freshBrief(tab),{ids}=h,posts=[];await settle();
    h.tasks=roomTasks;
    h.channel=async(url,options)=>{
        if(options.method==="POST"){
            posts.push([url,JSON.parse(options.body)]);
            return response({task:"one",...channelNote(7,"[shared with worker] Share this","user")});
        }
        return channelPage(url.includes("two")?"two":"one");
    };
    await h.tick();await openProject(ids);await settle();
    const submit=()=>ids["channel-compose"].onsubmit({preventDefault(){}});
    const draft=ids["channel-draft"];
    ids["channel-join"].onclick();draft.value="Share this";draft.oninput();
    ids["channel-cancel"].onclick();await submit();assert.deepEqual(posts,[]);
    await projectMember(ids,"two").onclick();assert.equal(draft.value,"");
    await projectMember(ids).onclick();assert.equal(draft.value,"Share this");
    ids["channel-join"].onclick();await submit();
    assert.deepEqual(posts,[["/api/channel/one",{content:"Share this"}]]);
    assert.match(ids["channel-log"].text(),/You.*Share this/);
    assert.equal(draft.value,"");assert.deepEqual(h.sent,[]);assert.deepEqual(h.endpoints,[]);
    await projectMember(ids,"two").onclick();h.listeners.pagehide();
    const again=freshBrief(tab);await settle();again.tasks=roomTasks;again.channel=h.channel;
    await again.tick();await settle();assert.equal(again.ids["channels"].hidden,false);
    assert.equal(projectMember(again.ids,"two")["aria-pressed"],"true");
    assert.equal(again.ids["channel-thread"].hidden,false);
});

test("a late channel response and failed send cannot leak into a different worker",async()=>{
    const h=freshBrief(new Map()),{ids}=h;await settle();h.tasks=roomTasks;
    let finish,fail;
    h.channel=async(url,options)=>{
        if(options.method==="POST")return new Promise(resolve=>fail=resolve);
        if(url.endsWith("one"))return new Promise(resolve=>finish=resolve);
        return channelPage("two",[channelNote(1,"Beta only")]);
    };
    await h.tick();
    const loading=openProject(ids);await settle();
    ids["channel-join"].onclick();
    ids["channel-draft"].value="Alpha draft";ids["channel-draft"].oninput();
    const pending=ids["channel-compose"].onsubmit({preventDefault(){}});
    await projectMember(ids,"two").onclick();
    finish(channelPage("one",[channelNote(2,"Alpha secret")]));
    fail({ok:false});await loading;await pending;await settle();
    assert.match(ids["channel-log"].text(),/Beta only/);
    assert.doesNotMatch(ids["channel-log"].text(),/Alpha/);
    assert.equal(ids["channel-send-error"].textContent,"");
    h.channel=async()=>channelPage("one");
    await projectMember(ids).onclick();
    assert.equal(ids["channel-draft"].value,"Alpha draft");
    assert.match(ids["channel-send-error"].text(),/unconfirmed/);
    ids["brief-link"].onclick();assert.equal(ids["channels"].hidden,true);
    assert.deepEqual(h.endpoints,[]);
});

test("Projects and legacy Channels links override a saved private conversation without reading it",async()=>{
    for(const hash of ["#projects","#channels"]) {
        const tab=new Map([["autopilot.selection",JSON.stringify({id:"one"})]]);
        const h=harness(null,false,tab,false,hash);await settle();
        const {ids}=h, reads=[];
        h.tasks=roomTasks;
        h.channel=async url=>{reads.push(url);return channelPage("one",[channelNote(19,"Shared note")]);};
        await h.tick();await settle();
        assert.equal(ids.channels.hidden,false);
        assert.equal(ids["channel-thread"].hidden,false);
        assert.equal(projectTasks(ids).hidden,false);
        assert.equal(projectMember(ids)["aria-pressed"],"true");
        assert.equal(ids["channel-compose"].hidden,true);
        assert.match(ids["channel-log"].text(),/Shared note/);
        assert.deepEqual(reads,["/api/channel/one"]);
        ids["brief-link"].onclick();await h.tick();await settle();
        assert.equal(projectMember(ids)["aria-pressed"],"false");
        assert.equal(ids["channel-thread"].hidden,true);
        assert.deepEqual(reads,["/api/channel/one"]);
        assert.deepEqual(h.endpoints,[]);
        assert.equal(ids.channels.hidden,true);
    }
});

function projectTeam() {
    const slot=(slot,owner)=>({slot,owner,agent:"codex",state:"ready",pending_ack:true,turn:1,updated:10});
    return {...roomTasks[0],projects:["org/alpha"],agent:"codex",last_exchange:{sender:"inner",at:10},
        assistants:[slot(1,"supervisor"),slot(2,"worker")]};
}

test("a task without private messages links only to its existing team conversations",async()=>{
    const h=harness(),{ids}=h,team=projectTeam(),requests=[];await settle();
    h.tasks=[team,{...roomTasks[1],projects:team.projects}];
    h.channel=async url=>{requests.push(url);return channelPage("one",[channelNote(2,"Checking the build")]);};
    h.assistant=async url=>{
        requests.push(url);
        return response({task:"one",...team.assistants[1],brief:"Inspect output",answer:"All clear"});
    };
    await h.tick();await settle();
    const panel=ids["task-conversations"],list=ids["task-members"];
    assert.equal(panel.hidden,false);
    assert.equal(ids.empty.hidden,true);
    assert.equal(ids.messages.children.length,0);
    assert.deepEqual(list.children.map(row=>row.dataset.key),["one","one:supervisor:1","one:worker:2"]);
    assert.match(list.children[0].text(),/Worker.*240.*Running.*Worker → Supervisor/);
    assert.ok(list.children[0].querySelectorAll("time")[0].textContent);
    assert.match(list.children[1].text(),/Assistant 1.*Result ready.*Assigned by Supervisor/);
    assert.match(list.children[2].text(),/Assigned by Worker/);
    assert.deepEqual(requests,[]);
    assert.deepEqual(h.endpoints,["/api/messages/one"]);
    ids.draft.value="Question for Supervisor";ids.draft.oninput();
    await list.children[0].onclick();await settle();
    assert.equal(h.location.hash,"#projects/org%2Falpha/one");
    assert.equal(panel.hidden,true);
    assert.match(ids["channel-log"].text(),/Checking the build/);
    assert.equal(ids["channel-compose"].hidden,true);
    assert.equal(ids["channel-draft"].value,"");
    taskRow(ids,"one").firstElementChild.onclick();await settle();
    assert.equal(ids.draft.value,"Question for Supervisor");
    await list.children[2].onclick();await settle();
    assert.equal(h.location.hash,"#projects/org%2Falpha/one:worker:2");
    assert.match(ids["channel-log"].text(),/Inspect output.*All clear/);
    assert.equal(ids["channel-join"].hidden,true);
    assert.deepEqual(requests,["/api/channel/one","/api/assistant/one?slot=2"]);
    taskRow(ids,"one").firstElementChild.onclick();await settle();
    await ids.compose.onsubmit({preventDefault(){}});
    assert.equal(h.sent[0][0],"one");
    assert.equal(panel.hidden,true);
    assert.match(ids.messages.text(),/Question for Supervisor/);
});

test("team links track the selected task across updates, disconnection and the first reply",async()=>{
    const h=harness(),{ids}=h,team=projectTeam();await settle();
    const panel=ids["task-conversations"],list=ids["task-members"];
    const task={...team,projects:[],worker_messages:0,assistants:[],last_exchange:null};
    h.tasks=[task,roomTasks[1]];await h.tick();await settle();
    assert.equal(panel.hidden,true);
    assert.match(ids.empty.text(),/Start a conversation/);
    task.assistants=[team.assistants[0]];await h.tick();
    assert.equal(panel.hidden,false);
    assert.equal(list.children.length,1);
    const first=list.firstElementChild;first.focus();
    await h.tick();assert.equal(first,list.firstElementChild);
    task.worker_messages=4;task.last_exchange={sender:"supervisor",at:100};
    task.assistants[0].pending_ack=false;await h.tick();
    assert.match(list.text(),/Worker.*4.*Supervisor → Worker.*Acknowledged/);
    assert.equal(h.document.activeElement,list.children[1]);
    h.chatOffline=true;await h.tick();
    assert.equal(panel.hidden,true);assert.match(ids.empty.text(),/Retrying/);
    h.chatOffline=false;await h.tick();
    assert.equal(panel.hidden,false);
    ids["supervisor-link"].onclick();await settle();
    assert.equal(panel.hidden,true);
    taskRow(ids,"two").firstElementChild.onclick();await settle();
    assert.deepEqual(list.children.map(row=>row.dataset.key),["two"]);
    h.chat.two=[{id:7,sender:"supervisor",content:"Ready",created_at:4,status:"read"}];await h.tick();
    assert.equal(panel.hidden,true);assert.match(ids.messages.text(),/Ready/);
    task.status="closed";await h.tick();
    taskRow(ids,"one").firstElementChild.onclick();await settle();
    assert.equal(panel.hidden,true);
    assert.equal(ids["compose-fields"].hidden,true);
});

test("Workspace fragments preserve task, tab and inspector through Back, Forward and reload",async()=>{
    const tasks=[{...one,report:false},two], h=harness(null,false,new Map(),true,"",tasks);
    const {ids,location,window}=h;
    await settle();
    assert.equal(location.hash,"#briefing");
    taskRow(ids,"one").firstElementChild.onclick();await settle();
    assert.equal(location.hash,"#tasks/one/conversation");
    ids["report-tab"].onclick();await settle();
    assert.equal(location.hash,"#tasks/one/report");
    ids.details.onclick();await settle();
    assert.equal(location.hash,"#tasks/one/report/overview");
    ids["show-activity"].onclick();await settle();
    assert.equal(location.hash,"#tasks/one/report/activity");
    const reload=harness(null,false,new Map([["autopilot.selection",'{"id":"two"}']]),false,location.hash,tasks);
    await settle();
    assert.equal(reload.ids["report-panel"].hidden,false);
    assert.equal(reload.ids["show-activity"]["aria-pressed"],"true");
    assert.equal(reload.ids["task-name"].textContent,one.title);
    assert.deepEqual(reload.endpoints,[]);
    window.history.back();await settle();
    assert.equal(ids["show-overview"]["aria-pressed"],"true");
    window.history.back();await settle();
    assert.equal(ids.inspector.open,false);
    assert.equal(location.hash,"#tasks/one/report");
    window.history.forward();await settle();
    assert.equal(ids.inspector.open,true);
    ids["supervisor-link"].onclick();await settle();
    assert.equal(location.hash,"#supervisor");
    await h.tick();
    assert.equal(location.hash,"#supervisor");
    window.history.back();await settle();
    assert.equal(location.hash,"#tasks/one/report/overview");
    assert.equal(ids["report-panel"].hidden,false);
});

test("A link to a closed task can find later pages without reading another inbox",async()=>{
    const page=url=>url.endsWith("?closed=40") ? {tasks:[two,one]} : {tasks:[two],older:true};
    const h=harness(null,false,null,false,"#tasks/one/conversation/overview",page);
    await settle();
    assert.deepEqual(h.lists,["/api/tasks","/api/tasks?closed=40"]);
    assert.equal(h.ids.inspector.open,true);
    assert.ok(h.endpoints.some(url=>url.startsWith("/api/preview/one")));
    assert.equal(h.endpoints.some(url=>url.startsWith("/api/messages/")),false);
    for(const hash of ["#tasks/deleted/report","#projects/bad%zz/one","#projects/org%2Fwrong/one","#tasks/../one"]) {
        const invalid=harness(null,false,new Map([["autopilot.selection",'{"id":"two"}']]),false,hash,[two]);
        await settle();
        assert.deepEqual(invalid.endpoints,[]);
        assert.equal(invalid.location.hash,"#briefing");
    }
});

test("Project URLs restore the exact worker or assistant and keep private conversations closed",async()=>{
    const team=projectTeam(),h=harness(null,false,null,true,"",[team]);
    h.channel=async()=>channelPage("one");
    h.assistant=async()=>response({task:"one",...team.assistants[1],brief:"Check"});
    await settle();
    await openProject(h.ids);
    assert.equal(h.location.hash,"#projects/org%2Falpha/one");
    await projectMember(h.ids,"one",2).onclick();
    assert.equal(h.location.hash,"#projects/org%2Falpha/one:worker:2");
    const copy=harness(null,false,null,false,h.location.hash,[team]);
    const calls=[];
    copy.assistant=async url=>{calls.push(url);return h.assistant();};
    await settle();
    assert.deepEqual(calls,["/api/assistant/one?slot=2"]);
    assert.equal(projectMember(copy.ids,"one",2)["aria-pressed"],"true");
    assert.deepEqual(copy.endpoints,[]);
    h.window.history.back();await settle();
    assert.equal(projectMember(h.ids)["aria-pressed"],"true");
    assert.deepEqual(h.endpoints,[]);
});

test("Projects shows both owners' assistants and reads only the selected member's latest exchange",async()=>{
    const h=freshBrief(),{ids}=h,requests=[],team=projectTeam();await settle();
    h.tasks=[team,{...roomTasks[1],projects:["org/alpha"],assistants:[]}];
    h.channel=async url=>{requests.push(url);return channelPage("one");};
    h.assistant=async(url,options)=>{
        requests.push([url,options.method||"GET",options.headers["X-Autopilot-Console"]]);
        const member=team.assistants.find(item=>url.endsWith("?slot="+item.slot));
        return response({task:"one",...member,brief:"Review for "+member.owner,answer:"Result "+member.turn});
    };
    await h.tick();await openProject(ids);await settle();
    assert.equal(projectMembers(ids).length,4);
    assert.equal(ids["workspace-title"].textContent,"org/alpha");
    assert.equal(projectTasks(ids).children.length,2);
    assert.equal(taskRow(ids,"two").children[1].hidden,false);
    assert.equal(taskRow(ids,"one").children[1].hidden,true);
    const worker=projectMember(ids);
    assert.match(worker["aria-label"],/Worker → Supervisor/);
    assert.match(worker["aria-label"],/Codex/);
    assert.match(projectMember(ids,"one",1)["aria-label"],/Assistant 1.*Assigned by Supervisor/);
    assert.match(projectMember(ids,"one",2)["aria-label"],/Assistant 2.*Assigned by Worker/);
    for (const slot of [1,2]) {
        const assistant=projectMember(ids,"one",slot);
        assert.equal(assistant.parent,worker.parent);
        assert.doesNotMatch(assistant.text(),/Result →|Turn 1/);
    }
    assert.equal(worker.parent.className,"team-members");
    assert.notEqual(worker.parent,projectMember(ids,"two").parent);
    assert.equal(worker.parent.parent,taskRow(ids,"one"));
    assert.equal(worker.parent.parent.firstElementChild.firstElementChild.textContent,team.title);
    assert.deepEqual(requests,["/api/channel/one"]);
    assert.equal(ids["channel-thread"].hidden,false);
    assert.equal(worker["aria-pressed"],"true");
    const log=ids["channel-log"];
    await projectMember(ids,"one",1).onclick();await settle();
    assert.equal(projectMember(ids,"one",1)["aria-pressed"],"true");
    assert.equal(projectMember(ids)["aria-pressed"],"false");
    assert.match(log.text(),/Review for supervisor.*Result 1/);
    assert.equal(ids["channel-join"].hidden,true);
    assert.equal(ids["channel-compose"].hidden,true);
    ids["channel-draft"].value="Never post this";
    await ids["channel-compose"].onsubmit({preventDefault(){}});
    await projectMember(ids,"one",2).onclick();await settle();
    assert.equal(projectMember(ids,"one",1)["aria-pressed"],"false");
    assert.equal(projectMember(ids,"one",2)["aria-pressed"],"true");
    assert.match(log.text(),/Review for worker.*Result 1/);
    assert.doesNotMatch(log.text(),/Review for supervisor/);
    assert.deepEqual(requests,["/api/channel/one",["/api/assistant/one?slot=1","GET","1"],["/api/assistant/one?slot=2","GET","1"]]);
    const firstTurn=log.firstElementChild;
    projectMember(ids,"one",2).focus();
    team.assistants[1]={...team.assistants[1],pending_ack:false};
    await h.tick();await settle();
    assert.match(ids["channel-detail"].textContent,/Acknowledged/);
    assert.equal(requests.length,3);
    assert.equal(projectMembers(ids).length,4);
    assert.equal(h.document.activeElement,projectMember(ids,"one",2));
    assert.equal(log.firstElementChild,firstTurn);
    team.assistants[1]={...team.assistants[1],turn:2,updated:12,pending_ack:true};
    await h.tick();await settle();
    assert.match(log.text(),/Review for worker.*Result 2/);assert.doesNotMatch(log.text(),/Result 1/);
    assert.deepEqual(requests.at(-1),["/api/assistant/one?slot=2","GET","1"]);
    assert.deepEqual(h.endpoints,[]);assert.deepEqual(h.sent,[]);
});

test("same-number assistants on two tasks stay beside their own worker regardless of who assigned them",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const team=projectTeam();
    h.tasks=[team,{...team,id:"two",title:"Second",assistants:[{...team.assistants[0],owner:"worker"}]}];
    const requests=[];
    h.assistant=async url=>{
        requests.push(url);
        return response({task:"two",...h.tasks[1].assistants[0],answer:"Second result"});
    };
    await h.tick();await openProject(ids);
    const first=projectMember(ids,"one",1), second=projectMember(ids,"two",1);
    assert.notEqual(first.parent,second.parent);
    assert.equal(second.parent,projectMember(ids,"two").parent);
    assert.match(second["aria-label"],/Assigned by Worker/);
    assert.match(second.title,/Assigned by Worker/);
    assert.doesNotMatch(second.text(),/Assigned by Worker/);
    await second.onclick();await settle();
    assert.deepEqual(requests,["/api/assistant/two?slot=1"]);
    assert.equal(first["aria-pressed"],"false");
    assert.equal(second["aria-pressed"],"true");
    assert.match(ids["channel-log"].text(),/Second result/);
    assert.deepEqual(h.endpoints,[]);
});

test("Projects rejects mismatched assistant turns and never opens a replacement owner's result",async()=>{
    const tab=new Map(),h=freshBrief(tab),{ids}=h,team=projectTeam(),paths=[];await settle();
    h.tasks=[team];
    const slot=team.assistants[0];
    h.assistant=async url=>{
        paths.push(url);
        return response({task:"one",...slot,...(paths.length===1 ?
            {turn:0,brief:"Obsolete assignment",answer:"Old result"} : {brief:"Current assignment",answer:"Current result"})});
    };
    await h.tick();await openProject(ids);await projectMember(ids,"one",1).onclick();await settle();
    assert.doesNotMatch(ids["channel-log"].text(),/Obsolete|Old result/);
    assert.match(ids["channel-error"].textContent,/Retrying/);
    await h.tick();await settle();
    assert.match(ids["channel-log"].text(),/Current assignment.*Current result/);
    assert.equal(ids["channel-error"].textContent,"");
    h.listeners.pagehide();
    const again=freshBrief(tab);await settle();again.tasks=[team];again.assistant=h.assistant;
    await again.tick();await settle();
    assert.equal(projectMember(again.ids,"one",1)["aria-pressed"],"true");
    assert.match(again.ids["channel-log"].text(),/Current result/);
    team.assistants[0]={...slot,owner:"worker"};
    await again.tick();await settle();
    assert.equal(again.ids["channel-thread"].hidden,true);
    assert.equal(projectMember(again.ids,"one",1)["aria-pressed"],"false");
    assert.doesNotMatch(again.ids["channel-log"].text(),/Current result/);
    assert.deepEqual(paths,Array(3).fill("/api/assistant/one?slot=1"));
    assert.deepEqual(again.endpoints,[]);
});

test("a task in two projects keeps one set of peers per project and a single selected member",async()=>{
    const h=freshBrief(),{ids}=h,team=projectTeam();await settle();
    h.tasks=[{...team,projects:["org/alpha","ORG/Alpha","org/beta"]}];
    h.assistant=async()=>response({task:"one",...team.assistants[0],answer:"Review ready"});
    await h.tick();await settle();
    const groups=ids["project-switcher"].children;
    assert.equal(groups.length,2);
    const member=group=>group.querySelector(".team-members").children[1];
    for (const group of groups) {
        group.querySelector(".project-caret").onclick();
        assert.equal(group.querySelector(".project-tasks").children.length,1);
        assert.equal(group.querySelector(".team-members").children.length,3);
    }
    for (const [i,name] of ["org/alpha","org/beta"].entries()) {
        await member(groups[i]).onclick();await settle();
        assert.equal(ids["workspace-title"].textContent,name);
        assert.equal(member(groups[i])["aria-pressed"],"true");
        assert.equal(member(groups[1-i])["aria-pressed"],"false");
        assert.match(ids["channel-log"].text(),/Review ready/);
    }
    await h.tick();await settle();
    assert.equal(projectMembers(ids).length,6);
    assert.equal(ids["workspace-title"].textContent,"org/beta");
    assert.deepEqual(h.endpoints,[]);
});

test("switching projects cancels the outstanding member read and opens the sole new conversation",async()=>{
    const h=freshBrief(),{ids}=h,team=projectTeam(),paths=[];await settle();
    h.tasks=[team,{...roomTasks[1],projects:["org/beta"],assistants:[]}];
    let release,signal;
    h.assistant=async(url,options)=>{
        paths.push(url);signal=options.signal;
        return new Promise(resolve=>release=resolve);
    };
    h.channel=async url=>{
        paths.push(url);
        return url.endsWith("one") ? channelPage("one") : channelPage("two",[channelNote(5,"Beta work")]);
    };
    await h.tick();await settle();
    const project=label=>ids["project-switcher"].children.find(group=>group.querySelector(".project-label").text().includes(label));
    const alpha=project("alpha"), beta=project("beta");
    await alpha.querySelector(".project-label").onclick();await settle();
    assert.equal(alpha.querySelector(".project-tasks").hidden,false);
    assert.equal(beta.querySelector(".project-tasks").hidden,true);
    assert.equal(projectMembers(ids).length,4);
    assert.equal(projectMember(ids,"one",1).parent.parent.parent,alpha.querySelector(".project-tasks"));
    const pending=projectMember(ids,"one",1).onclick();await settle();
    await beta.querySelector(".project-label").onclick();await settle();
    assert.equal(signal.aborted,true);
    assert.equal(ids["channel-thread"].hidden,false);
    assert.equal(ids["workspace-title"].textContent,"org/beta");
    assert.equal(ids["channel-title"].textContent,two.title);
    assert.equal(beta.querySelector(".project-tasks").hidden,false);
    assert.equal(projectMembers(ids).length,4);
    assert.equal(projectMember(ids,"two")["aria-pressed"],"true");
    assert.equal(projectMember(ids,"one",1)["aria-pressed"],"false");
    release(response({task:"one",...team.assistants[0],brief:"Alpha brief",answer:"Alpha result"}));
    await pending;await settle();
    assert.deepEqual(paths,["/api/channel/one","/api/assistant/one?slot=1","/api/channel/two"]);
    assert.match(ids["channel-log"].text(),/Beta work/);
    assert.doesNotMatch(ids["channel-log"].text(),/Alpha/);
    assert.deepEqual(h.endpoints,[]);
});

test("a worker send completing after a switch to its assistant cannot appear in the assistant exchange",async()=>{
    const h=freshBrief(),{ids}=h,team=projectTeam();await settle();
    h.tasks=[team];
    let finish;
    h.channel=async(url,options)=>options.method==="POST" ? new Promise(resolve=>finish=resolve) : channelPage("one");
    h.assistant=async()=>response({task:"one",...team.assistants[1],brief:"Check patch",answer:"Verified"});
    await h.tick();await openProject(ids);
    ids["channel-join"].onclick();
    ids["channel-draft"].value="Only for worker";ids["channel-draft"].oninput();
    const pending=ids["channel-compose"].onsubmit({preventDefault(){}});
    await projectMember(ids,"one",2).onclick();await settle();
    finish(response({task:"one",...channelNote(8,"Only for worker","user")}));
    await pending;await settle();
    assert.match(ids["channel-log"].text(),/Check patch.*Verified/);
    assert.doesNotMatch(ids["channel-log"].text(),/Only for worker/);
    assert.equal(ids["channel-join"].hidden,true);
    assert.equal(ids["channel-compose"].hidden,true);
    assert.deepEqual(h.endpoints,[]);
});

test("private messages group consecutive topics and explicit events within local quarter hours",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const at=(day,hour,minute)=>new Date(2026,0,day,hour,minute).getTime()/1000;
    const post=(id,minute,content,sender="supervisor")=>({id,created_at:at(7,18,minute),sender,content});
    h.chat.one=[post(1,40,"[topic:#302] Check"),post(2,44,"[topic:#302] In progress"),
        post(3,45,"[topic:#302] Next pass"),post(4,49,"[topic:#302] Needs work","user"),
        post(5,50,"[topic:#302] Revision","user"),post(6,51,"Quoted [verification]"),
        post(7,53,"[verification] First check"),post(8,54,"[verification] Second check"),
        {...post(9,0,"Paused"),created_at:at(7,19,54)}, {...post(10,0,"Resumed"),created_at:at(8,0,1)}];
    await h.tick();await settle();
    const rows=ids.messages.children,heading=i=>rows[i].querySelector(".message-break");
    assert.equal(rows.length,10);
    assert.equal(heading(0).role,"heading");
    assert.match(heading(0).title,/18:40.*18:44.*2 updates/);
    assert.equal(rows[0].querySelectorAll("time")[0].textContent,"18:40");
    assert.equal(rows[9].querySelectorAll("time")[0].textContent,"00:01");
    assert.equal(heading(1),null);
    assert.match(heading(2).title,/18:45.*18:50.*3 updates/);
    assert.equal(rows[2].querySelector(".topic-tag").textContent,"#302");
    assert.equal(rows[3].dataset.continued,"true");
    assert.equal(rows[3].dataset.follow,"false");
    assert.equal(rows[4].dataset.follow,"true");
    assert.equal(rows[5].dataset.continued,"false");
    assert.equal(heading(5),null);
    assert.match(heading(6).title,/Verification.*2 updates/);
    assert.equal(heading(7),null);
    assert.match(heading(8).title,/1h 00m later/);
    assert.ok(heading(9).title);
    assert.doesNotMatch(heading(9).title,/later/);
});

test("long messages retain Markdown, focus, copy, receipts and complete text across polling and prepends",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const text="[topic:#302] ## **Checks**\n- First\n- Second\n\n[Build](https://example.org/build)\n~~~\n<code>\n~~~";
    const msg=id=>({id,sender:"supervisor",content:text,status:"unread",created_at:id});
    h.chat.one=[msg(2),{...msg(3),content:"[topic:#302] "+"已完成验证。".repeat(22)}];
    await h.tick();await settle();
    const [row,next]=ids.messages.children, link=row.querySelectorAll("a")[0];
    assert.equal(ids.messages.querySelectorAll("details").length,0);
    assert.match(row.querySelector(".markdown").text(),/Checks.*First.*Second/s);
    assert.equal(link.href,"https://example.org/build");
    assert.equal(row.querySelectorAll("code")[0].textContent,"<code>");
    assert.equal(next.querySelector(".markdown").text().trim(),"已完成验证。".repeat(22));
    await row.querySelector(".copy-source").onclick();
    assert.equal(h.copied,text);
    link.focus();
    h.chat.one[0].status="read";
    await h.tick();await settle();
    assert.equal(row.querySelector(".receipt").dataset.state,"read");
    h.chat.one=[msg(1)];
    await ids.older.onclick();
    assert.equal(ids.messages.children[1],row);
    assert.equal(row.querySelector(".message-break"),null);
    assert.equal(h.document.activeElement,link);
    const first=ids.messages.children[0];
    assert.match(first.querySelector(".message-break").title,/3 updates/);
    assert.ok(ids.messages.children.every(item=>!item.hidden && !item.querySelectorAll("details").length));
    assert.equal(first.querySelector(".repeat-toggle"),null);
});

test("task and worker transcripts share the same full message layout and grouping",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...roomTasks[0],projects:["Org/Repo"]}];
    const notes=[
        {...channelNote(1,"[topic:org/repo#302] [topic:#302] [verification] **Passed**","supervisor"),priority:3},
        channelNote(2,"[topic:#302] "+"Long reply. ".repeat(20),"supervisor"),
        channelNote(3,"[topic:other/repo#302] Working","supervisor"),
        channelNote(4,"[topic:other/repo#302] Working","supervisor")
    ];
    h.channel=async()=>channelPage("one",notes);
    h.chat.one=notes.map(({id,at,text,sender,priority})=>({id,created_at:at,content:text,sender,priority,
        topics:[id<3?"#302":"other/repo#302"],status:"read"}));
    await h.tick();await openProject(ids);await settle();
    const shared=[...ids["channel-log"].children];
    assert.deepEqual(h.endpoints,[]);
    assert.equal(shared[0].querySelector(".topic-tag").tagName,"SPAN");
    assert.equal(shared[0].querySelector(".receipt"),null);
    assert.match(shared[0].querySelector(".message-break").title,/2 updates/);
    assert.equal(shared[1].dataset.follow,"true");
    assert.equal(shared[1].querySelector(".message-expand"),null);
    assert.equal(shared[1].querySelector(".markdown").text().trim(),"Long reply. ".repeat(20).trim());
    assert.equal(shared[2].querySelector(".topic-tag").textContent,"other/repo#302");
    assert.ok(!shared[3].hidden);
    await shared[0].querySelector(".copy-source").onclick();
    assert.equal(h.copied,notes[0].text);
    h.resetCopy();
    await taskRow(ids,"one").firstElementChild.onclick();await settle();
    const task=ids.messages.children;
    assert.equal(task[0].querySelector(".topic-tag")["aria-label"],"Filter by topic #302");
    assert.equal(task[0].querySelector(".receipt").dataset.state,"read");
    const layout=row=>[row.dataset.sender,row.dataset.follow,row.hidden,row.firstElementChild.firstElementChild.href,
        row.children[1].children.filter(el=>el.className!=="receipt").map(el=>[el.className,el.text(),el.title]),
        row.children[2].text(),row.querySelector(".copy-source")["aria-label"]];
    assert.deepEqual(shared.map(layout),task.map(layout));
});

test("agent channel grouping keeps sender changes and the complete message while loading earlier notes",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=roomTasks;
    const text="[topic:build] "+"A long explanation. ".repeat(20);
    const pages=[channelPage("one",[channelNote(2,text)],true),
        channelPage("one",[channelNote(1,"[topic:build] Start","supervisor")])];
    h.channel=async()=>pages.shift();
    await h.tick();await openProject(ids);await settle();
    const rows=ids["channel-log"].children, body=rows[0].querySelector(".markdown");
    assert.equal(body.text().trim(),"A long explanation. ".repeat(20).trim());
    await ids["channel-older"].onclick();
    assert.match(rows[0].querySelector(".message-break").title,/2 updates/);
    assert.equal(rows[1].querySelector(".message-break"),null);
    assert.equal(rows[1].dataset.follow,"false");
    assert.equal(rows[1].querySelector(".markdown"),body);
    assert.equal(rows[1].querySelector(".topic-tag").tagName,"SPAN");
    await rows[1].querySelector(".copy-source").onclick();
    assert.equal(h.copied,text);
    assert.deepEqual(h.endpoints,[]);
});

test("task files stay separate under identical captions and survive receipt updates",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const content="[topic:#302] **Review** this file";
    const attachment={key:"a".repeat(32),name:"报告.pdf",size:1536,photo:false};
    const message={sender:"supervisor",content,status:"unread",created_at:10};
    h.chat.one=[{id:1,...message,attachment},{id:2,...message,attachment:{...attachment,key:"b".repeat(32)}},
        {id:3,...message},{id:4,...message,attachment:{...attachment,key:"../invalid"}}];
    h.file=mockDownload();
    await h.tick();await settle();
    const rows=ids.messages.children;
    assert.equal(rows.length,4);
    assert.ok(rows.every(row=>!row.hidden && !row.querySelector(".repeat-toggle")));
    assert.equal(rows[1].dataset.follow,"true");
    const button=rows[0].querySelector(".message-file");
    assert.equal(button["aria-label"],"Download 报告.pdf (1.5 KiB)");
    assert.equal(button.querySelectorAll("use")[0].href,"#i-download");
    assert.match(rows[0].querySelector(".markdown").text(),/Review.*this file/);
    await rows[0].querySelector(".copy-source").onclick();
    assert.equal(h.copied,content);
    assert.equal(rows[2].querySelector(".message-file"),null);
    assert.equal(rows[3].querySelector(".message-file"),null);
    assert.match(rows[3].text(),/File unavailable/);
    h.chat.one[0].status="read";
    await h.tick();await settle();
    assert.equal(rows[0].querySelector(".receipt").dataset.state,"read");
    assert.equal(rows[0].querySelector(".message-file"),button);
    assert.equal(ids.messages.querySelectorAll("bdi").length,2);
    assert.equal(h.file.calls.length,0);
});

function mockDownload(...replies) {
    const fetch=async(url,options)=>{
        fetch.calls.push([url,options]);
        return replies.shift();
    };
    fetch.calls=[];
    return fetch;
}

test("direct attachments are downloaded on demand as inert files, with visible retry on failure",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.supervisor={state:"running"};
    const key="abc12345".repeat(4), payload=Buffer.from("<svg onload=alert(1)></svg>");
    const attachment={key,name:"/private/folder\\report\u202e.svg",size:payload.length,photo:false};
    h.chat["@supervisor"]=[{id:1,sender:"user",created_at:9,content:"",attachment},
        {id:2,sender:"supervisor",created_at:10,content:"Photo",attachment:{...attachment,name:"..",photo:true}}];
    const clicks=[],created=[],revoked=[];
    h.URL.createObjectURL=file=>{created.push(file);return "blob:test";};
    h.URL.revokeObjectURL=url=>revoked.push(url);
    const make=h.document.createElement;
    h.document.createElement=tag=>{
        const el=make(tag);
        if(tag==="a") el.click=()=>clicks.push([el.href,el.download]);
        return el;
    };
    h.file=mockDownload({ok:false},{ok:true,arrayBuffer:async()=>new ArrayBuffer(0)},
                        {ok:true,arrayBuffer:async()=>Uint8Array.from(payload).buffer});
    await h.tick();await ids["supervisor-link"].onclick();await settle();
    const [row,photo]=ids.messages.children,button=row.querySelector(".message-file");
    assert.equal(row.querySelector(".copy-source"),null);
    const filename=button.querySelectorAll("bdi")[0];
    assert.deepEqual(filename.children.map(child=>child.textContent),["report",".svg"]);
    assert.match(photo.querySelector(".message-file")["aria-label"],/photo\.jpg/);
    assert.doesNotMatch(row.text(),/private|folder/);
    assert.equal(ids.messages.querySelectorAll("img").length,0);
    assert.equal(h.file.calls.length,0);
    for(let i=0;i<2;i++) {
        const pending=button.onclick();
        assert.equal(button.disabled,true);
        await pending;
        assert.equal(button.disabled,false);
        assert.match(button.text(),/Failed.*Retry/);
        assert.equal(created.length,0);
    }
    let release;
    h.window.setTimeout=fn=>{release=fn;};
    await button.onclick();
    assert.equal(h.file.calls.length,3);
    const [url,options]=h.file.calls[2];
    assert.equal(url,"/api/telegram/files/"+key);
    assert.equal(options.headers["X-Autopilot-Console"],"1");
    assert.equal(options.mode,"same-origin");
    assert.equal(options.cache,"no-store");
    assert.equal(options.redirect,"error");
    assert.equal(created[0].type,"application/octet-stream");
    assert.deepEqual(Buffer.from(await created[0].arrayBuffer()),payload);
    assert.deepEqual(clicks,[["blob:test","report.svg"]]);
    assert.doesNotMatch(button.text(),/Failed/);
    release();
    assert.deepEqual(revoked,["blob:test"]);
});

test("adjacent private replies keep every body, time and receipt visible",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const msg=(id,content="still checking",sender="supervisor",priority=1)=>({id,sender,priority,content,created_at:id,status:"read"});
    h.chat.one=[msg(1),msg(2),msg(3,"still checking","user"),msg(4),msg(5,"still checking","supervisor",3),
        msg(6,"**still checking**"),msg(7,"token=[REDACTED]"),msg(8,"token=[REDACTED]"),
        msg(9,"[shared with worker] same","user"),msg(10,"[shared with worker] same","user")];
    await h.tick();await settle();
    const rows=ids.messages.children;
    assert.equal(rows.length,10);
    assert.equal(ids.messages.querySelector(".repeat-toggle"),null);
    assert.equal(rows[1].dataset.follow,"true");
    assert.equal(rows[2].dataset.follow,"false");
    assert.ok(rows.every(row=>!row.hidden && row.querySelector(".markdown").text().length));
    assert.notEqual(rows[0].querySelectorAll("time")[0].title,rows[1].querySelectorAll("time")[0].title);
    assert.match(rows[4].text(),/Urgent/);
    assert.equal(rows[1].querySelector(".receipt").dataset.state,"read");
    h.chat.one[1].status="unread";await h.tick();
    assert.ok(rows.every(row=>!row.hidden && !row.querySelector(".receipt").hidden));
    assert.equal(rows[0].querySelector(".receipt").dataset.state,"read");
    assert.equal(rows[1].querySelector(".receipt").dataset.state,"unread");
});

test("repeated channel messages remain visible across pages and live appends",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=roomTasks;
    const repeat=id=>channelNote(id,"poll result");
    const pages=[channelPage("one",[repeat(4),repeat(3)],true),channelPage("one",[repeat(2),repeat(1)]),
        channelPage("one",[repeat(5)]),channelPage("one",[repeat(6),channelNote(7,"response","supervisor"),repeat(8)])];
    h.channel=async()=>pages.shift();await h.tick();await openProject(ids);await settle();
    const rows=ids["channel-log"].children, third=rows[0];
    assert.equal(rows.length,2);
    await ids["channel-older"].onclick();
    assert.equal(rows.length,4);
    assert.equal(rows[2],third);
    await h.tick();await settle();
    await h.tick();await settle();
    assert.deepEqual(rows.map(row=>row.dataset.message),[1,2,3,4,5,6,7,8]);
    assert.ok(rows.every(row=>!row.hidden && !row.querySelector(".repeat-toggle")));
    assert.equal(rows.filter(row=>row.querySelector(".markdown").text().trim()==="poll result").length,7);
    assert.equal(projectMember(ids).querySelector(".channel-edge").textContent,"240");
    assert.deepEqual(h.endpoints,[]);
});

test("each withheld placeholder keeps its own sender and priority",async()=>{
    const h=freshBrief(),{ids}=h;await settle();h.tasks=roomTasks;
    const hidden=(id,sender="inner",priority=1)=>({...channelNote(id,"Content withheld",sender),priority});
    h.channel=async()=>channelPage("one",[hidden(5,"supervisor"),hidden(4,"inner",3),hidden(3),hidden(2),hidden(1)]);
    await h.tick();await openProject(ids);await settle();
    const rows=ids["channel-log"].children;
    assert.equal(rows.length,5);
    assert.match(rows[3].text(),/Urgent/);
    assert.equal(rows[4].dataset.sender,"supervisor");
    assert.equal(rows.filter(r=>r.hidden).length,0);
    assert.ok(rows.every(item=>item.text().includes("Content withheld")));
    assert.deepEqual(h.endpoints,[]);
});

test("Progress counts open work and moves finished items to history on refresh",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const todos=Array.from({length:76},(_,i)=>({id:i+1,status:"done",text:"Prior "+i,topics:[],at:i}));
    todos.push({id:77,status:"in_progress",text:"[ongoing] Watch new issues",topics:[],at:10},
        {id:78,status:"in_progress",text:"[topic:owner/project#300] Check CI",topics:["#300"],at:80});
    const pr={topic:"#300",state:"OPEN",checks:{passing:1,pending:0,failing:0},unresolved:0,at:81};
    h.dispatch=async()=>response({task:"one",todos,blocks:[],pr,queue:{issues:{},repo:"owner/project",at:80}});
    h.topics=async()=>response({task:"one",messages:[],more:false});
    await h.tick();await ids.details.onclick();await settle();
    const list=ids["work-list"],past=ids["past-list"];
    assert.equal(list.children.length,2);
    assert.equal(past.children.length,0);
    pr.state="MERGED";pr.at=90;
    await h.tick();await settle();
    assert.equal(list.children.length,2,"a merge alone cannot close linked work");
    assert.match(ids.coverage.text(),/#300.*MERGED/);
    Object.assign(todos.at(-1),{status:"done",at:91});
    await h.tick();await settle();
    assert.equal(ids["past-count"].textContent,"77");
    assert.equal(ids.issues.hidden,true);
    assert.equal(list.children.length,1);
    assert.match(list.text(),/Watch new issues.*Ongoing/s);
    assert.doesNotMatch(list.text(),/Check CI|Prior|\[ongoing\]/);
    disclose(ids.past);
    assert.equal(past.children.length,77);
    assert.equal(past.firstElementChild.dataset.key,"t78");
    assert.match(past.text(),/Check CI/);
    assert.doesNotMatch(past.text(),/Watch new issues|\[topic:/);
    assert.equal(list.children.length,1);
    todos[76].status="cancelled";
    await h.tick();await settle();
    assert.equal(ids.past.open,true);
    assert.equal(past.children.length,78);
    assert.equal(ids["past-count"].textContent,"78");
    assert.match(ids.coverage.text(),/No open steps.*#300.*MERGED/);
    assert.equal(list.children.length,0);
});

test("resources keep accessible network directions and an offline collector is reported in Briefing",async()=>{
    const panel=html.slice(html.indexOf('id="system-panel"'),html.indexOf('id="settings-toggle"'));
    for (const id of ["cpu-meter","memory-meter","disk-meter","network-rates"]) assert.ok(panel.includes('id="'+id+'"'));
    for (const key of ["upload","download"]) {
        const name=key[0].toUpperCase()+key.slice(1);
        assert.ok(panel.includes('<span class="sr">'+name+'</span><svg aria-hidden="true"><use href="#i-'+key+'"/></svg></dt><dd id="network-'+key+'"'));
    }
    const brief=html.slice(html.indexOf('id="briefing"'),html.indexOf('id="channels"'));
    assert.match(brief,/id="decisions".*id="brief-tasks"/s);
    assert.doesNotMatch(brief,/id="health-(system|progress)"/);
    const h=freshBrief(), {ids}=h;
    await settle();
    ids["system-toggle"].onclick();
    const missing={level:"unknown",reason:"collector_stopped",summary:"Health collector not running",
        details:["Check the installed Autopilot version and the supervisor inbox."]};
    const health={system:missing,compounding:missing,progress:[{...missing,task:"one"}]};
    h.tasks=()=>({tasks:[running],health});
    await h.tick();
    assert.equal(ids["system-panel"].hidden,true);
    assert.equal(ids["health-alerts"].textContent,"Health collector not running");
    assert.equal(ids["brief-link"].dataset.alert,"true");
    assert.match(ids["health-note"].textContent,/collector not running/);
    for (const reason of ["paused","idle","starting"]) {
        health.system={...missing,reason};
        await h.tick();
        assert.equal(ids["health-note"].textContent,"");
        assert.equal(ids["brief-link"].dataset.alert,"false");
    }
    assert.deepEqual(h.endpoints,[]);
});

test("worker throttling is not a machine fault or a task wait",async()=>{
    assert.doesNotMatch(html,/health-system|system-alert|resource-alert|system-facts|system-stat|compounding-stat|review-signal/);
    const h=freshBrief(),{ids}=h;await settle();
    const health={system:{level:"critical",summary:"Worker release pending",metrics:{workers_limited:4},
        workers:Array.from({length:4},()=>({limit:"hold",reply:"reported"}))},
        progress:[{task:"two",level:"warning",summary:"No advance"}]};
    h.tasks=()=>({tasks:[running],health});
    h.dispatch=async()=>response({task:"one",blocks:[],todos:[]});
    await h.tick();await settle();
    assert.equal(ids["unlisted-progress"].hidden,false);
    assert.match(ids["unlisted-facts"].text(),/two · No advance/);
    health.progress=[];
    for(const reply of ["reported","pending","blocked"]){
        health.system.workers[0].reply=reply;
        await h.tick();
        assert.equal(ids["system-toggle"].dataset.level,undefined);
        assert.equal(ids["unlisted-progress"].hidden,true);
        for(const id of ["brief-link","task-picker-toggle"]) assert.equal(ids[id].dataset.alert,"false");
        assert.equal(ids["brief-tasks"].querySelector(".brief-state").textContent,"Running");
    }
    health.progress=[{task:"one",level:"ok",wait_reason:"resources"}];
    await h.tick();
    assert.equal(ids["brief-tasks"].querySelector(".brief-state").textContent,"Waiting for resources");
});

test("one task status keeps blockers ahead of waiting and progress samples",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const health={progress:[]};
    h.tasks=()=>({tasks:[running,{...two,status:"open"}],health});
    h.dispatch=async url=>response({task:url.split("/").at(-1),todos:[],
        blocks:url.endsWith("two")?[{title:"Waiting",reason:"Confirmation"}]:[]});
    const sample={level:"critical",reason:"stalled",metrics:{seconds:9420}};
    health.progress=["one","two"].map(task=>({...sample,task}));
    await h.tick();await settle();
    const [blocked,active]=ids["brief-tasks"].querySelectorAll("article");
    const state=row=>row.querySelector(".brief-state");
    assert.equal(state(blocked).textContent,"1 blocker");
    assert.equal(state(active).textContent,"No progress seen");
    assert.equal(state(active).dataset.tone,"critical");
    assert.doesNotMatch(active.firstElementChild.firstElementChild.text(),/Running|2h 37m/);
    assert.match(active.querySelector(".brief-monitor").text(),/2h 37m of active time/);
    health.progress=["one","two"].map(task=>({task,level:"ok",wait_reason:"external",summary:"Arbitrary summary"}));
    await h.tick();
    assert.equal(state(blocked).textContent,"1 blocker");
    assert.equal(state(active).textContent,"Waiting on service");
    assert.equal(state(active).dataset.tone,"idle");
    health.progress=[{task:"one",level:"ok",summary:"Waiting for CI"}];
    await h.tick();
    assert.equal(state(active).textContent,"Running");
    assert.equal(state(active).title,"");
    assert.equal(state(active).dataset.tone,"live");
});

test("health distinguishes missing, waiting and stalled tasks and keeps disclosure through refresh",async () => {
    const h=freshBrief(), {ids}=h;
    await settle();
    const normal={level:"ok",summary:"Capacity available",details:["16 cores"],at:1700000000};
    const health={system:normal,compounding:{level:"unknown",summary:"No applicable situations observed"},progress:[]};
    h.tasks=()=>({tasks:[running,{...two,status:"open"}],health});
    await h.tick();
    health.progress=[{...normal,task:"two",summary:"Waiting for CI"},
        {task:"one",level:"critical",summary:"No new evidence for 45 min",details:["<unsafe>"]}];
    health.compounding={level:"warning",summary:"Repeated obstacles"};
    await h.tick();
    assert.equal(ids["health-alerts"].textContent,"1 alert");
    for(const id of ["brief-link","task-picker-toggle"]) assert.equal(ids[id].dataset.alert,"true");
    const [first,second]=ids["brief-tasks"].querySelectorAll("article");
    const notice=first.querySelector(".brief-alert"),facts=first.querySelector(".brief-monitor");
    assert.match(notice.text(),/Critical · No new evidence for 45 min/);
    assert.match(facts.text(),/<unsafe>/);
    assert.match(second.querySelector(".brief-monitor").text(),/Waiting for CI/);
    assert.equal(second.querySelector(".brief-alert").hidden,true);
    assert.equal(ids["unlisted-progress"].hidden,true);
    const panel=first.firstElementChild;
    panel.open=true;
    panel.firstElementChild.focus();
    const sample=facts.firstElementChild;
    await h.tick();
    assert.equal(facts.firstElementChild,sample);
    health.progress[1].at=1700000001;
    await h.tick();
    assert.equal(h.document.activeElement,panel.firstElementChild);
    assert.equal(panel.open,true);
    assert.match(facts.text(),/Checked/);
    health.progress=[{...normal,task:"one",summary:"Round 1 · 79/85 to-dos done"}];
    await h.tick();
    assert.equal(notice.hidden,true);
    assert.match(facts.text(),/79\/85 to-dos/);
    assert.equal(second.querySelector(".brief-monitor").hidden,true);
    assert.doesNotMatch(second.text(),/Waiting for CI/);
    assert.equal(ids["health-alerts"].textContent,"");
    h.offline=true; await h.tick();
    assert.equal(ids["health-alerts"].textContent,"");
    assert.deepEqual(h.endpoints,[]);
    for(const id of ["brief-link","task-picker-toggle"]) assert.equal(ids[id].dataset.alert,"false");
});

test("monitored task rows leave Projects and reports without reading any other conversation",async()=>{
    const tab=new Map([["autopilot.desk.two",JSON.stringify({section:"activity",filter:"#300"})]]);
    const h=freshBrief(tab),{ids}=h;await settle();
    const progress=roomTasks.map(task=>({task:task.id,level:"warning",summary:"Check progress"}));
    h.tasks=()=>({tasks:roomTasks,health:{progress}});
    h.channel=async()=>channelPage("one");
    await h.tick();await openProject(ids);await settle();
    ids["brief-link"].onclick();await settle();
    await h.tick();
    assert.deepEqual(h.endpoints,[]);
    const chats=ids["brief-tasks"].querySelectorAll("article").map(row=>{
        assert.match(row.text(),/Check progress/);
        return row.querySelector(".brief-chat icon-button");
    });
    const [first,second]=chats;
    first.onclick();await settle();
    assert.equal(ids.channels.hidden,true);
    assert.deepEqual(h.endpoints,["/api/messages/one"]);
    ids["report-tab"].onclick();await h.tick();
    ids["brief-link"].onclick();await settle();
    second.onclick();await settle();
    assert.equal(ids["report-panel"].hidden,true);
    assert.equal(ids["conversation-panel"].hidden,false);
    assert.equal(ids.inspector.open,false);
    assert.equal(ids["task-name"].textContent,"Second");
    assert.deepEqual(h.endpoints,["/api/messages/one","/api/messages/two"]);
});

test("the single header meter falls back to the finite plan independently of open disclosures",async()=>{
    const overview=html.slice(html.indexOf('id="overview"'),html.indexOf('id="topic-bar"'));
    assert.match(overview,/id="work-list".*id="accept-panel".*id="criteria".*<details id="pr-status".*<details id="past".*<details id="issues"/s);
    assert.doesNotMatch(overview,/<progress|role="progressbar"|id="met-results"|id="scopes"/);
    assert.match(html,/id="task-heading"[^]*?id="task-meter"[^>]*role="progressbar"/);
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const plan={task:"one",blocks:[],todos:[
        todo(1,"Shipped","done"),todo(2,"Obsolete","cancelled"),
        {...todo(3,"Watch issues"),ongoing:true},todo(4,"[wait-ci] Test"),
        todo(5,"[needs-user] Decide","blocked"),todo(6,"Publish","pending"),todo(7,"Compile")],
        queue:{repo:"owner/project",issues:{12:"Snapshot"},at:2},
        pr:{topic:"#300",state:"MERGED",checks:{passing:5,pending:0,failing:0},unresolved:0,at:2}};
    h.dispatch=async()=>response(plan);
    h.topics=async()=>response({task:"one",messages:[],more:false});
    await h.tick();await ids.details.onclick();
    const meter=ids["task-meter"], count=ids["done-count"], work=ids["work-list"];
    const steps=work.children.slice();
    assert.equal(steps.length,5);
    assert.equal(ids["past-list"].children.length,0);
    assert.equal(ids["issues-list"].children.length,0);
    assert.equal(ids["summary-data"].hidden,true);
    for (const id of ["past","issues"]) {
        disclose(ids[id]);
        assert.equal(count.textContent,"1/5");
        assert.equal(meter["aria-valuenow"],"20");
        assert.equal(meter["aria-valuetext"],"1 of 5 done");
        assert.deepEqual(work.children,steps);
        assert.equal(ids.criteria.children.length,0);
        assert.match(ids["accept-source"].text(),/No verified list/);
    }
    assert.equal(ids.past.open,true);
    assert.match(ids["past-list"].text(),/Obsolete.*Shipped/);
    assert.match(ids["issues-list"].text(),/Snapshot/);
    disclose(ids.past,false);
    assert.equal(ids.issues.open,true);
    assert.doesNotMatch(work.text(),/Obsolete|Shipped|Snapshot|\[wait-ci\]|\[needs-user\]/);
    // Summary takes precedence, even when the dispatch snapshot is redrawn.
    h.summary=async()=>response({task:"one",counts:{done:2,pending:1,in_progress:0,blocked:0,cancelled:0},time:{elapsed:60}});
    plan.todos.at(-1).text="Recompile";
    await h.tick();await settle();
    assert.equal(count.textContent,"2/3");
    assert.equal(meter["aria-valuenow"],"66.7");
    assert.equal(ids["fallback-plan"].hidden,true);
    assert.equal(ids["summary-data"].hidden,false);
    h.summary=async()=>({ok:false});
    await h.tick();await settle();
    assert.equal(count.textContent,"1/5");
    assert.equal(ids.issues.open,true);
    plan.todos=[todo(3,"[ongoing] Watch"),todo(2,"Old","cancelled")];
    await h.tick();await settle();
    assert.equal(meter.hidden,true);
    assert.equal(count.textContent,"");
    assert.equal(ids["completion-counts"].text(),"0 done · 1 ongoing · 1 cancelled");
    plan.todos=[todo(4,"All shipped","done")];
    await h.tick();await settle();
    assert.equal(count.textContent,"1/1");
    assert.equal(meter["aria-valuenow"],"100");
    assert.match(ids["accept-source"].text(),/No verified list/);
    plan.todos=[];plan.pr=null;plan.queue=null;
    await h.tick();await settle();
    for(const id of ["progress","past","issues","pr-status","coverage"]) assert.equal(ids[id].hidden,true,id);
    assert.equal(ids["issues-list"].children.length,0);
    assert.equal(ids["issue-source"].text(),"");
    assert.equal(count.textContent,"");
});

test("inspector preserves open checks and met evidence per round while refreshing progress",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const met={criterion:"Signed",at:2,report:'{"scope":"round","status":"met","evidence":"Receipt"}'};
    const items=[met,{criterion:"Reproduce",at:3,report:'{"scope":"round","status":"unverified","pending":"Replay on ARM"}'},
        {criterion:"Boundary"},{criterion:"Migrate"}];
    const plan={task:"one",blocks:[],todos:[],acceptance:{round:3,items}};
    h.dispatch=async()=>response(plan);
    h.topics=async()=>response({task:"one",messages:[],more:false});
    await h.tick();await ids.details.onclick();
    const checks=ids.criteria;
    const visible=()=>checks.children.filter(row=>!row.hidden);
    assert.equal(ids["accept-source"].text(),"3 unverified");
    assert.equal(ids["accept-source"].dataset.tone,"warn");
    assert.equal(ids["accept-round"].text(),"Round 3");
    assert.deepEqual(visible().map(row=>row.querySelector(".criterion-name").textContent),
        ["Reproduce","Boundary","Migrate","Signed"]);
    assert.match(visible()[0].firstElementChild.text(),/To verify · Replay on ARM/);
    assert.doesNotMatch(checks.text(),/No matching round evidence/);
    const evidence=()=>checks.querySelectorAll("details")[0];
    assert.equal(checks.querySelectorAll("details").length,1);
    assert.equal(evidence().open,false);
    assert.match(evidence().firstElementChild.text(),/Signed/);
    assert.doesNotMatch(evidence().firstElementChild.text(),/Receipt/);
    assert.match(evidence().text(),/Receipt/);
    // Model the native ancestor lookup used to restore focus after a redraw.
    ids.overview.append(checks);
    const before=evidence();
    before.open=true;
    before.firstElementChild.closest=()=>before;
    before.firstElementChild.focus();
    ids.overview.scrollTop=38;
    plan.todos=[todo(1,"Change")];await h.tick();await settle();
    assert.equal(visible().length,4);
    assert.notEqual(evidence(),before);
    assert.equal(evidence().open,true);
    assert.equal(h.document.activeElement,evidence().firstElementChild);
    assert.equal(ids.overview.scrollTop,38);
    const prior=evidence();
    prior.firstElementChild.closest=()=>prior;
    plan.acceptance.round=4;
    await h.tick();await settle();
    assert.equal(evidence().open,false);
    assert.equal(h.document.activeElement,ids.acceptance);
    assert.equal(visible().length,4);
    plan.acceptance.items=[met];
    await h.tick();await settle();
    assert.equal(visible().length,1);
    assert.equal(ids["accept-source"].text(),"All criteria met");
    assert.match(visible()[0].firstElementChild.text(),/Signed/);
    assert.match(evidence().text(),/Receipt/);
});

test("Projects disambiguates duplicate task titles and keeps the draft on a mismatched post receipt",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.tasks=[{...roomTasks[0],title:"Review",projects:["Org/Repo"]},{...roomTasks[1],title:"Review",projects:["org/repo"]}];
    h.channel=async(url,options)=>options.method==="POST" ?
        response({task:"two",...channelNote(10,"Wrong receipt","user")}) : channelPage("one");
    await h.tick();await openProject(ids);
    assert.equal(ids["project-switcher"].children.length,1);
    assert.match(projectMember(ids,"one")["aria-label"],/Review · one/);
    assert.match(projectMember(ids,"two")["aria-label"],/Review · two/);
    assert.equal(ids["channel-title"].textContent,"Review · one");
    assert.equal(projectMember(ids,"one")["aria-pressed"],"true");
    ids["channel-join"].onclick();
    ids["channel-draft"].value="First task";ids["channel-draft"].oninput();
    await ids["channel-compose"].onsubmit({preventDefault(){}});
    assert.equal(ids["channel-draft"].value,"First task");
    assert.match(ids["channel-send-error"].textContent,/unconfirmed/);
    assert.doesNotMatch(ids["channel-log"].text(),/Wrong receipt/);
});

test("RSI belongs only to Supervisor and stays out of the mobile navigation and drafts",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const button=ids["rsi-status"],reader=ids["rsi-reader"];
    h.window.innerWidth=320;h.listeners.resize();
    h.tasks=[running];h.dispatch=async()=>response({task:"one",blocks:[],todos:[]});
    h.supervisor={state:"running"};await h.tick();
    ids["supervisor-link"].onclick();await settle();
    assert.equal(button.hidden,true);
    button.onclick();assert.equal(reader.hidden,true);
    h.supervisor.rsi={phase:"disabled",state:"disabled",agent:"codex"};await h.tick();
    assert.equal(button.hidden,false);assert.equal(ids["rsi-phase"].textContent,"Off");
    ids.draft.value="Keep this draft";ids.draft.oninput();
    button.onclick();await settle();assert.equal(reader.hidden,false);assert.equal(ids["rsi-start"].hidden,false);
    assert.match(html,/<code id="rsi-start" hidden>autopilot supervisor rsi start<\/code>/);
    assert.equal(ids["rsi-latest"].hidden,true);
    assert.equal(h.location.hash,"#supervisor/rsi");
    assert.doesNotMatch(html,/<dialog id="rsi-dialog"/);
    assert.match(html,/id="rsi-back" href="#supervisor"/);
    assert.equal(ids["supervisor-link"]["aria-current"],"true");
    assert.equal(ids["brief-link"]["aria-current"],"false");
    h.window.history.back();await settle();
    assert.equal(h.location.hash,"#supervisor");assert.equal(reader.hidden,true);
    assert.equal(ids.draft.value,"Keep this draft");assert.deepEqual(h.sent,[]);
    ids["brief-link"].onclick();await settle();
    assert.ok(button.hidden);
    ids["supervisor-link"].onclick();await settle();assert.equal(button.hidden,false);
    taskRow(ids,"one").firstElementChild.onclick();await settle();assert.ok(button.hidden);
    ids["supervisor-link"].onclick();await settle();button.onclick();
    await settle();
    h.window.history.back();await settle();
    h.window.history.forward();await settle();
    assert.equal(h.location.hash,"#supervisor/rsi");assert.equal(reader.hidden,false);
    h.listeners.pagehide();
});

test("RSI updates in the task poll without marking private messages read or resetting scroll and focus",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const rsi={state:"running",agent:"claude",phase:"idle",signals:null,latest:null};
    h.supervisor={state:"running",rsi};
    h.tasks=()=>({tasks:[],retro:{at:12340,sample:10,incomplete:true}});
    await h.tick();assert.equal(ids["rsi-status"].hidden,true);
    ids["supervisor-link"].onclick();await settle();
    const reads=h.endpoints.slice(),button=ids["rsi-status"],reader=ids["rsi-reader"];
    button.onclick();assert.equal(reader.hidden,false);
    assert.equal(ids["rsi-phase"].textContent,"Idle");
    assert.match(ids["rsi-current"].textContent,/Idle · Claude/);
    assert.match(ids["rsi-detail"].textContent,/every minute/);
    assert.match(ids["rsi-signals"].textContent,/Latest retrospective .*10 tasks · Partial data/);
    assert.equal(ids["rsi-start"].hidden,true);
    reader.focus();reader.scrollTop=27;
    const signals={repeated:2,relapsed:1,validated:0};
    rsi.signals=signals;rsi.phase="queued";await h.tick();
    assert.equal(ids["rsi-phase"].textContent,"Queued");
    assert.equal(ids["rsi-signals"].textContent,"2 recurring obstacles · 1 relapse");
    rsi.phase="reviewing";rsi.started_at=12345;await h.tick();
    assert.match(ids["rsi-current"].textContent,/Reviewing · Claude · Started /);
    assert.match(button["aria-label"],/RSI progress · Reviewing/);
    assert.match(ids["rsi-detail"].textContent,/advisory/);
    const proposal='<img src=x> **Investigate**\nReview bottlenecks.';
    rsi.phase="pending";rsi.latest={at:12450,proposal,signals,acknowledged:false};await h.tick();
    assert.equal(ids["rsi-result"].querySelectorAll("strong")[0].text().trim(),"Investigate");
    assert.equal(ids["rsi-result"].querySelectorAll("img").length,0);
    const rendered=ids["rsi-result"].firstElementChild;
    assert.equal(ids["rsi-latest"].hidden,false);assert.equal(ids["rsi-signals"].textContent,"");
    assert.match(ids["rsi-result-meta"].textContent,/2 recurring obstacles · 1 relapse/);
    assert.doesNotMatch(ids["rsi-current"].textContent,/Started/);
    rsi.phase="acknowledged";rsi.latest.acknowledged=true;await h.tick();
    assert.match(ids["rsi-detail"].textContent,/confirmed receipt.*verification/);
    assert.equal(ids["rsi-phase"].textContent,"Acknowledged");
    assert.equal(ids["rsi-result"].firstElementChild,rendered);
    h.offline=true;await h.tick();await h.tick();
    assert.equal(reader.hidden,false);
    assert.match(ids["rsi-current"].textContent,/Reconnecting/);
    assert.equal(ids["rsi-result"].firstElementChild,rendered);
    assert.equal(ids["conversation-panel"].hidden,true);
    h.offline=false;await h.tick();
    assert.equal(reader.hidden,false);
    assert.match(ids["rsi-current"].textContent,/Acknowledged/);
    assert.equal(ids["conversation-panel"].hidden,true);
    assert.deepEqual(h.endpoints,reads);
    rsi.phase="reviewing";rsi.signals={repeated:0,relapsed:0,validated:1};await h.tick();
    assert.equal(ids["rsi-signals"].textContent,"1 validated lesson");
    assert.match(ids["rsi-result-meta"].textContent,/Receipt acknowledged · 2 recurring obstacles/);
    assert.equal(h.document.activeElement,reader);assert.equal(reader.scrollTop,27);
    assert.deepEqual(h.endpoints,reads);assert.deepEqual(h.sent,[]);
    h.window.history.back();await settle();
    assert.equal(h.endpoints.length,reads.length+1);
    assert.match(h.endpoints.at(-1),/^\/api\/supervisor\/messages/);
});

test("RSI errors stay plain text and stale results disappear with the review",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    const error="<script>failure</script>";
    const rsi={state:"running",agent:"devin",phase:"error",latest:{error,at:null,signals:null}};
    h.supervisor={state:"running",rsi};
    await h.tick();ids["supervisor-link"].onclick();await settle();ids["rsi-status"].onclick();
    assert.equal(ids["rsi-result"].text().trim(),error);assert.equal(ids["rsi-result"].querySelectorAll("script").length,0);
    assert.equal(ids["rsi-result-meta"].textContent,"");
    assert.match(ids["rsi-result-title"].textContent,/error/);
    rsi.latest=null;
    for(const [phase,label] of [["paused","Paused"],["offline","Offline"],["unknown","Unknown"],["bogus","Unknown"]]){
        rsi.phase=phase;await h.tick();assert.equal(ids["rsi-phase"].textContent,label);
        assert.ok(ids["rsi-latest"].hidden);
    }
    delete h.supervisor.rsi;await h.tick();
    assert.ok(ids["rsi-status"].hidden);assert.match(ids["rsi-current"].textContent,/Unknown/);
    assert.equal(ids["conversation-panel"].hidden,true);
});


test("a direct RSI URL polls live evidence without touching any conversation",async()=>{
    const h=harness(null,false,new Map(),true,"#supervisor/rsi"),{ids}=h;
    await settle();
    const active=[{task:"one",at:104,reviewed:101,proposal:"<img src=x> Verify the retry."}];
    const sample={task:"one",metrics:{round:1,done:2,total:3,passing:4},at:99,level:"ok"};
    const rsi={state:"running",agent:"codex",phase:"idle",active};
    h.supervisor={state:"running",rsi};
    h.tasks=()=>({tasks:[running],health:{progress:[sample]}});
    await h.tick();
    const list=ids["rsi-tasks"],link=list.querySelectorAll("a")[0];
    assert.equal(ids["rsi-reader"].hidden,false);
    assert.equal(h.location.hash,"#supervisor/rsi");
    assert.equal(ids["workspace-title"].textContent,"RSI");
    assert.match(ids["rsi-summary"].textContent,/Last scan .*1 of 1 checked/);
    assert.equal(link.href,"#tasks/one/conversation");
    assert.equal(link.textContent,running.title);
    assert.match(list.text(),/Needs review.*2\/3 steps done.*4 checks passing.*Reviewed.*Verify the retry/s);
    assert.equal(list.querySelectorAll("img").length,0);
    link.focus();active[0].acknowledged=true;await h.tick();
    assert.equal(h.document.activeElement,link);
    assert.equal(list.querySelectorAll("a")[0],link);
    assert.match(list.text(),/Acknowledged/);
    active.splice(0);sample.wait_reason="ci";await h.tick();
    assert.match(ids["rsi-summary"].textContent,/Waiting for the first RSI scan/);
    assert.match(list.text(),/Waiting for CI.*Sampled/s);
    assert.doesNotMatch(list.text(),/Reviewed|Verify the retry/);
    sample.wait_reason="user";sample.metrics.seconds=7380;
    active.push({task:"one",at:105,proposal:"Check for a reply."});await h.tick();
    assert.match(list.text(),/Awaiting decision · 2h 03m.*Check for a reply/s);
    assert.doesNotMatch(list.text(),/Needs review/);
    h.tasks=[];await h.tick();
    assert.equal(list.children.length,0);
    assert.match(ids["rsi-summary"].textContent,/No supervised tasks/);
    assert.deepEqual(h.endpoints,[]);
    ids["brief-link"].onclick();await settle();assert.equal(h.location.hash,"#briefing");
    assert.equal(ids["supervisor-link"]["aria-current"],"false");
});

test("Supervisor accepts the first task request without a project and only links confirmed task IDs",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.supervisor={state:"idle",unread:2};
    await h.tick();
    assert.deepEqual(h.endpoints,[]);
    assert.match(ids["supervisor-link"]["aria-label"],/2 unread/);
    h.window.innerWidth=360;h.listeners.resize();
    ids["task-picker-toggle"].onclick();
    ids["supervisor-link"].onclick();await settle();
    assert.equal(ids["task-picker"].open,false);
    assert.equal(ids["supervisor-link"]["aria-current"],"true");
    assert.equal(h.document.title,"Supervisor · Autopilot");
    assert.equal(ids["workspace-tabs"].hidden,true);assert.equal(ids.details.hidden,true);
    assert.doesNotMatch(html,/message-kind|request-task|Create task/);
    assert.equal(ids["project-switcher"].querySelectorAll("button").length,0);
    assert.deepEqual(h.endpoints,["/api/supervisor/messages"]);
    assert.equal(ids.draft.value,"");
    await ids.compose.onsubmit({preventDefault(){}});
    assert.equal(h.sent.length,0);
    const request="修复登录问题，补上回归测试。";
    ids.draft.value=request;ids.draft.oninput();
    await ids.compose.onsubmit({preventDefault(){}});
    const [[recipient,body]]=h.sent;
    assert.equal(recipient,"@supervisor");assert.equal(body.content,request);
    assert.match(body.request,/^[A-Za-z0-9_-]{8,64}$/);
    assert.equal(ids.draft.value,"");assert.equal(ids.messages.querySelector(".task-links"),null);
    h.chat["@supervisor"].push({id:200,sender:"supervisor",created_at:6,content:"Created one and ghost.",tasks:["one"]});
    await h.tick();
    const links=ids.messages.querySelector(".task-links");
    assert.deepEqual(links.children.map(button=>button.textContent),["Open task one"]);
    h.tasks=[{...one,liveness:"not launched",session:""}];
    await links.firstElementChild.onclick();await settle();
    assert.equal(h.document.title,one.title+" · Autopilot");assert.equal(ids["supervisor-link"]["aria-current"],"false");
    assert.equal(ids.details.hidden,false);assert.equal(ids["workspace-tabs"].hidden,false);
    assert.equal(ids["draft-only"].hidden,true);assert.equal(ids.send.hidden,false);
    assert.equal(h.endpoints.at(-1),"/api/messages/one");
    ids["supervisor-link"].onclick();await settle();
    h.tasks=[];
    await h.tick();
    await ids.messages.querySelector(".task-links").firstElementChild.onclick();
    assert.match(ids["send-error"].textContent,/not listed/);
    h.chat["@supervisor"].at(-1).tasks=[];
    await h.tick();
    assert.equal(ids.messages.querySelector(".task-links"),null);
});

test("Supervisor drafts, task inboxes, reports and navigation stay independent across a reload",async()=>{
    const tab=new Map(),h=freshBrief(tab),{ids}=h;await settle();
    h.supervisor={state:"running"};
    h.tasks=[running];h.dispatch=async()=>response({task:"one",blocks:[],todos:[]});
    h.chat.one=[{id:1,sender:"supervisor",content:"Private task note",created_at:3}];
    h.chat["@supervisor"]=[{id:1,sender:"supervisor",content:"Direct note",created_at:3}];
    await h.tick();await settle();
    const openTask=()=>ids["brief-tasks"].querySelectorAll("button").find(b=>b.dataset.action==="one:read:").onclick();
    openTask();await settle();
    ids.draft.value="For one";ids.draft.oninput();
    ids["report-tab"].onclick();
    const before=h.endpoints.length;
    ids["supervisor-link"].onclick();await settle();
    assert.deepEqual(h.endpoints.slice(before),["/api/supervisor/messages"]);
    assert.equal(ids["report-panel"].hidden,true);
    assert.match(ids.messages.text(),/Direct note/);assert.doesNotMatch(ids.messages.text(),/Private task note/);
    assert.equal(ids.messages.querySelector(".topic-tag"),null);
    assert.equal(ids.draft.value,"");ids.draft.value="Direct draft";ids.draft.oninput();
    ids["brief-link"].onclick();await settle();openTask();await settle();
    assert.equal(ids.draft.value,"For one");
    assert.match(ids.messages.text(),/Private task note/);assert.doesNotMatch(ids.messages.text(),/Direct note/);
    await ids.compose.onsubmit({preventDefault(){}});
    assert.deepEqual(h.sent,[["one",{content:"For one",priority:"normal"}]]);
    ids["supervisor-link"].onclick();await settle();h.listeners.pagehide();
    const restored=freshBrief(tab);await settle();
    assert.equal(restored.ids["supervisor-link"]["aria-current"],"true");
    assert.equal(restored.ids.draft.value,"Direct draft");
    restored.ids["brief-link"].onclick();await settle();
    const count=restored.endpoints.length;
    await restored.tick();
    assert.equal(restored.endpoints.length,count);
});

test("Supervisor receives questions, assignments, create-only requests and follow-ups verbatim",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.supervisor={state:"running"};await h.tick();ids["supervisor-link"].onclick();await settle();
    for(const content of ["为什么登录失败？","修复登录问题，补一条回归测试。","只记录这个问题，先别做。",
                          "就在刚才那个任务上改。","Create a task: test this literal text","x".repeat(16000)]){
        ids.draft.value=content;ids.draft.oninput();
        await ids.compose.onsubmit({preventDefault(){}});
        const [to,body]=h.sent.at(-1);
        assert.equal(to,"@supervisor");
        assert.deepEqual(Object.keys(body).sort(),["content","priority","request"]);
        assert.equal(body.content,content);
        assert.equal(ids.draft.value,"");
    }
    assert.equal(h.sent.length,6);
    assert.equal(new Set(h.sent.map(([,body])=>body.request)).size,6);
});

test("legacy drafts keep their own text and retries show the exact previously submitted message",async()=>{
    for(const sent of [false,true]){
        const tab=new Map([["autopilot.reading.@supervisor",JSON.stringify({
            draft:"Review changes",taskRequest:true,priority:"high",
            ...(sent ? {request:"task-request-1",requestTask:true,requestPriority:"normal"} : {})})]]);
        const h=freshBrief(tab),{ids}=h;await settle();
        h.supervisor={state:"running"};await h.tick();ids["supervisor-link"].onclick();await settle();
        const visible=sent ? "Create a task: Review changes" : "Review changes";
        assert.equal(ids.draft.value,visible);
        assert.equal(ids.priority.value,"high");h.listeners.pagehide();
        const resumed=freshBrief(tab);await settle();
        resumed.supervisor={state:"running"};await resumed.tick();
        assert.equal(resumed.ids.draft.value,visible);
        resumed.ids.priority.value="normal";
        await resumed.ids.compose.onsubmit({preventDefault(){}});
        assert.equal(resumed.sent[0][1].content,visible);
        assert.equal(resumed.sent[0][1].request==="task-request-1",sent);
    }
});

test("Supervisor rejects mismatched receipts and retries the same draft with one request ID",async()=>{
    const tab=new Map(),h=freshBrief(tab),{ids}=h;await settle();
    h.supervisor={state:"running"};await h.tick();ids["supervisor-link"].onclick();await settle();
    ids.draft.value="Please create a task";ids.draft.oninput();
    h.sendFails=true;await ids.compose.onsubmit({preventDefault(){}});
    h.sendFails=false;
    h.directPost=async()=>response({id:1,task_id:"one",sender:"user",receiver:"supervisor",content:ids.draft.value});
    await ids.compose.onsubmit({preventDefault(){}});
    assert.equal(ids.draft.value,"Please create a task");assert.match(ids["send-error"].textContent,/unconfirmed/);
    assert.equal(ids.messages.children.length,0);
    h.listeners.pagehide();
    const resumed=freshBrief(tab);await settle();
    resumed.supervisor={state:"running"};await resumed.tick();
    await resumed.ids.compose.onsubmit({preventDefault(){}});
    assert.equal(new Set([...h.sent,...resumed.sent].map(([,body])=>body.request)).size,1);
    assert.equal(resumed.ids.draft.value,"");
    resumed.ids.draft.value="Please create a task";resumed.ids.draft.oninput();
    await resumed.ids.compose.onsubmit({preventDefault(){}});
    assert.notEqual(resumed.sent[1][1].request,h.sent[0][1].request);
});

test("Supervisor explains stored messages and blocks incompatible sessions without losing drafts",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    ids["supervisor-link"].onclick();await settle();
    const notice=ids["supervisor-notice"];
    assert.equal(ids.send.disabled,true);
    ids.draft.value="Keep my message";ids.draft.oninput();
    h.supervisor={state:"legacy",direct_capability:"unavailable",detail:"The current session has no direct messaging."};
    await h.tick();await settle();
    assert.equal(ids["workspace-title"].textContent,"Supervisor");
    assert.equal(ids["task-heading"].hidden,true);
    assert.equal(ids.empty.hidden,true);
    assert.equal(ids.send.disabled,true);assert.equal(notice.hidden,false);
    assert.equal(ids["draft-only"].hidden,false);assert.equal(ids.send.hidden,true);
    assert.equal(notice.textContent,h.supervisor.detail);
    assert.equal(notice.parentNode,ids["chat-prompt"]);
    await ids.compose.onsubmit({preventDefault(){}});
    assert.equal(h.sent.length,0);
    h.supervisor={state:"running"};await h.tick();
    assert.equal(ids.send.disabled,false);assert.equal(notice.hidden,true);
    assert.equal(ids["draft-only"].hidden,true);assert.equal(ids.send.hidden,false);
    assert.equal(notice.parentNode,ids.compose);
    h.directPost=async()=>({ok:false,status:409,json:async()=>({
        direct_capability:"unverified",error:"Cannot verify direct messaging."})});
    await ids.compose.onsubmit({preventDefault(){}});
    assert.equal(ids.send.disabled,true);assert.match(notice.textContent,/Cannot verify/);
    assert.equal(ids.empty.hidden,true);
    await h.tick();
    h.directPost=async()=>({ok:false,status:409,json:async()=>({error:"Upgrade an older session."})});
    await ids.compose.onsubmit({preventDefault(){}});
    assert.equal(ids.send.disabled,true);assert.match(notice.textContent,/unverified/);
    h.supervisor={state:"legacy",detail:"The previous server assumed an older session."};
    await h.tick();
    assert.equal(ids.empty.hidden,true);
    assert.doesNotMatch(notice.textContent,/older|upgrade/i);
    assert.equal(ids.draft.value,"Keep my message");assert.equal(ids.messages.children.length,0);
    h.directPost=null;
    for (const state of ["paused","unavailable","waiting"]) {
        h.supervisor={state,detail:state+" · Messages are kept."};await h.tick();
        assert.equal(ids["draft-only"].hidden,true);assert.equal(ids.send.hidden,false);
        assert.equal(notice.textContent,h.supervisor.detail);assert.equal(ids.send.disabled,false);
    }
    await ids.compose.onsubmit({preventDefault(){}});
    assert.equal(ids.draft.value,"");assert.match(ids.messages.text(),/Keep my message/);
    h.offline=true;await h.tick();
    assert.equal(ids.send.disabled,true);assert.match(notice.textContent,/unknown/);
});

test("A delayed Supervisor receipt survives navigation and cannot submit the task request twice",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.supervisor={state:"running"};await h.tick();
    ids["supervisor-link"].onclick();await settle();
    ids.draft.value="Inspect the report";ids.draft.oninput();
    let finish;
    h.directPost=body=>new Promise(resolve=>finish=()=>resolve(response({id:7,task_id:"@supervisor",
        sender:"user",receiver:"supervisor",created_at:6,content:body.content})));
    const sent=ids.compose.onsubmit({preventDefault(){}});
    ids["brief-link"].onclick();ids["supervisor-link"].onclick();await settle();
    assert.equal(ids.send.disabled,true);
    await ids.compose.onsubmit({preventDefault(){}});
    assert.equal(h.sent.length,1);
    finish();await sent;
    assert.equal(ids.send.disabled,false);assert.equal(ids.draft.value,"");
    assert.equal(ids.messages.querySelector(".receipt").title,"Saved in Supervisor inbox");
});

test("Supervisor keeps complete Markdown in both directions on narrow and wide screens",async()=>{
    const h=freshBrief(),{ids}=h;await settle();
    h.supervisor={state:"running"};
    const content="检查结果。".repeat(500)+"\n\n~~~\nlast line\n~~~\n\n**End**";
    h.chat["@supervisor"]=["user","supervisor"].map((sender,i)=>({id:i+1,created_at:i+1,sender,content,status:"read"}));
    await h.tick();await ids["supervisor-link"].onclick();await settle();
    const bodies=ids.messages.children.map(row=>row.querySelector(".markdown"));
    assert.equal(bodies.length,2);
    for (const width of [320,1800,390]) {
        h.window.innerWidth=width;
        h.listeners.resize();
        assert.equal(ids.messages.querySelectorAll("details").length,0);
        for(const [i,row] of ids.messages.children.entries()) {
            assert.equal(row.querySelector(".markdown"),bodies[i]);
            assert.ok(!row.hidden && bodies[i].text().includes("检查结果。".repeat(500)));
            assert.equal(bodies[i].querySelectorAll("code")[0].textContent,"last line");
            assert.ok(bodies[i].text().endsWith("End"));
        }
    }
    await ids.messages.children[1].querySelector(".copy-source").onclick();
    assert.equal(h.copied,content);
});

test("marked decisions, blockers, results and priority alerts always show the full message",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const tags=["[decision]","[needs-user]","[blocked]","[blocker]","[result]","[verification]","[acceptance:2:3]","[high]","[urgent]","",""];
    h.chat.one=tags.map((tag,i)=>({id:i+1,sender:"supervisor",priority:tag?1:i===tags.length-1?3:2,
        content:"[topic:#307] "+tag+" "+"Details ".repeat(80),created_at:i+1,status:"read"}));
    await h.tick();await settle();
    assert.equal(ids.messages.children.length,tags.length);
    assert.equal(ids.messages.querySelector(".message-detail"),null);
    for(const row of ids.messages.children) assert.match(row.querySelector(".markdown").text(),/Details/);
});

test("normal updates show questions and links at the end of a long reply",async()=>{
    const h=harness(),{ids}=h;await settle();h.tasks=[one];
    const endings=["是否确认？请回复。","Should I continue?","Approve? Please confirm.","[Build](https://example.org/?id=123)"];
    h.chat.one=endings.map((text,i)=>({id:i+1,sender:"supervisor",priority:1,created_at:i+1,status:"read",
        content:"[topic:#307] "+"Status update. ".repeat(60)+text}));
    await h.tick();await settle();
    for (const [i,row] of ids.messages.children.entries()) {
        assert.equal(row.querySelectorAll("details").length,0);
        assert.ok(row.querySelector(".markdown").text().endsWith(i===3?"Build":endings[i]));
    }
    assert.equal(ids.messages.children[3].querySelectorAll("a")[0].href,"https://example.org/?id=123");
});
