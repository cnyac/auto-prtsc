"""
跨市场匹配报告生成器（实验性）
在稳定版报告模板基础上增加：
  - 顶部实验性警示横幅
  - 每个匹配结果的市场标签 [A股] / [美股]
  - 自匹配结果的"目标股票"标注
"""
import os
import json
import datetime
import numpy as np

_REPORT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "报告")


class _NpEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, np.integer): return int(obj)
        if isinstance(obj, np.floating): return float(obj)
        if isinstance(obj, np.ndarray): return obj.tolist()
        return super().default(obj)


def generate_cross_report(matches, target_info, output_dir=None):
    """
    生成跨市场匹配 HTML 报告。

    matches:     来自 engine_cross.run_cross_market_match 的列表，每项含 market 字段
    target_info: 目标形态信息 dict，含 market 字段
    output_dir:  报告输出目录，默认 cross_market/报告/
    """
    if output_dir is None:
        output_dir = _REPORT_DIR
    os.makedirs(output_dir, exist_ok=True)

    target_code = target_info["code"]
    target_name = target_info.get("name", "")
    target_mkt  = target_info.get("market", "")
    mkt_label   = "[A股]" if target_mkt == "A" else "[美股]"

    today_str = datetime.date.today().strftime("%Y%m%d")
    fname     = f"{today_str}_{target_mkt}_{target_code}_{target_name}_跨市场.html"
    fpath     = os.path.join(output_dir, fname)

    data_json = json.dumps(
        {"target": target_info, "matches": matches},
        ensure_ascii=False, cls=_NpEncoder
    )

    n_matches = len(matches)
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>跨市场形态匹配 - {target_mkt} {target_code} {target_name}</title>
<script src="https://cdn.jsdelivr.net/npm/echarts@5.4.3/dist/echarts.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/jszip@3.10.1/dist/jszip.min.js"></script>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{background:#000;color:#e2e8f0;font-family:'Segoe UI','Microsoft YaHei',sans-serif}}
::-webkit-scrollbar{{width:8px;height:8px}}
::-webkit-scrollbar-track{{background:#111}}
::-webkit-scrollbar-thumb{{background:#333;border-radius:4px}}
.exp-banner{{background:#1a1200;border-bottom:1px solid #d97706;padding:6px 28px;font-size:12px;color:#fbbf24;display:flex;gap:16px;align-items:center}}
.exp-banner strong{{color:#f59e0b}}
.header{{display:flex;justify-content:space-between;align-items:center;padding:16px 28px;background:#111;border-bottom:2px solid #3b82f6}}
.header h1{{font-size:22px;font-weight:700;color:#3b82f6}}
.header .meta{{font-size:13px;color:#94a3b8}}
.header .actions{{display:flex;gap:10px}}
.btn{{display:flex;align-items:center;gap:6px;padding:8px 16px;background:#1a1a1a;border:1px solid #333;border-radius:6px;color:#cbd5e1;font-size:13px;cursor:pointer;transition:all 0.2s}}
.btn:hover{{border-color:#3b82f6;color:#fff}}
.btn-yellow:hover{{border-color:#eab308;color:#eab308}}
.section-title{{font-size:16px;font-weight:700;color:#fff;margin-bottom:12px;display:flex;align-items:center;gap:10px}}
.section-title .bar{{width:4px;height:20px;border-radius:2px}}
.main-container{{display:flex;gap:16px;padding:20px 28px;height:calc(100vh - 290px);min-height:600px}}
.target-panel{{flex:0 0 33.33%;display:flex;flex-direction:column}}
.match-panel{{flex:0 0 66.67%;display:flex;flex-direction:column}}
.chart-wrapper{{flex:1;min-height:0}}
.card{{background:#111;border:1px solid #333;border-radius:10px;padding:12px;display:flex;flex-direction:column;height:100%}}
.card-header{{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px;padding:0 4px}}
.card-code{{font-size:16px;font-weight:600;color:#fff}}
.card-meta{{font-size:13px;color:#94a3b8;margin-top:2px}}
.card-score{{font-size:20px;font-weight:700;color:#00ffcc;font-family:'Times New Roman',serif}}
.chart-container{{width:100%;height:100%}}
.mkt-a{{color:#f87171;font-size:11px;font-weight:700;padding:1px 5px;border:1px solid #f87171;border-radius:3px;margin-right:4px}}
.mkt-us{{color:#60a5fa;font-size:11px;font-weight:700;padding:1px 5px;border:1px solid #60a5fa;border-radius:3px;margin-right:4px}}
.self-badge{{color:#f59e0b;font-size:11px;font-weight:700;padding:1px 5px;border:1px solid #f59e0b;border-radius:3px;margin-right:4px}}
.tags-container{{padding:16px 28px;background:#0a0a0a;border-top:1px solid #333;max-height:200px;overflow-y:auto}}
.tags-title{{font-size:14px;color:#94a3b8;margin-bottom:12px;font-weight:600}}
.tags-grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:8px}}
.match-tag{{background:#111;border:1px solid #333;border-radius:6px;padding:8px 12px;cursor:pointer;transition:all 0.2s;display:flex;justify-content:space-between;align-items:center}}
.match-tag:hover{{border-color:#3b82f6;background:#1a1a1a}}
.match-tag.active{{border-color:#22c55e;background:#1a2e1a}}
.match-tag-info{{flex:1}}
.match-tag-code{{font-size:13px;font-weight:600;color:#fff;margin-bottom:2px}}
.match-tag-meta{{font-size:11px;color:#94a3b8}}
.match-tag-score{{font-size:16px;font-weight:700;color:#00ffcc;font-family:'Times New Roman',serif;margin-left:8px}}
.empty{{text-align:center;padding:80px 20px;color:#475569;border:2px dashed #222;border-radius:12px;margin:20px 28px}}
</style>
</head>
<body>

<div class="exp-banner">
  <strong>⚠ 实验性功能</strong>
  跨市场形态匹配 · 不含成交量 · 市场微观结构差异未消除 · 结果仅供参考，请勿用于投资决策
</div>

<div class="header">
  <div>
    <h1>跨市场形态匹配（实验）</h1>
    <div class="meta">Target: {mkt_label} {target_code} {target_name} | Generated: {datetime.date.today()} | 匹配池: A股 + 美股</div>
  </div>
  <div class="actions">
    <button class="btn btn-yellow" onclick="saveAsSelfContainedHtml()">💾 存档网页</button>
  </div>
</div>

<div class="main-container">
  <div class="target-panel">
    <div class="section-title">
      <span class="bar" style="background:#3b82f6;"></span>
      目标形态
    </div>
    <div class="card" style="border-color:#3b82f6;">
      <div class="card-header">
        <div>
          <div class="card-code">
            <span class="{'mkt-a' if target_mkt == 'A' else 'mkt-us'}">{mkt_label}</span>{target_code} {target_name}
          </div>
          <div class="card-meta">Period: {target_info.get('date_range','')}</div>
        </div>
        <div class="card-score">100.00%</div>
      </div>
      <div class="chart-wrapper"><div class="chart-container" id="chart-target"></div></div>
    </div>
  </div>

  <div class="match-panel">
    <div class="section-title">
      <span class="bar" style="background:#22c55e;"></span>
      匹配结果 <span id="cur-ind" style="color:#94a3b8;font-size:13px;margin-left:8px;">(1/{n_matches})</span>
    </div>
    <div class="card" id="cur-card">
      <div class="card-header" id="cur-header"></div>
      <div class="chart-wrapper"><div class="chart-container" id="chart-cur"></div></div>
    </div>
  </div>
</div>

<div class="tags-container">
  <div class="tags-title">匹配结果列表（点击切换）</div>
  <div class="tags-grid" id="tags-grid"></div>
</div>

<div id="empty-state" class="empty" style="display:none;">
  <p style="font-size:18px;">暂无匹配结果</p>
  <p style="font-size:13px;margin-top:6px;">尝试调整形态长度或降低相似度阈值</p>
</div>

<script>
const DATA = {data_json};
const charts = {{}};

function mkBadge(mkt) {{
  return mkt === 'A'
    ? '<span class="mkt-a">[A股]</span>'
    : '<span class="mkt-us">[美股]</span>';
}}

function buildOption(pts, hlStart, hlEnd, title, startDate, zoomStart) {{
  if (zoomStart === undefined) zoomStart = 0;
  const dates = pts.map(d => d.date);
  const kData = pts.map(d => [d.open, d.close, d.low, d.high]);
  const nonZeroVol = pts.filter(d => (d.volume||0) > 0).length;
  const useAmt = nonZeroVol < pts.length * 0.1;
  const rawVol = pts.map(d => useAmt ? (d.amount||0) : (d.volume||0));
  const sorted = rawVol.filter(v => v>0).sort((a,b) => a-b);
  const cap = sorted.length ? sorted[Math.floor(sorted.length/2)] * 50 : Infinity;
  const volData = pts.map((d,i) => ({{
    value: Math.min(rawVol[i], cap),
    itemStyle: {{ color: d.open > d.close ? '#54FCFC' : '#FF3232' }}
  }}));
  const maKeys = ['ma5','ma10','ma20','ma30','ma60'];
  const maColors = ['#FFFFFF','#D4D40B','#FF80FF','#00E600','#54FCFC'];
  const markArea = hlStart && hlEnd ? [[
    {{xAxis: hlStart, itemStyle: {{color: 'rgba(250,204,21,0.12)'}}}},
    {{xAxis: hlEnd}}
  ]] : [];
  const ax = {{type:'category',data:dates,scale:true,boundaryGap:true,axisLine:{{lineStyle:{{color:'#333'}}}}}};
  return {{
    backgroundColor:'#080808', animation:false,
    axisPointer:{{link:{{xAxisIndex:'all'}},label:{{backgroundColor:'#777'}}}},
    grid:[{{left:'10%',right:'8%',top:'18%',height:'55%'}},{{left:'10%',right:'8%',top:'74%',height:'14%'}}],
    title:{{show:true,text:title,subtext:startDate?`Start: ${{startDate}}`:'',left:'center',top:4,
      textStyle:{{color:'#e2e8f0',fontSize:13,fontWeight:'bold'}},subtextStyle:{{color:'#94a3b8',fontSize:11}}}},
    tooltip:{{trigger:'axis',axisPointer:{{type:'cross'}},backgroundColor:'rgba(20,20,20,0.85)',borderColor:'#333',
      textStyle:{{color:'#eee',fontSize:11}},
      position:function(pos,p,dom,rect,size){{
        return {{top:35,right:pos[0]<size.viewSize[0]/2?10:undefined,left:pos[0]>=size.viewSize[0]/2?10:undefined}};
      }},
      formatter:function(params){{
        const k=params.find(p=>p.seriesName==='K线'); if(!k) return '';
        const [,o,c,l,h]=k.data; const clr=c>o?'#FF3232':'#54FCFC';
        return `<div style="font-weight:700;color:#aaa;font-size:11px">${{k.name}}</div>`+
          `<div style="font-size:11px;margin:4px 0">O:<span style="color:${{clr}}">${{o.toFixed(2)}}</span> C:<span style="color:${{clr}}">${{c.toFixed(2)}}</span><br>`+
          `L:<span style="color:#ddd">${{l.toFixed(2)}}</span> H:<span style="color:#ddd">${{h.toFixed(2)}}</span></div>`;
      }}
    }},
    xAxis:[{{...ax,gridIndex:0,axisLabel:{{show:false}}}},{{...ax,gridIndex:1,axisLine:{{show:false}},axisTick:{{show:false}},axisLabel:{{show:false}}}}],
    yAxis:[
      {{scale:true,gridIndex:0,splitLine:{{lineStyle:{{color:'#333',type:'dashed',opacity:0.5}}}},axisLabel:{{color:'#FF3232',fontSize:10}}}},
      {{scale:true,gridIndex:1,splitNumber:2,axisLabel:{{show:true,color:'#888',fontSize:9}},splitLine:{{show:false}}}}
    ],
    series:[
      {{name:'K线',type:'candlestick',xAxisIndex:0,yAxisIndex:0,data:kData,
        itemStyle:{{color:'#000000',color0:'#54FCFC',borderColor:'#FF3232',borderColor0:'#54FCFC'}}}},
      ...maKeys.map((k,i) => ({{
        name:`MA${{[5,10,20,30,60][i]}}`,type:'line',xAxisIndex:0,yAxisIndex:0,
        data:pts.map(d=>d[k]),smooth:true,showSymbol:false,
        lineStyle:{{width:1,color:maColors[i],opacity:0.8}}
      }})),
      {{name:'成交量',type:'bar',xAxisIndex:1,yAxisIndex:1,data:volData,
        itemStyle:{{color:function(p){{return p.data.itemStyle.color;}}}}}},
      {{name:'HL',type:'line',xAxisIndex:0,yAxisIndex:0,data:pts.map(()=>0),showSymbol:false,
        lineStyle:{{opacity:0}},markArea:{{silent:true,data:markArea}}}}
    ],
    dataZoom:[{{type:'inside',xAxisIndex:[0,1],start:zoomStart,end:100}}]
  }};
}}

function ohlcvArr(ohlcv) {{
  return Object.keys(ohlcv).sort().map(k => ({{
    date:k, open:ohlcv[k].open||0, close:ohlcv[k].close||0,
    high:ohlcv[k].high||0, low:ohlcv[k].low||0,
    volume:ohlcv[k].volume||0, amount:ohlcv[k].amount||0,
    ma5:ohlcv[k].ma5, ma10:ohlcv[k].ma10, ma20:ohlcv[k].ma20,
    ma30:ohlcv[k].ma30, ma60:ohlcv[k].ma60
  }}));
}}

function renderChart(id, pts, hlS, hlE, title, startDate, zoom) {{
  const el = document.getElementById(id);
  if (!el || !pts || !pts.length) return;
  if (charts[id]) {{ charts[id].dispose(); delete charts[id]; }}
  const c = echarts.init(el, null, {{renderer:'canvas'}});
  charts[id] = c;
  c.setOption(buildOption(pts, hlS, hlE, title, startDate, zoom||0), true);
}}

let curIdx = 0;

function switchMatch(idx) {{
  if (idx < 0 || idx >= DATA.matches.length) return;
  curIdx = idx;
  const m = DATA.matches[idx];
  document.querySelectorAll('.match-tag').forEach((t,i) => t.classList.toggle('active', i===idx));
  document.getElementById('cur-ind').textContent = `(${{idx+1}}/${{DATA.matches.length}})`;
  const selfBadge = m.is_self ? '<span class="self-badge">目标股票</span>' : '';
  document.getElementById('cur-header').innerHTML =
    `<div><div class="card-code">${{mkBadge(m.market)}}${{selfBadge}}${{m.code}} ${{m.name||''}}</div>
     <div class="card-meta">Len: ${{m.length}}K | Period: ${{m.date_range}}</div></div>
     <div class="card-score">${{m.similarity.toFixed(2)}}%</div>`;
  const pts = ohlcvArr(m.ohlcv);
  const hlIdx = pts.findIndex(p => p.date === m.highlight_start);
  const zoom = hlIdx > 0 ? Math.max(0, hlIdx-40) / pts.length * 100 : 0;
  renderChart('chart-cur', pts, m.highlight_start, m.highlight_end, m.code, m.start_date, zoom);
}}

function init() {{
  if (DATA.target && DATA.target.ohlcv) {{
    const pts = ohlcvArr(DATA.target.ohlcv);
    const hlIdx = pts.findIndex(p => p.date === DATA.target.highlight_start);
    const zoom = pts.length > 0 ? Math.max(0, hlIdx-60) / pts.length * 100 : 0;
    renderChart('chart-target', pts, DATA.target.highlight_start, DATA.target.highlight_end,
      DATA.target.code + ' ' + (DATA.target.name||''), pts.length>0?pts[0].date:'', zoom);
  }}
  const grid = document.getElementById('tags-grid');
  if (!DATA.matches || !DATA.matches.length) {{
    document.getElementById('empty-state').style.display = 'block';
    document.querySelector('.match-panel').style.display = 'none';
    document.querySelector('.tags-container').style.display = 'none';
    return;
  }}
  DATA.matches.forEach((m, i) => {{
    const t = document.createElement('div');
    t.className = 'match-tag' + (i===0?' active':'');
    t.dataset.index = i;
    const selfBadge = m.is_self ? '<span class="self-badge" style="font-size:10px">目标</span> ' : '';
    t.innerHTML = `
      <div class="match-tag-info">
        <div class="match-tag-code">${{mkBadge(m.market)}}${{selfBadge}}${{m.code}} ${{m.name||''}}</div>
        <div class="match-tag-meta">Len: ${{m.length}}K | ${{m.date_range}}</div>
      </div>
      <div class="match-tag-score">${{m.similarity.toFixed(2)}}%</div>`;
    t.addEventListener('click', () => switchMatch(i));
    grid.appendChild(t);
  }});
  switchMatch(0);
}}

init();

function saveAsSelfContainedHtml() {{
  const blob = new Blob(['<!DOCTYPE html>\\n' + document.documentElement.cloneNode(true).outerHTML], {{type:'text/html'}});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = '跨市场匹配_{target_mkt}_{target_code}_{today_str}.html';
  document.body.appendChild(a); a.click();
  document.body.removeChild(a); URL.revokeObjectURL(a.href);
}}
</script>
</body>
</html>"""

    with open(fpath, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[跨市场] 报告已生成: {fpath}")
    return fpath
