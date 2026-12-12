#!/usr/bin/env python3
"""Headless check: load the prototype, run scripted steps, save screenshots.
usage: shoot.py <outdir> [width height]"""
import json, subprocess, sys, time, os, base64, urllib.request, websocket, tempfile, socket

OUT = sys.argv[1]; W = int(sys.argv[2]) if len(sys.argv) > 2 else 1440; H = int(sys.argv[3]) if len(sys.argv) > 3 else 960
os.makedirs(OUT, exist_ok=True)
ROOT = os.environ.get("SHOOT_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
s = socket.socket(); s.bind(("127.0.0.1", 0)); PORT = int(os.environ.get("SHOOT_PORT") or s.getsockname()[1]); s.close()
srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "-d", ROOT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
s = socket.socket(); s.bind(("127.0.0.1", 0)); DP = s.getsockname()[1]; s.close()
ud = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
chrome = subprocess.Popen(["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--headless=new", "--disable-gpu", f"--remote-debugging-port={DP}", f"--user-data-dir={ud}", f"--window-size={W},{H}", "--hide-scrollbars", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(60):
        try:
            tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{DP}/json")); break
        except Exception: time.sleep(.25)
    page = [t for t in tabs if t["type"] == "page"][0]
    ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=30)
    n = [0]; logs = []
    def cmd(m, **p):
        n[0] += 1; ws.send(json.dumps({"id": n[0], "method": m, "params": p}))
        while True:
            r = json.loads(ws.recv())
            if r.get("method") == "Runtime.consoleAPICalled": logs.append(" ".join(str(a.get("value", a.get("description"))) for a in r["params"]["args"]))
            if r.get("method") == "Runtime.exceptionThrown": logs.append("EXC " + json.dumps(r["params"]["exceptionDetails"])[:600])
            if r.get("id") == n[0]: return r.get("result", {})
    def js(e):
        r = cmd("Runtime.evaluate", expression=e, awaitPromise=True, returnByValue=True)
        return r.get("result", {}).get("value", r)
    def shot(name):
        d = cmd("Page.captureScreenshot", format="png")["data"]
        open(f"{OUT}/{name}.png", "wb").write(base64.b64decode(d)); print("shot", name)
    cmd("Runtime.enable"); cmd("Page.enable")
    mobile = W < 520
    cmd("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=2, mobile=mobile)
    cmd("Page.navigate", url=f"http://127.0.0.1:{PORT}/index.html?team" + os.environ.get("SHOOT_QS", ""))
    time.sleep(2.5)
    js("localStorage.clear()"); cmd("Page.reload"); time.sleep(2.5)
    steps = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "steps.json")))
    for st in steps:
        if "js" in st: print(st.get("label", ""), "->", js(st["js"]))
        if "wait" in st: time.sleep(st["wait"])
        if "shot" in st: shot(st["shot"])
    print("\n".join(logs) or "no console output")
finally:
    chrome.kill(); srv.kill()
