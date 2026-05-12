"""
跨市场形态匹配服务（实验性）— port 5003

启动：python cross_market/app.py
独立运行，不依赖 launcher.py，不影响稳定版（5000/5001/5002）
"""
import os
import sys
import json
import threading
import webbrowser

_CROSS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR  = os.path.dirname(_CROSS_DIR)
sys.path.insert(0, _ROOT_DIR)

from flask import Flask, request, jsonify, send_from_directory
from cross_market.engine_cross import run_cross_market_match, _A_NAMES, _US_NAMES
from cross_market.report_gen import generate_cross_report

app = Flask(__name__)

_REPORT_DIR = os.path.join(_CROSS_DIR, "报告")

# ── 搜索候选缓存 ──────────────────────────────────────────────────────────────
_search_cache = {"data": None}
_cache_lock   = threading.Lock()

def _build_search_index():
    """合并 A股 + 美股两个 Names JSON，构建搜索候选列表。"""
    stocks = []
    for names_path, mkt in [(_A_NAMES, "A"), (_US_NAMES, "US")]:
        if os.path.exists(names_path):
            with open(names_path, encoding="utf-8") as f:
                nm = json.load(f)
            for code, name in nm.items():
                stocks.append({"code": code, "name": name, "market": mkt})
    return stocks

def _get_search_index():
    with _cache_lock:
        if _search_cache["data"] is None:
            _search_cache["data"] = _build_search_index()
        return _search_cache["data"]


# ── 前端 HTML（内联）────────────────────────────────────────────────────────
_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>跨市场形态匹配（实验）</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{background:#0a0a0a;color:#e2e8f0;font-family:'Segoe UI','Microsoft YaHei',sans-serif;min-height:100vh}
.exp-banner{background:#1a1200;border-bottom:1px solid #d97706;padding:8px 24px;font-size:12px;color:#fbbf24}
.exp-banner strong{color:#f59e0b}
.header{padding:20px 24px;border-bottom:1px solid #222}
.header h1{font-size:20px;font-weight:700;color:#3b82f6}
.header p{font-size:13px;color:#64748b;margin-top:4px}
.container{max-width:700px;margin:32px auto;padding:0 24px}
.card{background:#111;border:1px solid #222;border-radius:10px;padding:24px;margin-bottom:20px}
.card h2{font-size:15px;font-weight:600;color:#94a3b8;margin-bottom:16px;letter-spacing:0.5px}
label{display:block;font-size:13px;color:#94a3b8;margin-bottom:6px}
.search-wrap{position:relative}
input[type=text]{width:100%;padding:10px 14px;background:#1a1a1a;border:1px solid #333;border-radius:6px;color:#e2e8f0;font-size:14px;outline:none}
input[type=text]:focus{border-color:#3b82f6}
.dropdown{position:absolute;top:100%;left:0;right:0;background:#1a1a1a;border:1px solid #333;border-radius:0 0 6px 6px;max-height:220px;overflow-y:auto;z-index:100;display:none}
.dd-item{padding:8px 14px;cursor:pointer;font-size:13px;display:flex;justify-content:space-between;align-items:center}
.dd-item:hover{background:#252525}
.dd-code{color:#e2e8f0;font-weight:600}
.dd-name{color:#94a3b8;font-size:12px;margin-left:8px}
.dd-mkt-a{color:#f87171;font-size:10px;padding:1px 4px;border:1px solid #f87171;border-radius:3px;margin-left:6px}
.dd-mkt-us{color:#60a5fa;font-size:10px;padding:1px 4px;border:1px solid #60a5fa;border-radius:3px;margin-left:6px}
.row{display:flex;gap:16px;margin-bottom:16px}
.row > div{flex:1}
.slider-row{display:flex;align-items:center;gap:10px}
input[type=range]{flex:1;accent-color:#3b82f6}
.val{font-size:13px;color:#60a5fa;min-width:24px;text-align:center}
.btn-run{width:100%;padding:12px;background:#1d4ed8;border:none;border-radius:8px;color:#fff;font-size:15px;font-weight:600;cursor:pointer;transition:background 0.2s}
.btn-run:hover:not(:disabled){background:#2563eb}
.btn-run:disabled{background:#1e3a8a;color:#64748b;cursor:not-allowed}
.status{text-align:center;font-size:13px;color:#64748b;padding:8px 0}
.status.running{color:#60a5fa}
.status.error{color:#f87171}
.status.ok{color:#4ade80}
.reports-list{list-style:none}
.reports-list li{padding:6px 0;border-bottom:1px solid #1a1a1a}
.reports-list a{color:#60a5fa;text-decoration:none;font-size:13px}
.reports-list a:hover{color:#93c5fd}
</style>
</head>
<body>

<div class="exp-banner">
  <strong>⚠ 实验性功能</strong> &nbsp;·&nbsp;
  跨市场形态匹配 &nbsp;·&nbsp; 不含成交量 &nbsp;·&nbsp; 结果仅供研究参考
</div>

<div class="header">
  <h1>跨市场形态匹配（实验）</h1>
  <p>A股（~1100只）+ 美股（~860只）合并池 &nbsp;|&nbsp; Port 5003 &nbsp;|&nbsp; 与稳定版独立运行</p>
</div>

<div class="container">
  <div class="card">
    <h2>目标股票</h2>
    <label>搜索代码或名称</label>
    <div class="search-wrap">
      <input type="text" id="search" placeholder="输入代码 / 名称（如 000001 / AAPL）" autocomplete="off">
      <div class="dropdown" id="dropdown"></div>
    </div>
    <div id="selected" style="margin-top:10px;font-size:13px;color:#64748b;">未选择</div>
  </div>

  <div class="card">
    <h2>形态参数</h2>
    <div class="row">
      <div>
        <label>最短形态长度：<span id="vmin" class="val">9</span> 根K线</label>
        <div class="slider-row">
          <input type="range" id="smin" min="2" max="60" value="9">
        </div>
      </div>
      <div>
        <label>最长形态长度：<span id="vmax" class="val">12</span> 根K线</label>
        <div class="slider-row">
          <input type="range" id="smax" min="2" max="60" value="12">
        </div>
      </div>
    </div>
  </div>

  <div class="card">
    <button class="btn-run" id="btn" onclick="runMatch()" disabled>选择目标股票后运行</button>
    <div class="status" id="status">就绪</div>
  </div>

  <div class="card" id="reports-card" style="display:none">
    <h2>已生成报告</h2>
    <ul class="reports-list" id="reports-list"></ul>
  </div>
</div>

<script>
let selectedCode = null, selectedMarket = null;

const searchEl = document.getElementById('search');
const ddEl     = document.getElementById('dropdown');
let ddTimer    = null;

searchEl.addEventListener('input', () => {
  clearTimeout(ddTimer);
  const q = searchEl.value.trim();
  if (q.length < 1) { ddEl.style.display='none'; return; }
  ddTimer = setTimeout(() => doSearch(q), 200);
});

searchEl.addEventListener('blur', () => setTimeout(() => ddEl.style.display='none', 200));

function doSearch(q) {
  fetch('/api/search?q=' + encodeURIComponent(q))
    .then(r => r.json())
    .then(data => {
      ddEl.innerHTML = '';
      if (!data.length) { ddEl.style.display='none'; return; }
      data.slice(0, 30).forEach(s => {
        const d = document.createElement('div');
        d.className = 'dd-item';
        const mktSpan = s.market === 'A'
          ? `<span class="dd-mkt-a">A股</span>`
          : `<span class="dd-mkt-us">美股</span>`;
        d.innerHTML = `<span><span class="dd-code">${s.code}</span><span class="dd-name">${s.name||''}</span></span>${mktSpan}`;
        d.addEventListener('click', () => selectStock(s));
        ddEl.appendChild(d);
      });
      ddEl.style.display = 'block';
    });
}

function selectStock(s) {
  selectedCode   = s.code;
  selectedMarket = s.market;
  searchEl.value = s.code + (s.name ? ' ' + s.name : '');
  ddEl.style.display = 'none';
  const mkt = s.market === 'A' ? '[A股]' : '[美股]';
  document.getElementById('selected').textContent = `已选：${mkt} ${s.code}  ${s.name||''}`;
  document.getElementById('selected').style.color = s.market === 'A' ? '#f87171' : '#60a5fa';
  document.getElementById('btn').disabled = false;
  document.getElementById('btn').textContent = '运行跨市场匹配';
}

// 滑块联动
const smin = document.getElementById('smin');
const smax = document.getElementById('smax');
smin.addEventListener('input', () => {
  document.getElementById('vmin').textContent = smin.value;
  if (+smin.value > +smax.value) { smax.value = smin.value; document.getElementById('vmax').textContent = smin.value; }
});
smax.addEventListener('input', () => {
  document.getElementById('vmax').textContent = smax.value;
  if (+smax.value < +smin.value) { smin.value = smax.value; document.getElementById('vmin').textContent = smax.value; }
});

function setStatus(msg, cls) {
  const el = document.getElementById('status');
  el.textContent = msg;
  el.className = 'status ' + (cls||'');
}

function runMatch() {
  if (!selectedCode) return;
  const btn = document.getElementById('btn');
  btn.disabled = true;
  setStatus('匹配中，请稍候…（A股 + 美股合并池，数秒内完成）', 'running');
  fetch('/api/run', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      code: selectedCode,
      market: selectedMarket,
      length_min: +document.getElementById('smin').value,
      length_max: +document.getElementById('smax').value,
    })
  })
  .then(r => r.json())
  .then(d => {
    btn.disabled = false;
    if (d.error) { setStatus('错误：' + d.error, 'error'); return; }
    setStatus(`完成，找到 ${d.n_matches} 个匹配，报告已生成`, 'ok');
    if (d.report_url) window.open(d.report_url, '_blank');
    loadReports();
  })
  .catch(e => { btn.disabled = false; setStatus('请求失败：' + e, 'error'); });
}

function loadReports() {
  fetch('/api/reports').then(r => r.json()).then(files => {
    if (!files.length) return;
    const ul = document.getElementById('reports-list');
    ul.innerHTML = '';
    files.forEach(f => {
      const li = document.createElement('li');
      li.innerHTML = `<a href="/report/${encodeURIComponent(f)}" target="_blank">${f}</a>`;
      ul.appendChild(li);
    });
    document.getElementById('reports-card').style.display = 'block';
  });
}

loadReports();
</script>
</body>
</html>"""


# ── 路由 ─────────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return _HTML


@app.route("/api/search")
def api_search():
    q = request.args.get("q", "").strip().lower()
    all_stocks = _get_search_index()
    if not q:
        return jsonify([])
    results = [s for s in all_stocks
               if q in s["code"].lower() or q in (s["name"] or "").lower()]
    return jsonify(results[:50])


@app.route("/api/run", methods=["POST"])
def api_run():
    body       = request.get_json(force=True)
    code       = body.get("code", "").strip()
    market     = body.get("market", "A").upper()
    length_min = int(body.get("length_min", 9))
    length_max = int(body.get("length_max", 12))

    if not code:
        return jsonify({"error": "code 不能为空"}), 400

    try:
        matches, target_info = run_cross_market_match(
            code, market, length_min, length_max
        )
        report_path = generate_cross_report(matches, target_info, _REPORT_DIR)
        fname = os.path.basename(report_path)
        return jsonify({
            "n_matches":  len(matches),
            "report_url": f"/report/{fname}",
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/reports")
def api_reports():
    if not os.path.isdir(_REPORT_DIR):
        return jsonify([])
    files = sorted(
        [f for f in os.listdir(_REPORT_DIR) if f.endswith(".html")],
        reverse=True
    )
    return jsonify(files)


@app.route("/report/<path:filename>")
def serve_report(filename):
    return send_from_directory(_REPORT_DIR, filename)


if __name__ == "__main__":
    os.makedirs(_REPORT_DIR, exist_ok=True)
    print("[跨市场实验版] 启动于 http://127.0.0.1:5003")
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:5003")).start()
    app.run(host="127.0.0.1", port=5003, debug=True, threaded=True)
