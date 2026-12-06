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
        querySelector(selector) { return this.parts?.[selector] || null; }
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
    class WebSocket {
        static OPEN = 1;
        constructor(url) { this.url=url; this.sent=[]; h.sockets.push(this); }
        send(value) { this.sent.push(value); }
        close() { this.closed=true; }
    }
    class Terminal {
        constructor(options) { this.options=options; h.terms.push(this); }
        loadAddon(fit) { this.addon=fit; fit.term=this; }
        open(parent) { this.parent=parent; }
        resize(cols,rows) { this.cols=cols;this.rows=rows;this.grid=[cols,rows]; }
        write(bytes,done) { h.writes.push(Buffer.from(bytes)); done?.(); }
        scrollLines(n) { this.position=(this.position || 0)+n; }
        scrollToBottom() { this.position=0; }
        dispose() { this.disposed=true; }
    }
    class FitAddon { proposeDimensions() { return h.proposed || {cols:65,rows:19}; } }
    class ResizeObserver {
        constructor(fn) { h.resize=fn; }
        observe(element) { assert.ok([ids.viewport,ids.terminal,ids.terminal.querySelector(".xterm-screen")].includes(element)); }
        disconnect() { h.disconnects=(h.disconnects || 0)+1; }
    }
    const localStorage = {
        getItem() { if (denied) throw Error(); return stored; },
        setItem(_,value) { if (denied) throw Error(); h.saved=JSON.parse(value); }
    };
    const fetch = async (url,options) => url.startsWith("/reports/") ? h.report(url,options) : url.startsWith("/api/history/") ? {
        ok:true,json:async () => ({text:"\x1b[31mEarlier output\x1b[0m\n",retained:120})} : ({ok:!h.offline,json:async () => ({tasks:h.tasks,system:h.system})});
    vm.runInNewContext(source, {document, window, performance:{now:() => h.now || 1000}, AbortController, requestAnimationFrame:fn=>{h.afterLayout=fn;}, location:{host:"127.0.0.1:8765"},WebSocket,Terminal,
        FitAddon:{FitAddon},ResizeObserver,localStorage,matchMedia:() => media,fetch,
        setTimeout(fn) { h.tick=fn; }});
    return h;
}

const one = {id:"one", title:"<sample>",session:"autopilot-one",report:true,liveness:"running"};
const two = {...one,id:"two",title:"Second",session:"autopilot-two"};
const settle = () => new Promise(resolve => setImmediate(resolve));

test("exact active session, native grid, binary output, reconnect and disposal", async () => {
    const h=harness(), {ids}=h;
    await settle();
    assert.equal(ids.empty.textContent,"No active tasks");
    h.tasks=[one,{...two,status:"closed"}]; await h.tick();
    const [socket]=h.sockets, [term]=h.terms;
    assert.equal(socket.url,"ws://127.0.0.1:8765/terminal/one?cols=65&rows=19");
    assert.equal(term.options.disableStdin,true);
    assert.equal(ids.report.hidden,false);assert.equal(ids.report["aria-expanded"],"false");
    socket.readyState=1;socket.onopen();
    assert.equal(ids.status.dataset.state,"connecting");
    assert.deepEqual(socket.sent,["resize 65 19"]);
    assert.deepEqual(term.grid,[65,19]);
    const bytes=Uint8Array.from([27,91,51,49,109,82]);
    socket.onmessage({data:bytes.buffer});
    assert.deepEqual(h.writes,[Buffer.from(bytes)]);
    assert.equal(ids["status-text"].textContent,"Attached");
    assert.equal(ids.status.dataset.state,"attached");assert.equal(ids.status.title,"Attached");
    h.tasks=[two,one];await h.tick();
    assert.equal(h.sockets.length,1);
    ids.sessions.children[0].onclick();
    assert.ok(socket.closed && term.disposed);
    const next=h.sockets[1];
    assert.ok(next.url.includes("/two?"));
    next.onclose();assert.equal(ids.status.dataset.state,"lost");assert.equal(ids["status-text"].textContent,"Disconnected");
    ids.retry.onclick();assert.equal(h.sockets.length,3);
    h.tasks=[{...two,session:""}];await h.tick();
    assert.equal(ids["status-text"].textContent,"Unavailable");
    assert.ok(h.sockets[2].closed);
    h.tasks=[];await h.tick();
    assert.equal(ids.sessions.children.length,0);assert.equal(ids.status.dataset.state,"idle");
    assert.equal(ids.empty.textContent,"No active tasks");
});

test("a task whose session ended is listed apart from running ones, as ended and not closed, with its last sighting and the way to close it", async () => {
    const h=harness(), {ids}=h;await settle();
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    const seen=at=>({state:"active",at:Date.now()/1000-at});
    const next="close it with `autopilot stop left --outcome achieved|partial|failed`, or relaunch it with `autopilot launch left -- <cli> <arguments>`";
    const left={id:"left",title:"Left behind",session:"",report:true,liveness:"ended",detail:"session gone",
        attention:false,created:1,last_seen:seen(2*86400+3*3600+5),next};
    const blind={id:"blind",title:"Blind",session:"",liveness:"unknown",detail:"tmux: command not found",last_seen:seen(125)};
    const fresh={id:"fresh",title:"Fresh",session:"",liveness:"not launched",last_seen:null,created:1};
    assert.equal(ids["other-title"].hidden,true);
    h.tasks=[one,blind,fresh,left];await h.tick();
    // running sessions in the first list, every other open task below its own heading
    assert.deepEqual(ids.sessions.children.map(row=>row.title),["<sample>"]);
    assert.deepEqual(ids.other.children.map(row=>row.dataset.state),["unknown","not launched","ended"]);
    assert.equal(ids.count.textContent,"1");assert.equal(ids["other-count"].textContent,"3");
    assert.equal(ids["other-title"].hidden,false);
    assert.match(html,/id="other-title" hidden>Other open tasks/);
    const [unknownRow,freshRow,endedRow]=ids.other.children;
    assert.equal(endedRow.children[1].textContent,"Session ended · not closed · Last seen active, 2d 3h ago");
    assert.equal(endedRow.title,"Left behind · Session ended · not closed");
    assert.equal(unknownRow.children[1].textContent,"Session state unknown · Last seen active, 2m ago");
    assert.match(freshRow.children[1].textContent,/^Not launched · Opened /);
    for (const row of ids.other.children) assert.doesNotMatch(row.text(),/Live pane|Needs attention|running/i);
    assert.match(css,/#other button\[data-state=ended\] small[^{]*\{color:var\(--amber\)\}/);
    assert.match(css,/#other button strong \{color:var\(--muted\)\}/);
    // the task view: no terminal, the plain words, the last sighting and the command
    assert.equal(h.sockets.length,1);
    endedRow.onclick();
    assert.ok(h.sockets[0].closed);assert.equal(h.sockets.length,1);
    assert.equal(ids["status-text"].textContent,"Session ended · not closed");
    assert.equal(ids.status.dataset.state,"ended");
    assert.equal(ids.empty.textContent,"This task's session has ended, but the task was never closed.\n"
        +"Last seen active, 2d 3h ago.\nNext: "+next+".");
    assert.equal(ids.empty.dataset.selectable,"true");assert.equal(ids.retry.hidden,true);
    assert.match(css,/#empty\[data-selectable=true\] \{pointer-events:auto;user-select:text\}/);
    assert.match(css,/#status:is\(\[data-state=ended\],\[data-state=unknown\]\) \{color:var\(--amber\)\}/);
    unknownRow.onclick();
    assert.equal(ids["status-text"].textContent,"Session state unknown");assert.equal(ids.status.dataset.state,"unknown");
    assert.equal(ids.empty.textContent,"Could not tell whether this task's session is alive (tmux: command not found).\nLast seen active, 2m ago.");
    assert.equal(ids.empty.dataset.selectable,"false");
    freshRow.onclick();
    assert.equal(ids["status-text"].textContent,"Not launched");assert.equal(ids.status.dataset.state,"idle");
    assert.equal(ids.empty.textContent,"No session has been launched for this task yet.");
    // a record without the time of its last look says so by leaving the age out
    h.tasks=[{...left,last_seen:{state:"quiet",at:null}},{...blind,last_seen:null}];await h.tick();
    assert.equal(ids.other.children[0].children[1].textContent,"Session ended · not closed · Last seen quiet");
    assert.equal(ids.other.children[1].children[1].textContent,"Session state unknown");
    ids.other.children[1].onclick();
    assert.equal(ids.empty.textContent,"Could not tell whether this task's session is alive (tmux: command not found).");
    assert.equal(ids.count.textContent,"0");
    // relaunched: the same row moves back among the running sessions and attaches
    ids.other.children[0].focus();
    h.tasks=[{...left,session:"autopilot-left",liveness:"running",attention:true}];await h.tick();
    assert.equal(ids.sessions.children[0],endedRow);assert.equal(ids.other.children.length,0);
    assert.equal(endedRow.children[1].textContent.split(" · ")[0],"Needs attention");assert.equal(endedRow.title,"Left behind");
    assert.equal(ids["other-title"].hidden,true);assert.equal(h.document.activeElement,endedRow);
    assert.ok(h.sockets.at(-1).url.includes("/terminal/left?"));
});

test("four actual meters, pending values, network directions and unavailable samples", async () => {
    const h=harness(), {ids}=h;await settle();
    h.system={cpu:{state:"pending",cores:[{id:0,state:"pending"}]},network:{state:"unavailable"}};await h.tick();
    const row=ids.cores.children[0], meter=row.children[1];
    assert.equal(meter.hidden,true);assert.equal(ids.disk.textContent,"Unavailable");
    h.system={cpu:{state:"ready",cores:[{id:0,state:"ready",percent:12.3},{id:4,state:"ready",percent:83}]},
        memory:{used:1024,total:4096},disk:{used:512,total:1024,free:512},network:{state:"ready",up:2048,down:350}};
    await h.tick();
    assert.equal(ids.cpu.textContent,"2 cores");assert.equal(ids.cores.children[0],row);
    assert.equal(row.children[2].textContent,"12%");assert.equal(ids.cores.children[1].children[2].textContent,"83%");
    assert.match(ids.memory.textContent,/25%.*1.0 KiB.*4.0 KiB/);
    assert.equal(ids.disk.textContent,"50% · 512 B free");
    assert.equal(ids.network.textContent,"↑ 2.0 KiB/s  ↓ 350 B/s");
    assert.equal(meter["aria-valuenow"],"12.3");assert.equal(meter.style["--fill"],"10%");
    assert.equal(ids["memory-meter"].style["--fill"],"25%");assert.equal(ids["disk-meter"].style["--fill"],"50%");
    h.system.cpu.cores=[{id:0,state:"ready",percent:112}];await h.tick();
    assert.equal(ids.cores.children.length,1);assert.equal(meter["aria-valuenow"],"100");assert.equal(meter.dataset.level,"high");
    h.system.cpu.cores[0].percent=-1;await h.tick();assert.equal(meter.style["--fill"],"0%");
    h.offline=true;await h.tick();assert.equal(ids.memory.textContent,"Unavailable");assert.equal(ids.cores.children.length,0);
});

test("theme overrides and system changes update the same terminal in place", async () => {
    const h=harness('{"theme":"light"}'),{ids}=h;await settle();
    h.tasks=[one];await h.tick();const term=h.terms[0];
    assert.equal(term.options.theme.background,"#fdfdfd");
    assert.ok(ids["theme-light"].checked);
    assert.match(html,/role="radiogroup" aria-label="Color theme"/);
    assert.equal(html.match(/type="radio" name="theme"/g).length,3);
    h.media.change();assert.equal(term.options.theme.background,"#fdfdfd");
    ids["theme-system"].checked=true;ids["theme-system"].onchange();assert.equal(term.options.theme.background,"#12141c");
    h.media.matches=false;h.media.change();assert.equal(term.options.theme.background,"#fdfdfd");
    ids["theme-dark"].checked=true;ids["theme-dark"].onchange();h.media.change();
    assert.equal(h.saved.theme,"dark");assert.equal(h.sockets.length,1);assert.equal(h.terms.length,1);
    for (const h of [harness("{"),harness('{"theme":"invalid"}'),harness(null,true)]) {
        await settle();assert.equal(h.ids["theme-system"].checked,true);h.ids["theme-system"].onchange();h.ids.toggle.onclick();
    }
});

test("sidebar restoration, pointer capture, keyboard bounds, collapse and native viewport", async () => {
    const h=harness('{"width":300,"collapsed":true}'),{ids}=h;await settle();
    const d=ids.divider;
    assert.equal(ids.toggle["aria-expanded"],"false");
    ids.toggle.onclick();assert.equal(d["aria-valuenow"],"300");
    const key = key => d.onkeydown({key,preventDefault() {}});
    key("Home");assert.equal(d["aria-valuenow"],"180");
    key("ArrowRight");assert.equal(h.saved.width,196);key("End");key("ArrowLeft");assert.equal(h.saved.width,444);
    d.setPointerCapture = i => d.capture=i; d.hasPointerCapture=i => d.capture===i;
    d.onpointerdown({button:0,pointerId:4});d.onpointermove({pointerId:4,clientX:999});d.onlostpointercapture();
    assert.equal(h.saved.width,460);
    h.tasks=[one];await h.tick();
    const socket=h.sockets[0];socket.readyState=1;socket.onopen();
    ids.toggle.onclick();h.proposed={cols:70,rows:25};h.resize();
    assert.deepEqual(socket.sent,["resize 65 19","resize 70 25"]);assert.deepEqual(h.terms[0].grid,[70,25]);
    h.listeners.pagehide();assert.ok(socket.closed && h.terms[0].disposed);
});

test("vendored renderer interprets ANSI color and cursor positions at native width", async () => {
    const {Terminal}=require(path.join(assets,"vendor/xterm.js"));
    const {FitAddon}=require(path.join(assets,"vendor/addon-fit.js"));
    const term=new Terminal({cols:150,rows:61,allowProposedApi:true,disableStdin:true});
    term.loadAddon(new FitAddon());
    await new Promise(resolve => term.write(Buffer.from("\x1b[31mRED\x1b[2;146HFAR_R"),resolve));
    assert.equal(term.buffer.active.getLine(0).getCell(0).getFgColor(),1);
    assert.match(term.buffer.active.getLine(1).translateToString(true),/^ {145}FAR_R$/);
    assert.equal(term.buffer.active.cursorY,1);
    term.dispose();
});

test("connection indicator has a live name, focus tooltip and static reduced-motion state", () => {
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.match(html,/id="status" tabindex="0" role="status" aria-live="polite"/);
    assert.match(css,/#status:is\(:hover,:focus-visible\)::after/);
    assert.match(css,/@media\(prefers-reduced-motion:reduce\).*data-state=attached.*animation:none/);
    assert.match(css,/\.surface \{[^}]*overflow:hidden/);
});

test("wheel and page keys select frozen history or fixed application navigation without typing",async () => {
    const h=harness();await settle();h.tasks=[one];await h.tick();
    const {viewport,live,history}=h.ids,s=h.sockets[0];s.readyState=1;s.onopen();
    const key = key => viewport.onkeydown({key,preventDefault(){},stopPropagation(){}});
    const wheel = deltaY => viewport.onwheel({deltaY,deltaX:0,deltaMode:0,preventDefault(){},stopPropagation(){}});
    key("x");wheel(-64);assert.equal(s.sent.at(-1),"page-up");
    s.onmessage({data:"history"});await settle();
    const archive=h.terms[1];assert.equal(history.hidden,false);assert.equal(archive.position,-4);
    s.onmessage({data:new Uint8Array([27,91,109]).buffer});
    key("PageUp");assert.equal(archive.position,-22);key("PageDown");assert.equal(archive.position,-4);
    wheel(32);assert.equal(archive.position,-2);assert.deepEqual(s.sent,["resize 65 19","page-up"]);
    live.onclick();assert.ok(archive.disposed);assert.equal(history.hidden,true);
    h.now=1400;key("PageDown");s.onmessage({data:"application"});assert.equal(s.sent.at(-1),"page-down");
    assert.equal(h.terms.length,2);
});

test("rendered cell width and scrollbar constrain the fit after a sidebar or font change",async () => {
    const h=harness();await settle();h.tasks=[one];await h.tick();const host=h.ids.terminal,term=h.terms[0];
    host.clientWidth=420;host.bounds={left:260,right:680,width:420};
    let cell=9.5;
    host.parts={".xterm-screen":{getBoundingClientRect:()=>({left:host.bounds.left,width:term.cols*cell})},
        ".xterm-viewport":{offsetWidth:420,clientWidth:406}};
    const sock=h.sockets[0];sock.readyState=1;h.resize();
    assert.deepEqual(term.grid,[42,19]);assert.equal(sock.sent.at(-1),"resize 42 19");
    host.clientWidth=600;host.bounds={left:80,right:680,width:600};
    h.resize();assert.deepEqual(term.grid,[61,19]);
    assert.ok(term.cols*cell+14<=host.clientWidth);
    cell=10.25;h.readyFonts();await settle();
    assert.deepEqual(term.grid,[56,19]);assert.ok(term.cols*cell+14<=host.clientWidth);
    h.window.visualViewport.width=550;h.window.visualViewport.resize();
    assert.deepEqual(term.grid,[44,19]);assert.ok(80+term.cols*cell+14<=550);
    h.document.fonts.loadingdone();assert.equal(sock.sent.at(-1),"resize 44 19");
});

test("report iframe retains scroll across polls and reopening, handles changes, failures and stale requests", async () => {
    const h=harness('{"reportOpen":true,"reportWidth":380}'), {ids}=h;
    const requests=[];
    h.report=(url,options)=>new Promise(resolve=>requests.push({url,options,finish:(ok=true,size="10")=>resolve({ok,headers:{get:()=>size}})}));
    await settle();
    assert.equal(ids["report-message"].textContent,"No active task.");
    h.tasks=[one,two];await h.tick();
    assert.equal(requests[0].options.method,"HEAD");
    assert.equal(ids["report-message"].textContent,"Loading report…");
    requests[0].finish();await settle();
    const host=ids["report-frame"], frame=host.children[0];
    assert.equal(frame.src,"/reports/one");assert.equal(frame.getAttribute("sandbox"),"");assert.equal(frame.srcdoc,undefined);
    frame.onload();assert.equal(ids["report-message"].textContent,"");
    ids["report-close"].onclick();assert.ok(ids["report-panel"].hidden);assert.equal(h.saved.reportOpen,false);
    ids.report.onclick();await h.tick();assert.equal(host.children[0],frame);assert.equal(requests.length,1);
    h.tasks=[{...one,report_version:"two"},two];await h.tick();assert.equal(host.children.length,0);
    ids.sessions.children[1].onclick();assert.equal(requests[1].options.signal.aborted,true);
    requests[1].finish();requests[2].finish(false);await settle();
    assert.equal(host.children.length,0);assert.match(ids["report-message"].textContent,/unavailable/);
    await h.tick();assert.equal(requests.length,3);
    ids["report-refresh"].onclick();requests[3].finish(true,"0");await settle();assert.match(ids["report-message"].textContent,/empty/);
    ids["report-refresh"].onclick();requests[4].finish();await settle();assert.equal(host.children[0].src,"/reports/two");
    h.tasks=[{...two,report:false}];await h.tick();assert.equal(host.children.length,0);assert.match(ids["report-message"].textContent,/No report/);
    h.tasks=[];await h.tick();assert.match(ids["report-message"].textContent,/No active/);
    assert.equal(h.sockets.length,2);
});

test("docked report reserves the terminal and icon rail, with reversible sizing and mobile overlay", async () => {
    const h=harness('{"width":400,"collapsed":true,"reportOpen":true,"reportWidth":900}'),{ids,document}=h;
    h.report=async()=>({ok:false});await settle();h.tasks=[one,two];await h.tick();
    const bar=ids["report-divider"],width=()=>parseInt(document.body.style["--report-width"]);
    assert.equal(document.body.style["--sidebar-width"],"52px");assert.equal(width(),720);
    const row=ids.sessions.children[1];assert.equal(row["aria-label"],two.title);row.focus();row.onclick();
    assert.equal(row["aria-current"],"true");assert.equal(row.children[2].children[0].href,"#i-terminal");
    await h.tick();assert.equal(document.activeElement,row);
    ids["system-expand"].onclick();assert.equal(document.body.style["--sidebar-width"],"400px");
    assert.equal(width(),388);
    const key=key=>bar.onkeydown({key,preventDefault(){}});
    key("Home");assert.equal(width(),260);key("ArrowLeft");assert.equal(width(),276);
    key("ArrowRight");assert.equal(width(),260);key("End");assert.equal(width(),388);
    bar.setPointerCapture=i=>bar.capture=i;bar.hasPointerCapture=i=>bar.capture===i;
    bar.onpointerdown({button:0,pointerId:5});bar.onpointermove({pointerId:5,clientX:880});bar.onlostpointercapture();
    assert.equal(h.saved.reportWidth,320);
    h.proposed={cols:74,rows:28};h.resize();assert.deepEqual(h.terms.at(-1).grid,[74,28]);
    h.window.innerWidth=500;h.listeners.resize();assert.ok(bar.hidden);assert.equal(ids["report-panel"].hidden,false);
    ids["report-close"].onclick();assert.equal(document.activeElement,ids.report);
    const left = html.match(/<aside id="sidebar">([\s\S]*?)<\/aside>/)[1];
    const right = html.match(/<aside id="report-sidebar"[^>]*>([\s\S]*?)<\/aside>/)[1];
    const main = html.match(/<main>([\s\S]*?)<\/main>/)[1];
    assert.match(left,/<header class="brand">\s*<svg[^>]*>[\s\S]*?<\/svg>\s*<span>Autopilot<\/span>\s*<button id="toggle"/);
    assert.match(left,/<nav id="sessions"/);
    assert.match(right,/^\s*<button id="report"[^>]+aria-label="Open task report"/);
    assert.match(right,/<section id="report-panel"[\s\S]*?<header>[\s\S]*?id="report-refresh"[\s\S]*?id="report-close"/);
    assert.doesNotMatch(main,/id="(?:toggle|report|report-close)"/);
    assert.equal(ids.report.hidden,false);
    h.tasks=[];await h.tick();assert.equal(ids.report.hidden,false);
    ids.report.onclick();assert.equal(ids["report-message"].textContent,"No active task.");
    assert.equal(document.activeElement,ids["report-close"]);
    ids.toggle.onclick();assert.equal(ids.toggle["aria-expanded"],"false");
    ids["report-close"].onclick();assert.equal(document.activeElement,ids.report);
    h.window.innerWidth=800;h.listeners.resize();ids.toggle.onclick();
    assert.equal(ids.divider["aria-valuemax"],"346"); // 400px terminal + 6px divider + 48px report rail
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    assert.match(css,/var\(--right-track,48px\)/);
    assert.match(css,/width:min\(var\(--report-width\),calc\(100% - 72px\)\)/);
    for (const mode of ["System","Light","Dark"]) {
        assert.ok(html.includes('<label title="'+mode+'"><input type="radio"'));
        assert.ok(html.includes('aria-label="'+mode+'"><span><svg aria-hidden="true"><use href="#i-'+mode.toLowerCase()+'"/>'));
    }
});

test("history, theme and report survive changes from two docked panels to mobile rails", async () => {
    const h=harness('{"width":400,"reportWidth":600}'), {ids}=h;
    h.report=async()=>({ok:true,headers:{get:()=>"20"}});
    await settle();h.tasks=[one,two];await h.tick();
    const [term]=h.terms, [socket]=h.sockets;
    socket.readyState=1;socket.onopen();
    ids.report.onclick();await settle();
    const frame=ids["report-frame"].firstElementChild;
    ids.viewport.onkeydown({key:"PageUp",preventDefault(){},stopPropagation(){}});
    socket.onmessage({data:"history"});await settle();
    const history=h.terms[1];
    const toolbar=html.match(/<header class="toolbar">([\s\S]*?)<\/header>/)[1];
    assert.doesNotMatch(toolbar,/id="history-tools"/);
    assert.match(html,/<\/header>\s*<div id="history-tools"[^>]*>[\s\S]*?<\/div>\s*<section[^>]+id="viewport"/);

    function fitWorkspace(left,right) {
        // Supply host measurements after layout, including the terminal insets.
        const host=ids.terminal, width=right-left;
        host.bounds={left,right,width};host.clientWidth=width;
        host.parts={".xterm-screen":{getBoundingClientRect:()=>({left,width:term.cols*8})}};
        h.proposed={cols:200,rows:24};h.resize();
        assert.equal(term.cols,Math.floor((width-1)/8));
        assert.deepEqual(history.grid,term.grid);
        assert.equal(socket.sent.at(-1),"resize "+term.cols+" 24");
    }
    assert.equal(h.document.body.style["--report-width"],"388px");
    fitWorkspace(427,785);
    ids["theme-light"].checked=true;ids["theme-light"].onchange();
    assert.equal(term.options.theme.background,"#fdfdfd");assert.equal(history.options.theme,term.options.theme);
    ids.toggle.onclick();fitWorkspace(73,573);
    h.window.innerWidth=360;h.window.visualViewport.width=360;h.listeners.resize();
    assert.equal(h.document.body.dataset.docked,"false");fitWorkspace(62,302);
    ids["report-close"].onclick();ids.report.onclick();await h.tick();
    assert.equal(ids["report-frame"].firstElementChild,frame);assert.equal(h.sockets.length,1);
    assert.equal(ids.history.hidden,false);ids.live.onclick();assert.equal(h.document.activeElement,ids.viewport);
    ids.sessions.children[0].focus();h.tasks=[two];await h.tick();
    assert.equal(h.document.activeElement,ids.sessions.children[0]);assert.equal(h.document.activeElement.title,two.title);
    h.tasks=[];await h.tick();assert.equal(h.document.activeElement,ids.toggle);
    assert.equal(ids["report-frame"].children.length,0);
});


test("fit includes rendered glyph overflow and uses the hidden scrollbar space", async () => {
    const h=harness();await settle();h.tasks=[one];await h.tick();
    const host=h.ids.terminal,term=h.terms[0];
    host.clientWidth=640;host.bounds={left:0,right:640,width:640};
    host.parts={".xterm-screen":{getBoundingClientRect:()=>({left:0,width:term.cols*8})}};

    h.resize();
    assert.equal(term.cols,79);
    assert.ok(term.cols*(8+1/64)<640);
    // xterm retains off-grid cells when a row shrinks. Keep its row clipping;
    // allow only the subpixel glyph edge, not the retained old columns.
    const css=fs.readFileSync(path.join(assets,"console.css"),"utf8");
    const row=css.match(/\.xterm \.xterm-rows > div \{([^}]+)\}/)[1];
    assert.doesNotMatch(row,/overflow\s*:\s*visible/);
    assert.match(row,/padding-right:1px/);
    assert.match(row,/box-sizing:content-box/);
});
