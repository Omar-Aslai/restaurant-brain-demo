#!/usr/bin/env python3
"""Record a narrated walkthrough video of the prototype.
usage: demo.py <out.mp4>
Headless Chrome + CDP screencast -> timestamped frames -> ffmpeg (h264, 30fps CFR).
A fake cursor and caption pill are injected into the page; clicks are real CDP mouse events."""
import json, subprocess, sys, time, os, base64, urllib.request, websocket, tempfile, socket, threading, shutil

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "demo.mp4")
W, H, DSF = 1600, 1000, 1.2
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FR = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"), prefix="demo-frames-")

def freeport():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

PORT, DP = freeport(), freeport()
srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "-d", ROOT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
ud = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
chrome = subprocess.Popen(["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--headless=new", "--disable-gpu",
    f"--remote-debugging-port={DP}", f"--user-data-dir={ud}", f"--window-size={W},{H}", "--hide-scrollbars", "about:blank"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

frames = []  # (timestamp, path)
lock = threading.Lock(); pending = {}; nid = [0]

def main():
    for _ in range(80):
        try: tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{DP}/json")); break
        except Exception: time.sleep(.25)
    page = [t for t in tabs if t["type"] == "page"][0]
    ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=60)

    def reader():
        while True:
            try: r = json.loads(ws.recv())
            except Exception: return
            if r.get("method") == "Page.screencastFrame":
                p = r["params"]; path = f"{FR}/{len(frames):06d}.jpg"
                open(path, "wb").write(base64.b64decode(p["data"]))
                frames.append((p["metadata"]["timestamp"], path))
                send("Page.screencastFrameAck", sessionId=p["sessionId"], _wait=False)
            elif "id" in r and r["id"] in pending:
                pending[r["id"]]["r"] = r; pending[r["id"]]["e"].set()
    threading.Thread(target=reader, daemon=True).start()

    def send(m, _wait=True, **p):
        with lock:
            nid[0] += 1; i = nid[0]
            if _wait: pending[i] = {"e": threading.Event()}
            ws.send(json.dumps({"id": i, "method": m, "params": p}))
        if not _wait: return
        pending[i]["e"].wait(30); return pending.pop(i).get("r", {}).get("result", {})

    def js(e):
        r = send("Runtime.evaluate", expression=e, awaitPromise=True, returnByValue=True)
        return r.get("result", {}).get("value")

    send("Page.enable"); send("Runtime.enable")
    send("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=DSF, mobile=False)
    send("Page.navigate", url=f"http://127.0.0.1:{PORT}/index.html?team"); time.sleep(2)
    js("localStorage.clear()"); send("Page.reload"); time.sleep(2.5)
    js("document.fonts.ready.then(()=>1)")

    # overlay: cursor + caption
    js(r"""(()=>{const st=document.createElement('style');st.textContent=`
      #dcur{position:fixed;left:0;top:0;width:22px;height:22px;z-index:99999;pointer-events:none;transition:transform .7s cubic-bezier(.45,.05,.25,1);transform:translate(800px,520px)}
      #dcur svg{filter:drop-shadow(0 2px 4px rgba(0,0,0,.35))}
      #dring{position:fixed;width:36px;height:36px;margin:-18px 0 0 -18px;border-radius:50%;border:2px solid #2C67F5;z-index:99998;pointer-events:none;opacity:0}
      #dring.go{animation:dr .5s ease-out}@keyframes dr{from{opacity:.9;transform:scale(.4)}to{opacity:0;transform:scale(1.4)}}
      #dcap{position:fixed;left:50%;bottom:26px;transform:translate(-50%,12px);z-index:99997;pointer-events:none;background:#171717;color:#fff;font:500 19px/1.35 Satoshi,system-ui;padding:12px 22px;border-radius:999px;opacity:0;transition:opacity .35s,transform .35s;white-space:nowrap;box-shadow:0 8px 30px rgba(0,0,0,.18)}
      #dcap.on{opacity:1;transform:translate(-50%,0)} #dcap b{color:#8FB0FF;font-weight:700}
      .stage{padding-bottom:110px!important}.device{height:calc(100vh - 190px)!important}.console{max-height:calc(100vh - 190px)!important}
      #dend{position:fixed;inset:0;z-index:100000;background:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;opacity:0;transition:opacity .6s;font-family:Satoshi,system-ui;color:#171717}
      #dend.on{opacity:1}#dend h1{font-size:54px;font-weight:900;margin:0;letter-spacing:-.02em}#dend h1 span{color:#2C67F5}#dend p{font-size:22px;color:#555;margin:0}
      `;document.head.appendChild(st);
      document.body.insertAdjacentHTML('beforeend','<div id="dring"></div><div id="dcur"><svg width="22" height="22" viewBox="0 0 22 22"><path d="M3 2l15 8.5-6.6 1.6L8.6 19z" fill="#171717" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg></div><div id="dcap"></div>');})()""")

    pos = [800, 520]
    def cap(text, hold=0):
        js(f"(()=>{{const c=document.getElementById('dcap');c.classList.remove('on');setTimeout(()=>{{c.innerHTML={json.dumps(text)};c.classList.add('on')}},220)}})()")
        time.sleep(0.5 + hold)
    def capoff(): js("document.getElementById('dcap').classList.remove('on')")
    def center(sel):
        return js(f"(()=>{{const e=document.querySelector({json.dumps(sel)});if(!e)return null;e.scrollIntoView({{block:'nearest'}});const r=e.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]}})()")
    def move(x, y, dur=0.75):
        js(f"(()=>{{const c=document.getElementById('dcur');c.style.transitionDuration='{dur}s';c.style.transform='translate({x-3}px,{y-2}px)'}})()")
        time.sleep(dur + 0.08); pos[:] = [x, y]
        send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
    def click(sel, pause=0.25):
        c = center(sel)
        if not c: print("MISSING", sel); return
        move(*c); time.sleep(pause)
        js(f"(()=>{{const r=document.getElementById('dring');r.style.left='{c[0]}px';r.style.top='{c[1]}px';r.classList.remove('go');void r.offsetWidth;r.classList.add('go')}})()")
        for t in ("mousePressed", "mouseReleased"):
            send("Input.dispatchMouseEvent", type=t, x=c[0], y=c[1], button="left", clickCount=1); time.sleep(0.06)
    def typ(text, cps=16):
        for ch in text:
            send("Input.insertText", text=ch); time.sleep(1 / cps)
    def enter():
        for t in ("keyDown", "keyUp"):
            send("Input.dispatchKeyEvent", type=t, key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r" if t == "keyDown" else None) if t == "keyDown" else send("Input.dispatchKeyEvent", type=t, key="Enter", code="Enter", windowsVirtualKeyCode=13)
    def wait_answer(extra=0):
        for _ in range(60):
            if js("!document.querySelector('.thinking')"): break
            time.sleep(0.15)
        time.sleep(0.4 + extra)
    def scroll_thread(px, steps=18):
        for _ in range(steps):
            js(f"document.getElementById('thread').scrollBy(0,{px/steps})"); time.sleep(0.03)
    Q = lambda t: f'.welcome [data-ask="{t}"]'

    send("Page.startScreencast", format="jpeg", quality=88, maxWidth=int(W * DSF), maxHeight=int(H * DSF), everyNthFrame=1)
    time.sleep(0.4)
    # keep frames flowing during static holds
    js("(()=>{const d=document.createElement('div');d.style.cssText='position:fixed;left:0;top:0;width:1px;height:1px;opacity:.01;z-index:1;animation:tk 1s linear infinite';document.head.insertAdjacentHTML('beforeend','<style>@keyframes tk{to{transform:translateX(1px)}}</style>');document.body.appendChild(d)})()")

    # 1. intro
    cap("<b>Restaurant Brain</b> · Milestone 1. An owner asks, the brain answers from their own data.", 0.5)
    time.sleep(2.7)
    cap("Ten tap-to-ask test questions, grouped by what they're about", 1.0)
    move(560, 420, 1.0); time.sleep(1.2)

    # 2. busiest hours
    click(Q("What were my busiest hours last Friday?"))
    cap("It shows its work while it looks things up", 0.2)
    wait_answer()
    cap("Answer first, then one chart. Source, period and <b>data as of</b> under every answer", 3.4)

    # 3. follow-up chip
    if js("!!document.querySelector('.turn:last-child .chip')"):
        cap("The next likely question is one tap away", 0.4)
        click(".turn:last-child .chip"); wait_answer(2.4)

    # 4. typed question
    cap("Or just type it", 0.2)
    click("#askInput"); typ("What are my top 5 dishes this month?"); time.sleep(0.3)
    click("#sendBtn"); wait_answer()
    cap("Ranked, with quantities. Nothing rounded or filled in", 3.0)

    # 5. reviews / stale
    click("#suggestBtn"); time.sleep(0.9)
    cap("Every test question is also in the suggestions sheet", 1.0)
    click('#sheet [data-ask="What do reviews complain about?"]'); wait_answer()
    cap("Reviews were last loaded Nov 9, so it <b>flags stale data</b> instead of hiding it", 3.4)

    # 6. console grading
    cap("Team-only run-through console: grade each answer toward the <b>7 of 10</b> pass line", 0.6)
    for q in ("q1", "q2", "q4", "q9"):
        if js(f"!!document.querySelector('.tests li[data-id={q}] [data-grade=ok]:not([disabled])')"):
            click(f".tests li[data-id={q}] [data-grade=ok]", 0.1); time.sleep(0.35)
    time.sleep(1.4)

    # 7. never guesses
    cap("The core rule: <b>never guess</b>", 0.4)
    click("#askInput"); typ("Should I open a second location?", 18); time.sleep(0.2); click("#sendBtn"); wait_answer()
    cap("No data, so it says so instead of making something up", 3.0)

    cap("Every error code has its own screen. No blank screens, ever", 0.3)
    cap("<b>NOT_COLLECTED</b> · data we don't collect yet", 0); click('[data-edge="e1"]'); wait_answer(2.2)
    cap("<b>OUT_OF_COVERAGE</b> · outside the dates that are loaded", 0); click('[data-edge="e2"]'); wait_answer(2.2)
    cap("<b>NOT_ALLOWED</b> · a manager can't see owner-only answers like overtime", 0); click('[data-edge="e4"]'); wait_answer(2.4)
    click('[data-edge="e5"]')
    cap("<b>TIMEOUT</b> · slow query, with a retry button", 0.2)
    for _ in range(80):
        if js("!!document.querySelector('.turn:last-child [data-retry]')"): break
        time.sleep(0.15)
    time.sleep(1.4)
    click(".turn:last-child [data-retry]"); wait_answer(1.6)

    # 8. coverage
    cap("Tap <b>Data through Nov 15</b> to see what the brain knows", 0.2)
    click("#coverageBtn"); time.sleep(3.6)
    click("#sheetClose"); time.sleep(0.6)

    # 9. live switch
    cap("Flip to <b>Live /ask</b> and the same screen runs on the LLM team's backend", 0.2)
    click('#modeSeg [data-v="live"]'); time.sleep(2.6)
    click('#modeSeg [data-v="mock"]'); time.sleep(0.6)
    capoff(); time.sleep(0.4)

    # 10. end card
    js("document.body.insertAdjacentHTML('beforeend','<div id=\"dend\"><h1>Restaurant <span>Brain</span></h1><p>Milestone 1 demo · simulated data</p></div>');requestAnimationFrame(()=>requestAnimationFrame(()=>document.getElementById('dend').classList.add('on')))")
    time.sleep(3.2)
    send("Page.stopScreencast"); time.sleep(0.5)

try:
    main()
finally:
    chrome.kill(); srv.kill()

# assemble: concat demuxer with per-frame durations
fs = sorted(frames)
gaps = sorted(((b[0]-a[0]), i) for i,(a,b) in enumerate(zip(fs, fs[1:])))[-5:]
print("biggest gaps", [(round(g,2), i) for g,i in gaps], "of", len(fs))
lst = os.path.join(FR, "list.txt")
with open(lst, "w") as f:
    for (t, p), nxt in zip(fs, fs[1:] + [(fs[-1][0] + 0.1, None)]):
        f.write(f"file '{p}'\nduration {max(nxt[0] - t, 0.001):.4f}\n")
    f.write(f"file '{fs[-1][1]}'\n")
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
    "-vf", "fps=30,scale=1920:-2:flags=lanczos,format=yuv420p", "-c:v", "libx264", "-preset", "slow", "-crf", "18",
    "-movflags", "+faststart", OUT], check=True)
print("frames", len(fs), "duration", round(fs[-1][0] - fs[0][0], 1), "->", OUT)
if not os.environ.get("KEEP"): shutil.rmtree(FR, ignore_errors=True)
