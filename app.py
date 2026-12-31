#!/usr/bin/env python3
# IP精灵带面板版：代理池 + API + 流量曲线 + 子页访问
import json, os, random, threading, time, uuid
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
import requests
from flask import Flask, jsonify, request, render_template_string

app = Flask(__name__)
DATA_FILE = "data.json"
HEADERS = {"User-Agent": "Mozilla/5.0 TrafficFairy/2.0"}
tasks, proxies, logs = {}, [], []
state = {"running": False}
settings = {"interval_seconds": 30, "auto_start": False, "shutdown_at": "", "curve": [100] * 24}

class Links(HTMLParser):
    def __init__(self): super().__init__(); self.links = []
    def handle_starttag(self, tag, attrs):
        if tag == "a":
            for k, v in attrs:
                if k == "href" and v: self.links.append(v)

def save_data():
    json.dump({"tasks": tasks, "proxies": proxies, "settings": settings},
              open(DATA_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

def load_data():
    global tasks, proxies
    if os.path.exists(DATA_FILE):
        try:
            d = json.load(open(DATA_FILE, encoding="utf-8"))
            tasks, proxies = d.get("tasks", {}), d.get("proxies", [])
            settings.update(d.get("settings", {}))
        except Exception: pass

def add_log(msg):
    logs.append(f"[{datetime.now():%H:%M:%S}] {msg}"); del logs[:-200]

def test_proxy(proxy, timeout=8):
    try:
        return requests.get("http://httpbin.org/ip", proxies={"http": proxy, "https": proxy}, headers=HEADERS, timeout=timeout).status_code == 200
    except Exception: return False

def get_proxy_obj():
    h = [p for p in proxies if p.get("ok")]
    return random.choice(h) if h else None

def do_fetch(url, proxy=None):
    start = time.time()
    try:
        r = requests.get(url, proxies={"http": proxy, "https": proxy} if proxy else None, headers=HEADERS, timeout=15)
        return r.status_code, round(time.time() - start, 2), r.text
    except Exception as e:
        return None, round(time.time() - start, 2), str(e)

def visit_task(task):
    pobj = get_proxy_obj(); proxy = pobj["proxy"] if pobj else None
    if pobj: pobj["uses"] = pobj.get("uses", 0) + 1
    if task.get("sources") and random.random() > task.get("direct_ratio", 0.2):
        try: src = random.choices(task["sources"], weights=[s.get("ratio", 1) for s in task["sources"]])[0]
        except Exception: src = None
        if src: do_fetch(src["url"], proxy); task["pv"] += 1; add_log(f"来源 {src['url']}")
    status, elapsed, html = do_fetch(task["url"], proxy)
    task["tests"] += 1; task["total_time"] += elapsed; task["pv"] += 1
    if status == 200: task["ok"] += 1
    task["done"] += 1
    if task.get("mode") == "积分模式": task["points"] += 1
    add_log(f"{task['url']} -> {status} {elapsed}s via {proxy or 'direct'}")
    if task.get("subpage_enabled") and task.get("subpage_max", 0) > 0:
        try: max_n = int(task["subpage_max"])
        except Exception: max_n = 2
        n = random.randint(1, max(max_n, 1)); urls = []
        if task.get("subpage_mode") == "refresh": urls = [task["url"]] * n
        elif html:
            try:
                parser = Links(); parser.feed(html)
                found = [urljoin(task["url"], h) for h in parser.links]
                if task.get("subpage_mode") != "random_all":
                    found = [u for u in found if urlparse(u).netloc == urlparse(task["url"]).netloc]
                filt = task.get("subpage_filter", "").strip()
                if filt: found = [u for u in found if filt in u]
                random.shuffle(found); urls = found[:n]
            except Exception: pass
        for u in urls:
            s2, e2, _ = do_fetch(u, proxy)
            task["tests"] += 1; task["total_time"] += e2; task["pv"] += 1
            if s2 == 200: task["ok"] += 1
            time.sleep(min(int(task.get("subpage_stay_seconds", 5)), 30))
    time.sleep(min(max(int(task.get("stay_seconds", 10)), 0), 60))
    save_data(); return {"status": status, "time": elapsed, "proxy": proxy, "done": task["done"]}

def curve_allow():
    try: return random.randint(0, 100) < int(settings["curve"][datetime.now().hour])
    except Exception: return True

def scheduler():
    while True:
        if state["running"]:
            if settings.get("shutdown_at") and datetime.now().strftime("%H:%M") == settings["shutdown_at"]:
                state["running"] = False; add_log("到达定时关机时间，已停止")
            else:
                for task in list(tasks.values()):
                    if not task.get("enabled") or task["done"] >= task["daily_target"] or not curve_allow(): continue
                    visit_task(task); time.sleep(2)
                try: time.sleep(int(settings.get("interval_seconds", 30)))
                except Exception: time.sleep(10)
        else: time.sleep(1)

def new_task(d):
    return {"id": uuid.uuid4().hex[:8], "url": d.get("url", ""), "enabled": True, "mode": d.get("mode", "流量模式"),
            "daily_target": int(d.get("daily_target", 100)), "stay_seconds": int(d.get("stay_seconds", 10)),
            "subpage_enabled": bool(d.get("subpage_enabled")), "subpage_max": int(d.get("subpage_max", 2)),
            "subpage_mode": d.get("subpage_mode", "random_same"), "subpage_stay_seconds": int(d.get("subpage_stay_seconds", 5)),
            "subpage_filter": d.get("subpage_filter", ""), "direct_ratio": float(d.get("direct_ratio", 0.2)),
            "sources": d.get("sources", []), "done": 0, "pv": 0, "ok": 0, "tests": 0, "total_time": 0.0,
            "points": 0, "created_at": datetime.now().isoformat()}

@app.get("/api/health")
def health(): return jsonify({"ok": True, "running": state["running"]})

@app.get("/api/settings")
def get_settings(): return jsonify(settings)

@app.post("/api/settings")
def set_settings():
    d = request.get_json(silent=True) or {}
    if "interval_seconds" in d: settings["interval_seconds"] = int(d["interval_seconds"])
    if "auto_start" in d: settings["auto_start"] = bool(d["auto_start"])
    if "shutdown_at" in d: settings["shutdown_at"] = str(d["shutdown_at"])
    if "curve" in d and len(d["curve"]) == 24: settings["curve"] = [max(0, min(100, int(x))) for x in d["curve"]]
    save_data(); return jsonify(settings)

@app.post("/api/start")
def start(): state["running"] = True; return jsonify({"running": True})

@app.post("/api/stop")
def stop(): state["running"] = False; return jsonify({"running": False})

@app.post("/api/proxies")
def add_proxies():
    d = request.get_json(silent=True) or {}
    items = d.get("proxies") or ([d["proxy"]] if d.get("proxy") else d.get("text", "").splitlines())
    for p in items:
        p = str(p).strip()
        if p and p not in [x["proxy"] for x in proxies]: proxies.append({"proxy": p, "ok": None, "uses": 0})
    save_data(); return jsonify({"count": len(proxies)})

@app.get("/api/proxies")
def list_proxies(): return jsonify(proxies)

@app.delete("/api/proxies/<int:idx>")
def del_proxy(idx):
    if 0 <= idx < len(proxies): proxies.pop(idx)
    save_data(); return jsonify({"ok": True})

@app.post("/api/proxies/test")
def test_all():
    for p in proxies: p["ok"] = test_proxy(p["proxy"])
    save_data(); return jsonify({"ok": sum(1 for p in proxies if p["ok"]), "total": len(proxies)})

@app.post("/api/tasks")
def add_task():
    d = request.get_json(silent=True) or {}
    if not d.get("url", "").startswith(("http://", "https://")): return jsonify({"error": "url 不正确"}), 400
    t = new_task(d); tasks[t["id"]] = t; save_data(); return jsonify(t)

@app.get("/api/tasks")
def list_tasks(): return jsonify(list(tasks.values()))

@app.patch("/api/tasks/<tid>")
def patch_task(tid):
    if tid not in tasks: return jsonify({"error": "not found"}), 404
    d = request.get_json(silent=True) or {}
    for k in ["enabled", "mode", "daily_target", "stay_seconds", "subpage_enabled", "subpage_max", "subpage_mode", "subpage_stay_seconds", "subpage_filter", "direct_ratio", "sources", "url"]:
        if k in d:
            try: tasks[tid][k] = int(d[k]) if k in ["daily_target", "stay_seconds", "subpage_max", "subpage_stay_seconds"] else (float(d[k]) if k == "direct_ratio" else d[k])
            except Exception: pass
    save_data(); return jsonify(tasks[tid])

@app.delete("/api/tasks/<tid>")
def del_task(tid): tasks.pop(tid, None); save_data(); return jsonify({"ok": True})

@app.post("/api/visit_once")
def visit_once():
    d = request.get_json(silent=True) or {}; return jsonify(do_fetch(d.get("url", ""), d.get("proxy") or None))

@app.get("/api/stats")
def stats():
    out = []
    for t in tasks.values():
        out.append({**t, "success_rate": f"{t['ok']/t['tests']*100:.1f}%" if t["tests"] else "-",
                    "avg_time": round(t["total_time"]/t["tests"], 2) if t["tests"] else None,
                    "consumed_minutes": t["done"] * t["stay_seconds"]})
    return jsonify({"running": state["running"], "proxies_ok": sum(1 for p in proxies if p["ok"]),
                    "proxy_total": len(proxies), "tasks": out, "logs": logs[-100:]})

@app.get("/api/export")
def export_data(): return jsonify({"tasks": tasks, "proxies": proxies, "settings": settings})

@app.post("/api/import")
def import_data():
    d = request.get_json(silent=True) or {}
    if "tasks" in d: tasks.clear(); tasks.update(d["tasks"])
    if "proxies" in d: proxies.clear(); proxies.extend(d["proxies"])
    if "settings" in d: settings.update(d["settings"])
    save_data(); return jsonify({"ok": True})

@app.get("/")
def panel(): return render_template_string(PANEL)

PANEL = r'''<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>IP精灵面板</title>
<style>body{font-family:system-ui;margin:0;background:#f6f3ec;color:#222}header{background:#7a1f1f;color:#fff;padding:16px 20px}main{max-width:1100px;margin:20px auto;padding:0 16px}.card{background:#fff;border-radius:12px;padding:16px;margin-bottom:16px;box-shadow:0 2px 10px #0001}input,select,textarea{width:100%;padding:8px;margin:5px 0;box-sizing:border-box}button{padding:9px 14px;margin:4px 4px 4px 0;border:0;border-radius:8px;background:#7a1f1f;color:#fff;cursor:pointer}button.gray{background:#666}pre{white-space:pre-wrap;background:#111;color:#9f9}.grid{display:grid;grid-template-columns:repeat(8,1fr);gap:4px}</style></head>
<body><header><h1>IP精灵 · 带面板版</h1><p>代理池 + API + 流量曲线 + 子页访问</p></header><main>
<div class="card"><h2>运行状态</h2><div id="status">加载中…</div><button onclick="setRun(true)">开始运行</button><button class="gray" onclick="setRun(false)">停止</button></div>
<div class="card"><h2>添加任务</h2><form id="taskForm"><label>我的网址</label><input name="url" required placeholder="https://example.com">
<div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px"><div><label>每日目标</label><input name="daily_target" type="number" value="100"></div><div><label>停留秒数</label><input name="stay_seconds" type="number" value="10"></div><div><label>模式</label><select name="mode"><option>流量模式</option><option>积分模式</option></select></div></div>
<label>来源网址，每行：比例,网址，例如 30,https://example.com/search?q=test</label><textarea name="sources" rows="3"></textarea>
<label>直接访问比例 %</label><input name="direct_ratio" type="number" value="20" min="0" max="100">
<label><input type="checkbox" name="subpage_enabled" style="width:auto"> 启用子页访问</label>
<div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px"><div><label>子页最多</label><input name="subpage_max" type="number" value="2"></div><div><label>子页模式</label><select name="subpage_mode"><option value="random_same">随机同站子页</option><option value="random_all">随机全部链接</option><option value="refresh">重复刷新</option></select></div><div><label>子页过滤词</label><input name="subpage_filter" placeholder="可选"></div></div>
<button type="submit">添加任务</button></form></div>
<div class="card"><h2>任务列表</h2><div id="tasks">加载中…</div></div>
<div class="card"><h2>代理池</h2><form id="proxyForm"><label>代理，每行一个，如 http://user:pass@1.2.3.4:8080</label><textarea name="proxies" rows="4" required></textarea><button>批量添加</button></form>
<button class="gray" onclick="testProxies()">全部测活</button><div id="proxies">加载中…</div></div>
<div class="card"><h2>流量曲线（24 小时放量概率 0-100）</h2><div id="curve" class="grid"></div><button onclick="saveCurve()">保存曲线</button></div>
<div class="card"><h2>系统设置</h2><form id="settingsForm"><label>每轮间隔（秒）</label><input name="interval_seconds" type="number" value="30"><label>定时关机（HH:MM，留空不关）</label><input name="shutdown_at" placeholder="03:00"><label><input type="checkbox" name="auto_start" style="width:auto"> 开机自动运行</label><button>保存设置</button></form><button class="gray" onclick="exportData()">导出全部设置</button></div>
<div class="card"><h2>日志</h2><pre id="logs">加载中…</pre></div></main><script>
async function api(p,o={}){const r=await fetch(p,Object.assign({headers:{'Content-Type':'application/json'}},o));return r.json()}
async function setRun(v){await api('/api/'+(v?'start':'stop'),{method:'POST'});loadAll()}
async function loadStats(){const s=await api('/api/stats');document.getElementById('status').innerText=`运行中：${s.running}｜代理可用：${s.proxies_ok}/${s.proxy_total}｜任务数：${s.tasks.length}`;document.getElementById('logs').innerText=s.logs.join('\n');document.getElementById('tasks').innerHTML=s.tasks.map(t=>`<div style="border-bottom:1px solid #eee;padding:8px"><b>${t.url}</b> ${t.enabled?'启用':'停用'}｜${t.mode}｜今日 ${t.done}/${t.daily_target}｜成功率 ${t.success_rate}｜平均 ${t.avg_time}s｜PV ${t.pv}｜积分 ${t.points}<br><button onclick="toggleTask('${t.id}',${!t.enabled})">${t.enabled?'停用':'启用'}</button><button onclick="delTask('${t.id}')">删除</button></div>`).join('')||'暂无任务';}
async function toggleTask(id,en){await api('/api/tasks/'+id,{method:'PATCH',body:JSON.stringify({enabled:en})});loadAll()}
async function delTask(id){await api('/api/tasks/'+id,{method:'DELETE'});loadAll()}
async function loadProxies(){const p=await api('/api/proxies');document.getElementById('proxies').innerHTML=p.map((x,i)=>`<div>${i}. ${x.proxy} — ${x.ok===null?'未测':x.ok?'可用':'失效'}（用 ${x.uses||0} 次）<button onclick="delProxy(${i})">删除</button></div>`).join('')||'暂无代理';}
async function delProxy(i){await api('/api/proxies/'+i,{method:'DELETE'});loadProxies()}
async function testProxies(){await api('/api/proxies/test',{method:'POST'});loadAll()}
document.getElementById('taskForm').addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);const sources=f.get('sources').split('\n').filter(Boolean).map(s=>{const i=s.indexOf(',');return i>0?{url:s.slice(i+1).trim(),ratio:Number(s.slice(0,i))||1}:null}).filter(Boolean);await api('/api/tasks',{method:'POST',body:JSON.stringify({url:f.get('url'),daily_target:f.get('daily_target'),stay_seconds:f.get('stay_seconds'),mode:f.get('mode'),direct_ratio:Number(f.get('direct_ratio'))/100,sources,subpage_enabled:f.get('subpage_enabled')==='on',subpage_max:f.get('subpage_max'),subpage_mode:f.get('subpage_mode'),subpage_filter:f.get('subpage_filter')})});e.target.reset();loadAll();});
document.getElementById('proxyForm').addEventListener('submit',async e=>{e.preventDefault();await api('/api/proxies',{method:'POST',body:JSON.stringify({text:new FormData(e.target).get('proxies')})});e.target.reset();loadAll();});
async function loadSettings(){const s=await api('/api/settings');const f=document.getElementById('settingsForm');f.interval_seconds.value=s.interval_seconds||30;f.shutdown_at.value=s.shutdown_at||'';f.auto_start.checked=!!s.auto_start;const c=document.getElementById('curve');c.innerHTML='';for(let h=0;h<24;h++){const d=document.createElement('div');d.innerHTML=`<label>${h}时</label><input type="number" min="0" max="100" value="${s.curve[h]??100}" data-hour="${h}">`;c.appendChild(d);}window._settings=s;}
async function saveCurve(){const curve=[...document.querySelectorAll('#curve input')].map(i=>Number(i.value)||0);await api('/api/settings',{method:'POST',body:JSON.stringify({curve})});alert('曲线已保存')}
document.getElementById('settingsForm').addEventListener('submit',async e=>{e.preventDefault();const f=new FormData(e.target);await api('/api/settings',{method:'POST',body:JSON.stringify({interval_seconds:f.get('interval_seconds'),shutdown_at:f.get('shutdown_at'),auto_start:f.get('auto_start')==='on'})});alert('已保存')});
async function exportData(){const d=await api('/api/export');const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(d,null,2)],{type:'application/json'}));a.download='ip-jingling-export.json';a.click()}
async function loadAll(){loadStats();loadProxies();loadSettings()}loadAll();setInterval(loadStats,5000);
</script></body></html>'''

if __name__ == "__main__":
    load_data()
    if settings.get("auto_start"): state["running"] = True
    threading.Thread(target=scheduler, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
