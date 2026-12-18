"""Offline HTML reports and filenames, kept separate from matching calculations."""
import datetime
from html import escape as escape_html
import json
import os

import numpy as np
from config import REPORTS_DIR

class NpEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, (np.integer,)): return int(obj)
        if isinstance(obj, (np.floating,)): return float(obj)
        if isinstance(obj, np.ndarray): return obj.tolist()
        return super().default(obj)

def _mode_badge_html(mode_label):
    if not mode_label:
        return ""
    colors = {
        "纯价格匹配":         ("#475569", "#94a3b8"),
        "成交额加权":          ("#1e3a5f", "#60a5fa"),
        "均线偏离率加权":      ("#3b1f5e", "#c084fc"),
        "成交额 + 均线偏离率加权": ("#14532d", "#4ade80"),
    }
    bg, fg = colors.get(mode_label, ("#333", "#ccc"))
    return f'<span class="mode-badge" style="background:{bg};color:{fg};">{mode_label}</span>'

# 频率 badge 独立于 mode badge：mode badge 的配色是按整串精确查表的，
# 把频率拼进 mode_label 会让所有 badge 掉进灰色兜底。
_FREQ_BADGE_TEXT = {"RAW2D": "原表K线→日K", "D": "日线", "W": "周线", "W2D": "周K→日K", "3D2D": "3日K→日K",
                    "3W2D": "3周K→日K", "M": "月线", "M2D": "月K→日K", "Q2D": "季K→日K",
                    "3M2D": "3月K→日K", "3Q2D": "3季K→日K"}

def _freq_badge_html(frequency):
    text = _FREQ_BADGE_TEXT.get(frequency)
    if not text:
        return ""
    return f'<span class="mode-badge freq-badge">{text}</span>'

# 报告文件名的频率后缀。Sonetto 报告管理器用
# /^(\d{8})_([^_]+)_(.+)\.html$/ 解析文件名，第 3 组 (.+) 贪婪、吃得下下划线，
# 因此追加 "_周线" 不会让管理器认不出报告（只是名称列多一段后缀）。
# 日线刻意不加后缀 —— 保持历史报告的文件名逐字不变。
# 旧 W/M 调用方与新 W2D/M2D 共用后缀，保持旧报告管理器的命名兼容。
# 旧值移除条件：升级前的报告调用方全部迁移；匹配入口仅接受归一后的 *2D。
# 3D2D（3日K→日K）同理只标"3日线"。
_FREQ_FILENAME_SUFFIX = {"RAW2D": "原表", "W": "周线", "W2D": "周线", "3D2D": "3日线", "3W2D": "3周线",
                         "M": "月线", "M2D": "月线", "Q2D": "季线", "3M2D": "3月线", "3Q2D": "3季线"}


def build_report_filename(today_str, target_code, target_name, frequency=None):
    """报告文件名。必须始终匹配 Sonetto 的 /^(\\d{8})_([^_]+)_(.+)\\.html$/ ——
    即第 2 段（代码）不得含下划线，后缀只能加在第 3 段里。"""
    suffix = _FREQ_FILENAME_SUFFIX.get(frequency)
    if suffix:
        return f"{today_str}_{target_code}_{target_name}_{suffix}.html"
    return f"{today_str}_{target_code}_{target_name}.html"


def generate_html_report(matches, target_info, target_code, target_name, output_dir=None, mode_label=None, forecast=None, frequency=None):
    if output_dir is None:
        output_dir = REPORTS_DIR
    os.makedirs(output_dir, exist_ok=True)

    import_note = ""
    info = target_info.get("import_info")
    if info:
        source = info.get("activity_column") or "无"
        state = "参与形状匹配" if info.get("activity_enabled") else "未启用量能加权"
        note = f"原表 {info['rows']} 根K线 · 量能列：{source} · 有效 {info['activity_valid']} / 缺失 {info['activity_missing']} · {state}"
        if info.get("candidate_activity"):
            note += f" · 候选：{info['candidate_activity']}"
        import_note = '\n        <div class="meta">' + escape_html(note) + '</div>'
    today_str = datetime.date.today().strftime("%Y%m%d")
    file_name = build_report_filename(today_str, target_code, target_name, frequency)
    file_path = os.path.join(output_dir, file_name)

    # K 线值只保留 4 位小数（显示用，价格/均线/量都用不到更多位），JSON 用紧凑分隔符：
    # 报告数据体积约 -22%。预测层的 p 值等统计量不在此列，保持原精度。
    def _round_bars(ohlcv):
        return {d: {k: (None if v is None or not np.isfinite(float(v)) else round(float(v), 4)) for k, v in bar.items()}
                for d, bar in ohlcv.items()}
    target_out = dict(target_info, ohlcv=_round_bars(target_info.get('ohlcv', {})))
    matches_out = [dict(m, ohlcv=_round_bars(m.get('ohlcv', {}))) for m in matches]
    report_meta = {
        'target_code': target_code,
        'target_name': target_name,
        'generated_at': datetime.date.today().isoformat(),
        'frequency': frequency or 'D',
        'mode_label': mode_label or '',
    }
    data_json = json.dumps({
        'target': target_out,
        'matches': matches_out,
        'forecast': forecast,
        'meta': report_meta,
        'feedback': None,
    }, ensure_ascii=False, cls=NpEncoder, separators=(',', ':')).replace('</', '<\\/')

    # ECharts 离线内嵌：客户机器若无 CDN 网络访问时仍能渲染 K 线。
    # 找 INSTALL_DIR/static/lib/echarts.min.js（dev=项目根；封装=python-backend/）
    _echarts_js = ""
    try:
        import config as _cfg_for_echarts
        _ec_path = os.path.join(_cfg_for_echarts.WEB_DIR, "static", "lib", "echarts.min.js")
        if os.path.exists(_ec_path):
            with open(_ec_path, "r", encoding="utf-8") as _f:
                _echarts_js = _f.read()
    except Exception:
        pass
    _echarts_script = (
        f"<script>{_echarts_js}</script>"
        if _echarts_js
        else '<script src="https://cdn.jsdelivr.net/npm/echarts@5.4.3/dist/echarts.min.js"></script>'
    )

    # jszip 离线内嵌：客户机器若无 CDN 网络访问时仍能导出 K 线 .zip。
    # 找 INSTALL_DIR/static/lib/jszip.min.js（dev=项目根；封装=python-backend/）
    _jszip_js = ""
    try:
        import config as _cfg_for_jszip
        _jszip_path = os.path.join(_cfg_for_jszip.WEB_DIR, "static", "lib", "jszip.min.js")
        if os.path.exists(_jszip_path):
            with open(_jszip_path, "r", encoding="utf-8") as _f:
                _jszip_js = _f.read()
    except Exception:
        pass
    _jszip_script = (
        f"<script>{_jszip_js}</script>"
        if _jszip_js
        else '<script src="https://cdn.jsdelivr.net/npm/jszip@3.10.1/dist/jszip.min.js" async></script>'
    )

    # ---- 类比预测面板（Phase 1）：纯字符串注入，避免与报告 f-string 的花括号转义冲突。----
    # 涨=红/跌=蓝（docs/运行护栏.md §9 禁纯绿）。forecast 为 None 时脚本自隐藏，产物零变化。
    forecast_css = """
.fc-wrap { margin: 0 28px 24px; background:#0a0a0a; border:1px solid #333; border-radius:10px; padding:16px 18px; }
.fc-head { font-size:15px; font-weight:700; color:#fff; display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.fc-head .fc-bar { width:4px; height:18px; border-radius:2px; background:#eab308; }
.fc-sub { font-size:12px; font-weight:400; color:#94a3b8; margin-left:6px; }
.fc-tabs { display:flex; gap:8px; margin:14px 0; }
.fc-tab { padding:5px 14px; background:#111; border:1px solid #333; border-radius:6px; color:#cbd5e1; font-size:13px; cursor:pointer; }
.fc-tab:hover { border-color:#3b82f6; }
.fc-tab.active { border-color:#eab308; color:#fff; background:#1a1a1a; }
.fc-tiles { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; }
.fc-tile { background:#111; border:1px solid #2a2a2a; border-radius:8px; padding:10px 12px; text-align:center; }
.fc-tv { font-size:20px; font-weight:700; color:#e2e8f0; font-family:'Times New Roman',serif; }
.fc-tl { font-size:11px; color:#94a3b8; margin-top:3px; }
.fc-warn { margin-top:12px; padding:8px 12px; border:1px solid #FF3232; border-radius:6px; color:#FF3232; font-size:12px; }
.fc-sec { font-size:12px; color:#94a3b8; margin:16px 0 8px; font-weight:600; }
.fc-fan { width:100%; height:140px; display:block; background:#080808; border-radius:6px; }
.fc-siglabel { font-size:13px; color:#cbd5e1; margin-bottom:8px; }
.fc-badge { display:inline-block; margin-left:8px; padding:2px 8px; border:1px solid; border-radius:4px; font-size:12px; font-weight:600; }
.fc-badge.fc-ns { color:#94a3b8; border-color:#444; }
.fc-track { position:relative; height:14px; background:#111; border:1px solid #2a2a2a; border-radius:7px; }
.fc-band { position:absolute; top:0; bottom:0; background:rgba(148,163,184,0.30); }
.fc-mk { position:absolute; top:-3px; width:3px; height:20px; border-radius:1px; }
.fc-zero { position:absolute; top:-2px; bottom:-2px; width:1px; background:#666; }
.fc-tk-cap { display:flex; justify-content:space-between; font-size:11px; color:#94a3b8; margin-top:6px; }
.fc-bandline { font-size:13px; color:#e2e8f0; margin-top:10px; font-weight:600; }
.fc-caveat { font-size:11px; color:#64748b; margin-top:4px; line-height:1.5; }
.fc-era { font-size:11px; color:#64748b; margin-top:14px; }
.fc-notes { font-size:11px; color:#64748b; margin-top:6px; line-height:1.6; }
.fc-note { font-size:12px; color:#94a3b8; }
"""

    forecast_block = """
<div class="fc-wrap" id="forecast-container"></div>
<script>
(function(){
  var F = (typeof DATA !== 'undefined') ? DATA.forecast : null;
  var box = document.getElementById('forecast-container');
  if(!F || !box || !F.horizons || !F.horizons.length){ if(box) box.style.display='none'; return; }
  var UP='#FF3232', DOWN='#54FCFC';
  function pct(v){ if(v===null||v===undefined||isNaN(v)) return '—'; return (v>=0?'+':'')+Number(v).toFixed(2)+'%'; }
  function col(v){ return v>=0?UP:DOWN; }

  var tabs = F.horizons.map(function(h,i){
    return '<button class="fc-tab'+(i===0?' active':'')+'" data-h="'+h+'">'+h+(F.unit||'日')+'</button>';
  }).join('');
  box.innerHTML =
    '<div class="fc-head"><span class="fc-bar"></span>前向预测 · 显著性校准'
    + '<span class="fc-sub">基于 '+F.analogCount+' 个类比窗口</span></div>'
    + '<div class="fc-tabs">'+tabs+'</div><div class="fc-body" id="fc-body"></div>';

  function conePoly(lo, hi, n, X, Y, fill){
    if(!(lo.length===n && hi.length===n)) return '';
    var top=[], bot=[];
    for(var i=0;i<n;i++){ if(hi[i]!==null) top.push(X(i)+','+Y(hi[i])); }
    for(var j=n-1;j>=0;j--){ if(lo[j]!==null) bot.push(X(j)+','+Y(lo[j])); }
    if(!(top.length&&bot.length)) return '';
    return '<polygon points="'+top.concat(bot).join(' ')+'" fill="'+fill+'"/>';
  }
  function fan(fwd){
    var mean=fwd.meanPath||[], lo=fwd.q25Path||[], hi=fwd.q75Path||[];
    var blo=fwd.bandLoPath||[], bhi=fwd.bandHiPath||[];
    var n=mean.length; if(!n) return '';
    var all=[].concat(mean,lo,hi,blo,bhi,[0]).filter(function(v){return v!==null && !isNaN(v);});
    var mn=Math.min.apply(null,all), mx=Math.max.apply(null,all); if(mn===mx){mn-=1;mx+=1;}
    var pad=(mx-mn)*0.12; mn-=pad; mx+=pad;
    var W=560,H=140,PADL=6,PADR=6,PADT=10,PADB=10;
    function X(i){ return PADL + (W-PADL-PADR)*(n<=1?0:i/(n-1)); }
    function Y(v){ return PADT + (H-PADT-PADB)*(1-(v-mn)/(mx-mn)); }
    var cone=conePoly(blo, bhi, n, X, Y, 'rgba(148,163,184,0.10)');   // conformal 校准锥（宽、浅）
    var band=conePoly(lo, hi, n, X, Y, 'rgba(148,163,184,0.24)');     // q25-q75（窄、深）
    var pts=[];
    for(var k=0;k<n;k++){ if(mean[k]!==null) pts.push(X(k)+','+Y(mean[k])); }
    var endv = (mean[n-1]===null)?0:mean[n-1];
    var line='<polyline points="'+pts.join(' ')+'" fill="none" stroke="'+col(endv)+'" stroke-width="1.6"/>';
    var zero=(mn<=0&&mx>=0)?'<line x1="'+PADL+'" y1="'+Y(0)+'" x2="'+(W-PADR)+'" y2="'+Y(0)+'" stroke="#333" stroke-dasharray="3,3"/>':'';
    return '<svg class="fc-fan" viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="none">'+zero+cone+band+line+'</svg>';
  }

  function sig(base, medianv){
    if(!base) return '<div class="fc-note">样本不足，未做零模型检验。</div>';
    var lo=base.nullMedian_q05, hi=base.nullMedian_q95, p=base.p_two, strong=p<0.05;
    var mn=Math.min(lo,hi,medianv,0), mx=Math.max(lo,hi,medianv,0); if(mn===mx){mn-=1;mx+=1;}
    var pad=(mx-mn)*0.15; mn-=pad; mx+=pad;
    function X(v){ return (v-mn)/(mx-mn)*100; }
    var zero=(mn<=0&&mx>=0)?'<div class="fc-zero" style="left:'+X(0)+'%"></div>':'';
    var bandel='<div class="fc-band" style="left:'+X(lo)+'%;width:'+(X(hi)-X(lo))+'%"></div>';
    var mk='<div class="fc-mk" style="left:'+X(medianv)+'%;background:'+col(medianv)+'"></div>';
    var badge = strong
      ? '<span class="fc-badge" style="color:'+col(medianv)+';border-color:'+col(medianv)+'">显著 p='+p.toFixed(3)+'</span>'
      : '<span class="fc-badge fc-ns">不显著 p='+p.toFixed(3)+'</span>';
    return '<div class="fc-siglabel">对照全池随机日'+badge+'</div>'
      + '<div class="fc-track">'+zero+bandel+mk+'</div>'
      + '<div class="fc-tk-cap"><span>随机中位区间 ['+pct(lo)+', '+pct(hi)+']</span><span>本形态中位 '+pct(medianv)+'</span></div>';
  }

  function render(h){
    var fwd=F.forward[h], base=F.baseline[h], dv=F.divergence[h], used=(F.usableCount||{})[h];
    var el=document.getElementById('fc-body');
    if(!fwd){ el.innerHTML='<div class="fc-note">该视野无足够前向数据。</div>'; return; }
    var tiles='<div class="fc-tiles">'
      + '<div class="fc-tile"><div class="fc-tv" style="color:'+col(fwd.median)+'">'+pct(fwd.median)+'</div><div class="fc-tl">中位收益</div></div>'
      + '<div class="fc-tile"><div class="fc-tv">'+(fwd.winRate*100).toFixed(0)+'%</div><div class="fc-tl">胜率</div></div>'
      + '<div class="fc-tile"><div class="fc-tv">'+used+'</div><div class="fc-tl">有效样本</div></div>'
      + '<div class="fc-tile"><div class="fc-tv">'+(dv?(dv.agreement*100).toFixed(0)+'%':'—')+'</div><div class="fc-tl">走向一致性</div></div>'
      + '</div>';
    var warn = (dv && dv.weak) ? '<div class="fc-warn">⚠ 类比样本后续走向矛盾，预测力弱，勿据单一路径下注。</div>' : '';
    var era = F.analogEraSpread ? '<div class="fc-era">类比区间来自 '+F.analogEraSpread.earliest+' ~ '+F.analogEraSpread.latest+'</div>' : '';
    var notes = (F.notes&&F.notes.length) ? '<div class="fc-notes">'+F.notes.map(function(x){return '· '+x;}).join('<br>')+'</div>' : '';
    var cov = Math.round((F.coverage||0.8)*100);
    var bandTxt = fwd.band
      ? cov+'% 校准区间（'+h+(F.unit||'日')+'）：<b style="color:'+col(fwd.band.lo)+'">'+pct(fwd.band.lo)+'</b> ~ <b style="color:'+col(fwd.band.hi)+'">'+pct(fwd.band.hi)+'</b>'
      : '样本不足，无校准区间';
    var caveat = '<div class="fc-caveat">※ 区间由历史类比算出，市场风格切换时会失效，仅供参考。</div>';
    el.innerHTML = tiles + warn
      + '<div class="fc-sec">前向路径 · '+cov+'% 校准锥（浅）+ 中间 50%（深）+ 中位线</div>' + fan(fwd)
      + '<div class="fc-bandline">'+bandTxt+'</div>' + caveat
      + '<div class="fc-sec">显著性</div>' + sig(base, fwd.median)
      + era + notes;
  }

  box.querySelectorAll('.fc-tab').forEach(function(b){
    b.addEventListener('click', function(){
      box.querySelectorAll('.fc-tab').forEach(function(x){ x.classList.remove('active'); });
      b.classList.add('active'); render(b.getAttribute('data-h'));
    });
  });
  render(String(F.horizons[0]));
})();
</script>
"""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>形态匹配报告 - {target_code} {target_name}</title>
    {_echarts_script}
    <!-- jszip 用于导出 K 线 .zip（可选功能） -->
    {_jszip_script}
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ background: #000; color: #e2e8f0; font-family: 'Segoe UI','Microsoft YaHei',sans-serif; }}
::-webkit-scrollbar {{ width: 8px; height: 8px; }}
::-webkit-scrollbar-track {{ background: #111; }}
::-webkit-scrollbar-thumb {{ background: #333; border-radius: 4px; }}
.header {{ display: flex; justify-content: space-between; align-items: center; padding: 20px 28px; background: #111; border-bottom: 2px solid #3b82f6; }}
.header h1 {{ font-size: 22px; font-weight: 700; color: #3b82f6; }}
.header .meta {{ font-size: 13px; color: #94a3b8; }}
.mode-badge {{ display: inline-block; margin-top: 6px; padding: 3px 10px; border-radius: 4px; font-size: 12px; font-weight: 600; letter-spacing: 0.5px; }}
.freq-badge {{ background: #1c1917; color: #fafafa; border: 1px solid #44403c; margin-right: 6px; }}
.header .actions {{ display: flex; gap: 10px; }}
.btn {{ display: flex; align-items: center; gap: 6px; padding: 8px 16px; background: #1a1a1a; border: 1px solid #333; border-radius: 6px; color: #cbd5e1; font-size: 13px; cursor: pointer; transition: all 0.2s; }}
.btn:hover {{ border-color: #3b82f6; color: #fff; }}
.btn-green:hover {{ border-color: #22c55e; color: #22c55e; }}
.btn-yellow:hover {{ border-color: #eab308; color: #eab308; }}
.section-title {{ font-size: 16px; font-weight: 700; color: #fff; margin-bottom: 12px; display: flex; align-items: center; gap: 10px; }}
.section-title .bar {{ width: 4px; height: 20px; border-radius: 2px; }}
.main-container {{ display: flex; gap: 16px; padding: 20px 28px; height: calc(100vh - 260px); min-height: 600px; }}
.target-panel {{ flex: 0 0 33.33%; display: flex; flex-direction: column; }}
.match-panel {{ flex: 0 0 66.67%; display: flex; flex-direction: column; }}
.chart-wrapper {{ flex: 1; min-height: 0; }}
.card {{ background: #111; border: 1px solid #333; border-radius: 10px; padding: 12px; transition: border-color 0.3s; display: flex; flex-direction: column; height: 100%; }}
.card:hover {{ border-color: #555; }}
.card-header {{ display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 8px; padding: 0 4px; }}
.card-code {{ font-size: 16px; font-weight: 600; color: #fff; }}
.card-meta {{ font-size: 13px; color: #94a3b8; margin-top: 2px; }}
.card-score {{ font-size: 20px; font-weight: 700; color: #00ffcc; font-family: 'Times New Roman',serif; }}
.chart-container {{ width: 100%; height: 100%; }}
.tags-container {{ padding: 16px 28px; background: #0a0a0a; border-top: 1px solid #333; max-height: 200px; overflow-y: auto; }}
.tags-title {{ font-size: 14px; color: #94a3b8; margin-bottom: 12px; font-weight: 600; }}
.tags-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 8px; }}
.match-tag {{ background: #111; border: 1px solid #333; border-radius: 6px; padding: 8px 12px; cursor: pointer; transition: all 0.2s; display: flex; justify-content: space-between; align-items: center; }}
.match-tag:hover {{ border-color: #3b82f6; background: #1a1a1a; }}
.match-tag.active {{ border-color: #3b82f6; background: #132238; }}
.match-tag.deleted {{ display: none; }}
.match-tag-info {{ flex: 1; min-width: 0; }}
.match-tag-code {{ font-size: 13px; font-weight: 600; color: #fff; margin-bottom: 2px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
.match-tag-meta {{ font-size: 11px; color: #94a3b8; }}
.match-tag-score {{ font-size: 16px; font-weight: 700; color: #54FCFC; font-family: 'Times New Roman',serif; margin: 0 8px; flex-shrink: 0; }}
.btn-blue:hover {{ border-color: #38bdf8; color: #38bdf8; }}
.btn-toggle.active {{ border-color: #f59e0b; color: #fbbf24; background: #261a06; }}
.btn:disabled {{ opacity: 0.35; cursor: not-allowed; }}
.fb-bar {{ display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-bottom: 6px; padding: 0 4px; }}
.fb-pill {{ padding: 2px 9px; border-radius: 12px; font-size: 11px; font-weight: 600; border: 1px solid #333; background: #141414; color: #94a3b8; cursor: pointer; transition: all 0.15s; }}
.fb-pill:hover {{ border-color: #64748b; color: #e2e8f0; }}
.fb-pill.active[data-rating="very_similar"] {{ border-color: #f59e0b; background: rgba(245,158,11,0.18); color: #fbbf24; }}
.fb-pill.active[data-rating="similar"] {{ border-color: #38bdf8; background: rgba(56,189,248,0.16); color: #7dd3fc; }}
.fb-pill.active[data-rating="average"] {{ border-color: #94a3b8; background: rgba(148,163,184,0.18); color: #e2e8f0; }}
.fb-note {{ flex: 1; min-width: 140px; padding: 3px 8px; border-radius: 5px; border: 1px solid #2a2a2a; background: #0a0a0a; color: #e2e8f0; font-size: 11px; outline: none; }}
.fb-note:focus {{ border-color: #3b82f6; }}
.fb-icon-group {{ display: inline-flex; align-items: center; gap: 4px; flex-shrink: 0; }}
.fb-icon-btn {{ width: 24px; height: 24px; border-radius: 4px; border: 1px solid transparent; background: transparent; display: inline-flex; align-items: center; justify-content: center; cursor: pointer; transition: all 0.15s; }}
.fb-icon-btn.collapse-btn {{ color: #38bdf8; }}
.fb-icon-btn.collapse-btn:hover {{ background: rgba(56,189,248,0.15); border-color: rgba(56,189,248,0.4); }}
.fb-icon-btn.delete-btn {{ color: #f87171; }}
.fb-icon-btn.delete-btn:hover {{ background: rgba(248,113,113,0.15); border-color: rgba(248,113,113,0.4); }}
.match-tag .fb-icon-group {{ opacity: 0.25; transition: opacity 0.15s; }}
.match-tag:hover .fb-icon-group, .match-tag.active .fb-icon-group {{ opacity: 1; }}
.rating-chip {{ display: inline-block; padding: 1px 6px; border-radius: 10px; font-size: 10px; font-weight: 600; }}
.rating-chip.very_similar {{ background: rgba(245,158,11,0.2); color: #fbbf24; border: 1px solid rgba(245,158,11,0.45); }}
.rating-chip.similar {{ background: rgba(56,189,248,0.18); color: #7dd3fc; border: 1px solid rgba(56,189,248,0.45); }}
.rating-chip.average {{ background: rgba(148,163,184,0.18); color: #cbd5e1; border: 1px solid rgba(148,163,184,0.4); }}
.empty {{ text-align: center; padding: 80px 20px; color: #475569; border: 2px dashed #222; border-radius: 12px; margin: 20px 28px; }}
@media (max-width: 1024px) {{ .main-container {{ flex-direction: column; height: auto; }} .target-panel, .match-panel {{ flex: 1 1 auto; min-height: 400px; }} }}
@media (max-width: 540px) {{ .header {{ flex-direction: column; gap: 12px; align-items: stretch; }} }}
{forecast_css}
</style>
</head>
<body>

<div class="header">
    <div>
        <h1>形态复盘引擎</h1>
        <div class="meta">Target: {escape_html(target_code)} {escape_html(target_name)} | Generated: {datetime.date.today()}</div>{import_note}
        {_freq_badge_html(frequency)}{_mode_badge_html(mode_label)}
    </div>
    <div class="actions">
        <button class="btn btn-toggle" onclick="toggleHideFuture()" id="hideFutureBtn" title="筛选像不像时遮挡匹配结束后的未来K线，防止事后涨跌干扰">🙈 隐藏后续</button>
        <button class="btn" onclick="undoDelete()" id="undoBtn" disabled title="撤回上一步删除">↩ 撤回</button>
        <button class="btn btn-blue" onclick="exportFeedbackJson()" id="fbExportBtn" title="导出带删留记录、标签、备注与精简K线的纯JSON给ASTRA">📋 导出反馈</button>
        <button class="btn btn-blue" onclick="exportAllImagesAsZip()" id="zipBtn">📷 存图(ZIP)</button>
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
                    <div class="card-code">{target_code} {target_name}</div>
                    <div class="card-meta">Period: {target_info.get('date_range', '')}</div>
                </div>
                <div class="card-score">100.00%</div>
            </div>
            <div class="chart-wrapper">
                <div class="chart-container" id="chart-target"></div>
            </div>
        </div>
    </div>

    <div class="match-panel">
        <div class="section-title">
            <span class="bar" style="background:#38bdf8;"></span>
            匹配结果 <span id="current-match-indicator" style="color:#94a3b8;font-size:13px;margin-left:8px;">(1/{len(matches)})</span>
        </div>
        <div class="card" id="current-match-card">
            <div class="card-header" id="current-match-header">
            </div>
            <div class="fb-bar" id="current-match-fb"></div>
            <div class="chart-wrapper">
                <div class="chart-container" id="chart-current-match"></div>
            </div>
        </div>
    </div>
</div>

<div class="tags-container">
    <div class="tags-title">匹配结果列表</div>
    <div class="tags-grid" id="tags-grid"></div>
</div>

<div id="empty-state" class="empty" style="display:none;">
    <p style="font-size:18px;">暂无匹配结果</p>
    <p style="font-size:13px;margin-top:6px;">尝试调整参数或扩大数据库</p>
</div>

<script>
const DATA = {data_json};
const chartInstances = {{}};

// ---- 构建 K 线图配置 ----
function buildKLineOption(dataPoints, highlightStart, highlightEnd, title, score, startDate, zoomStart) {{
    if (zoomStart === undefined) zoomStart = 0;
    const dates = dataPoints.map(d => d.date);
    const kData = dataPoints.map(d => [d.open, d.close, d.low, d.high]);

    // 检测成交量是否有效：非零天数 < 10% 时切换为成交额（指数数据质量问题）
    const nonZeroVolCount = dataPoints.filter(d => (d.volume || 0) > 0).length;
    const useAmount = nonZeroVolCount < dataPoints.length * 0.1;
    const volumeLabel = useAmount ? '成交额' : '成交量';

    const rawVolValues = dataPoints.map(d => useAmount ? (d.amount || 0) : (d.volume || 0));
    const nonZeroVols = rawVolValues.filter(v => v > 0).sort((a, b) => a - b);
    const volCap = nonZeroVols.length > 0 ? nonZeroVols[Math.floor(nonZeroVols.length / 2)] * 50 : Infinity;

    const volData = dataPoints.map((d, i) => ({{
        value: Math.min(rawVolValues[i], volCap),
        itemStyle: {{ color: d.open > d.close ? '#54FCFC' : '#FF3232' }}
    }}));

    const ma5 = dataPoints.map(d => d.ma5);
    const ma10 = dataPoints.map(d => d.ma10);
    const ma20 = dataPoints.map(d => d.ma20);
    const ma30 = dataPoints.map(d => d.ma30);
    const ma60 = dataPoints.map(d => d.ma60);

    // 高亮区域
    let markAreaData = [];
    if (highlightStart && highlightEnd) {{
        markAreaData = [[
            {{ xAxis: highlightStart, itemStyle: {{ color: 'rgba(250, 204, 21, 0.12)' }} }},
            {{ xAxis: highlightEnd }}
        ]];
    }}

    const commonAxis = {{
        type: 'category', data: dates, scale: true, boundaryGap: true,
        axisLine: {{ lineStyle: {{ color: '#333' }} }}
    }};

    return {{
        backgroundColor: '#080808',
        animation: false,
        axisPointer: {{ link: {{ xAxisIndex: 'all' }}, label: {{ backgroundColor: '#777' }} }},
        grid: [
            {{ left: '10%', right: '8%', top: '18%', height: '55%' }},
            {{ left: '10%', right: '8%', top: '74%', height: '14%' }},
            {{ left: '10%', right: '8%', top: '18%', height: '70%', show: false }}
        ],
        title: {{
            show: true,
            text: title,
            subtext: startDate ? `Start: ${{startDate}}` : '',
            left: 'center', top: 4,
            textStyle: {{ color: '#e2e8f0', fontSize: 13, fontWeight: 'bold' }},
            subtextStyle: {{ color: '#94a3b8', fontSize: 11 }}
        }},
        tooltip: {{
            trigger: 'axis', axisPointer: {{ type: 'cross' }},
            backgroundColor: 'rgba(20,20,20,0.85)', borderColor: '#333',
            textStyle: {{ color: '#eee', fontSize: 11 }},
            position: function(pos, params, dom, rect, size) {{
                return {{ top: 35, right: pos[0] < size.viewSize[0] / 2 ? 10 : undefined, left: pos[0] >= size.viewSize[0] / 2 ? 10 : undefined }};
            }},
            formatter: function(params) {{
                const k = params.find(p => p.seriesName === 'K线');
                if (!k) return '';
                const d = k.name;
                const o = k.data[1], c = k.data[2], l = k.data[3], h = k.data[4];
                const clr = c > o ? '#FF3232' : '#54FCFC';
                const m5 = params.find(p => p.seriesName === 'MA5');
                const m10 = params.find(p => p.seriesName === 'MA10');
                const m20 = params.find(p => p.seriesName === 'MA20');
                const m30 = params.find(p => p.seriesName === 'MA30');
                const m60 = params.find(p => p.seriesName === 'MA60');
                let ma = '';
                if (m5 && m5.value) ma += `<span style="color:#fff">MA5: ${{m5.value.toFixed(2)}}</span> `;
                if (m10 && m10.value) ma += `<span style="color:#D4D40B">MA10: ${{m10.value.toFixed(2)}}</span><br>`;
                if (m20 && m20.value) ma += `<span style="color:#FF80FF">MA20: ${{m20.value.toFixed(2)}}</span> `;
                if (m30 && m30.value) ma += `<span style="color:#00E600">MA30: ${{m30.value.toFixed(2)}}</span><br>`;
                if (m60 && m60.value) ma += `<span style="color:#54FCFC">MA60: ${{m60.value.toFixed(2)}}</span>`;
                return `<div style="font-weight:700;color:#aaa;font-size:11px">${{d}}</div>
                    <div style="font-size:11px;margin:4px 0">O:<span style="color:${{clr}}">${{o.toFixed(2)}}</span> C:<span style="color:${{clr}}">${{c.toFixed(2)}}</span><br>L:<span style="color:#ddd">${{l.toFixed(2)}}</span> H:<span style="color:#ddd">${{h.toFixed(2)}}</span></div>
                    <div style="font-size:10px;line-height:1.3">${{ma}}</div>`;
            }}
        }},
        xAxis: [
            {{ ...commonAxis, gridIndex: 0, axisLabel: {{ show: false }} }},
            {{ ...commonAxis, gridIndex: 1, axisLine: {{ show: false }}, axisTick: {{ show: false }}, axisLabel: {{ show: false }} }},
            {{ ...commonAxis, gridIndex: 2, show: false }}
        ],
        yAxis: [
            {{ scale: true, gridIndex: 0, splitLine: {{ lineStyle: {{ color: '#333', type: 'dashed', opacity: 0.5 }} }}, axisLabel: {{ color: '#FF3232', fontSize: 10 }} }},
            {{ scale: true, gridIndex: 1, splitNumber: 2, axisLabel: {{ show: true, color: '#888', fontSize: 9, formatter: function(val) {{
                if (val >= 100000000) return (val/100000000).toFixed(1) + '亿';
                if (val >= 10000) return (val/10000).toFixed(1) + '万';
                return val.toFixed(0);
            }} }}, splitLine: {{ show: false }} }},
            {{ scale: true, gridIndex: 2, show: false }}
        ],
        series: [
            {{
                name: 'K线', type: 'candlestick', xAxisIndex: 0, yAxisIndex: 0, data: kData,
                itemStyle: {{ color: '#000000', color0: '#54FCFC', borderColor: '#FF3232', borderColor0: '#54FCFC' }}
            }},
            {{ name: 'MA5', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma5, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#FFFFFF', opacity: 0.8 }} }},
            {{ name: 'MA10', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma10, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#D4D40B', opacity: 0.8 }} }},
            {{ name: 'MA20', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma20, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#FF80FF', opacity: 0.8 }} }},
            {{ name: 'MA30', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma30, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#00E600', opacity: 0.8 }} }},
            {{ name: 'MA60', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: ma60, smooth: true, showSymbol: false, lineStyle: {{ width: 1, color: '#54FCFC', opacity: 0.8 }} }},
            {{
                name: volumeLabel, type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: volData,
                itemStyle: {{ color: function(p) {{ return p.data.itemStyle.color; }} }}
            }},
            {{
                name: 'HL', type: 'line', xAxisIndex: 2, yAxisIndex: 2,
                data: dataPoints.map(() => 0), showSymbol: false, lineStyle: {{ opacity: 0 }},
                markArea: {{ silent: true, data: markAreaData }}
            }}
        ],
        dataZoom: [
            {{ type: 'inside', xAxisIndex: [0, 1, 2], start: zoomStart, end: 100 }}
        ]
    }};
}}

// ---- 渲染单个 K 线图 ----
function renderChart(containerId, dataPoints, highlightStart, highlightEnd, title, score, startDate, zoomStart) {{
    const container = document.getElementById(containerId);
    if (!container || !dataPoints || dataPoints.length === 0) return;

    const chart = echarts.init(container, null, {{ renderer: 'canvas' }});
    chartInstances[containerId] = chart;

    const option = buildKLineOption(dataPoints, highlightStart, highlightEnd, title, score, startDate, zoomStart);
    chart.setOption(option, true);
}}

// ---- 解析 ohlcv dict 为有序数组 ----
function ohlcvToArray(ohlcv) {{
    return Object.keys(ohlcv).sort().map(k => ({{
        date: k,
        open: ohlcv[k].open || 0,
        close: ohlcv[k].close || 0,
        high: ohlcv[k].high || 0,
        low: ohlcv[k].low || 0,
        volume: ohlcv[k].volume || 0,
        amount: ohlcv[k].amount || 0,
        ma5: ohlcv[k].ma5,
        ma10: ohlcv[k].ma10,
        ma20: ohlcv[k].ma20,
        ma30: ohlcv[k].ma30,
        ma60: ohlcv[k].ma60
    }}));
}}

// ---- 全局变量与反馈留痕状态 ----
let currentMatchIndex = 0;
let hideFutureBars = false;
let blindModeUsed = !!(DATA.feedback && DATA.feedback.blind_mode_used);
const deletedMap = new Map();   // rawIdx -> {{ reason: 'not_similar'|'collapsed', at: ISOString }}
const ratingMap = new Map();    // rawIdx -> {{ value: 'very_similar'|'similar'|'average', at: ISOString|null }}
const noteMap = new Map();      // rawIdx -> {{ value: string, at: ISOString|null }}
const undoStack = [];           // snapshots of deletedMap entries

const RATING_LABELS = {{ very_similar: '非常像', similar: '比较像', average: '一般' }};
const ICON_COLLAPSE = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="2,4 6,8 9,5 14,12"/><polyline points="10,12 14,12 14,8"/></svg>';
const ICON_DELETE = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><line x1="4" y1="4" x2="12" y2="12"/><line x1="12" y1="4" x2="4" y2="12"/></svg>';

function matchKey(m) {{
    return `${{m.code || ''}}|${{m.highlight_start || ''}}|${{m.highlight_end || ''}}|${{m.length || ''}}`;
}}

function hydrateExistingFeedback() {{
    const items = DATA.feedback && DATA.feedback.items ? DATA.feedback.items : null;
    if (!items || !Array.isArray(DATA.matches)) return;
    DATA.matches.forEach((m, idx) => {{
        const rec = items[matchKey(m)];
        if (!rec) return;
        if (rec.rating && RATING_LABELS[rec.rating]) ratingMap.set(idx, {{ value: rec.rating, at: rec.rated_at || null }});
        if (rec.note) noteMap.set(idx, {{ value: rec.note, at: rec.noted_at || null }});
    }});
}}

function getActiveIndices() {{
    if (!Array.isArray(DATA.matches)) return [];
    const res = [];
    for (let i = 0; i < DATA.matches.length; i++) {{
        if (!deletedMap.has(i)) res.push(i);
    }}
    return res;
}}

function buildFeedbackObject() {{
    const prevItems = (DATA.feedback && DATA.feedback.items) ? JSON.parse(JSON.stringify(DATA.feedback.items)) : {{}};
    const baseMeta = Object.assign({{
        target_code: '{target_code}',
        target_name: '{target_name}',
        generated_at: '{datetime.date.today().isoformat()}',
        frequency: '{frequency or "D"}',
        mode_label: '{mode_label or ""}'
    }}, DATA.meta || {{}});

    (DATA.matches || []).forEach((m, idx) => {{
        const key = matchKey(m);
        const del = deletedMap.get(idx);
        const existing = prevItems[key] || {{}};
        const rObj = ratingMap.get(idx);
        const nObj = noteMap.get(idx);
        prevItems[key] = Object.assign({{}}, existing, {{
            code: m.code || '',
            name: m.name || '',
            length: m.length,
            similarity: m.similarity,
            date_range: m.date_range || '',
            start_date: m.start_date || '',
            highlight_start: m.highlight_start || '',
            highlight_end: m.highlight_end || '',
            original_rank: existing.original_rank || (idx + 1),
            status: del ? 'deleted' : 'kept',
            delete_reason: del ? del.reason : null,
            deleted_at: del ? (del.at || null) : null,
            rating: rObj ? rObj.value : null,
            rated_at: rObj ? (rObj.at || null) : null,
            note: nObj ? nObj.value : '',
            noted_at: nObj ? (nObj.at || null) : null,
            expectation: existing.expectation || null
        }});
    }});

    return {{
        schema_version: 1,
        updated_at: new Date().toISOString(),
        blind_mode_used: blindModeUsed,
        meta: baseMeta,
        items: prevItems
    }};
}}

function sliceOhlcvForFeedback(ohlcv, hlStart, hlEnd) {{
    if (!ohlcv) return {{}};
    const keys = Object.keys(ohlcv).sort();
    const sIdx = keys.indexOf(hlStart);
    const eIdx = keys.indexOf(hlEnd);
    const from = sIdx >= 0 ? Math.max(0, sIdx - 60) : 0;
    const to = eIdx >= 0 ? eIdx + 1 : keys.length;
    const out = {{}};
    for (let i = from; i < to; i++) out[keys[i]] = ohlcv[keys[i]];
    return out;
}}

function renderTags() {{
    const tagsGrid = document.getElementById('tags-grid');
    tagsGrid.innerHTML = '';
    (DATA.matches || []).forEach((m, idx) => {{
        const tag = document.createElement('div');
        const isDel = deletedMap.has(idx);
        tag.className = 'match-tag' + (idx === currentMatchIndex ? ' active' : '') + (isDel ? ' deleted' : '');
        tag.dataset.index = idx;
        const rObj = ratingMap.get(idx);
        const r = rObj ? rObj.value : null;
        const chip = r ? `<span class="rating-chip ${{r}}">${{RATING_LABELS[r]}}</span>` : '';
        tag.innerHTML = `
            <div class="match-tag-info">
                <div class="match-tag-code"><span>${{m.code}} ${{m.name || ''}}</span>${{chip}}</div>
                <div class="match-tag-meta">Len: ${{m.length}}K | ${{m.date_range}}</div>
            </div>
            <div class="match-tag-score">${{m.similarity.toFixed(2)}}%</div>
            <div class="fb-icon-group">
                <button class="fb-icon-btn collapse-btn" title="走势塌缩（移除，不计入不像负样本）" onclick="removeMatch(${{idx}}, 'collapsed', event)">${{ICON_COLLAPSE}}</button>
                <button class="fb-icon-btn delete-btn" title="不像（删除并记为算法负样本）" onclick="removeMatch(${{idx}}, 'not_similar', event)">${{ICON_DELETE}}</button>
            </div>
        `;
        tag.addEventListener('click', () => switchMatch(idx));
        tagsGrid.appendChild(tag);
    }});
}}

function renderFeedbackBar(idx) {{
    const bar = document.getElementById('current-match-fb');
    if (!bar) return;
    if (idx < 0 || !DATA.matches || !DATA.matches[idx] || deletedMap.has(idx)) {{
        bar.innerHTML = '';
        return;
    }}
    const curRating = (ratingMap.get(idx) || {{}}).value || '';
    const curNote = ((noteMap.get(idx) || {{}}).value || '').replace(/"/g, '&quot;');
    const pills = ['very_similar', 'similar', 'average'].map(r =>
        `<button class="fb-pill ${{curRating === r ? 'active' : ''}}" data-rating="${{r}}" onclick="toggleRating(${{idx}}, '${{r}}')">${{RATING_LABELS[r]}}</button>`
    ).join('');
    bar.innerHTML = `
        ${{pills}}
        <input class="fb-note" type="text" placeholder="可选备注（如：最后5根博弈很像 / 均线破位）" value="${{curNote}}" oninput="setMatchNote(${{idx}}, this.value)">
        <div class="fb-icon-group">
            <button class="fb-icon-btn collapse-btn" title="走势塌缩（移除，不计入不像负样本）" onclick="removeMatch(${{idx}}, 'collapsed', event)">${{ICON_COLLAPSE}}</button>
            <button class="fb-icon-btn delete-btn" title="不像（删除并记为算法负样本）" onclick="removeMatch(${{idx}}, 'not_similar', event)">${{ICON_DELETE}}</button>
        </div>
    `;
}}

function toggleRating(idx, rating) {{
    const cur = ratingMap.get(idx);
    if (cur && cur.value === rating) ratingMap.delete(idx);
    else ratingMap.set(idx, {{ value: rating, at: new Date().toISOString() }});
    renderFeedbackBar(idx);
    renderTags();
}}

function setMatchNote(idx, text) {{
    const val = (text || '').trim();
    if (val) noteMap.set(idx, {{ value: val, at: new Date().toISOString() }});
    else noteMap.delete(idx);
}}

function removeMatch(idx, reason, e) {{
    if (e) e.stopPropagation();
    if (deletedMap.has(idx)) return;
    undoStack.push(Array.from(deletedMap.entries()));
    if (undoStack.length > 30) undoStack.shift();
    deletedMap.set(idx, {{ reason: reason || 'not_similar', at: new Date().toISOString() }});
    document.getElementById('undoBtn').disabled = false;
    const actives = getActiveIndices();
    if (actives.length > 0) {{
        const nextIdx = actives.includes(currentMatchIndex) ? currentMatchIndex : actives[0];
        switchMatch(nextIdx);
    }} else {{
        document.getElementById('current-match-indicator').textContent = '(0/0)';
        document.getElementById('current-match-header').innerHTML = '<div class="card-code" style="color:#64748b;">所有匹配结果已移除</div>';
        document.getElementById('current-match-fb').innerHTML = '';
        if (chartInstances['chart-current-match']) {{
            chartInstances['chart-current-match'].dispose();
            delete chartInstances['chart-current-match'];
        }}
    }}
    renderTags();
}}

function undoDelete() {{
    if (!undoStack.length) return;
    const prev = undoStack.pop();
    deletedMap.clear();
    prev.forEach(([k, v]) => deletedMap.set(k, v));
    document.getElementById('undoBtn').disabled = undoStack.length === 0;
    const actives = getActiveIndices();
    if (actives.length > 0) {{
        switchMatch(actives.includes(currentMatchIndex) ? currentMatchIndex : actives[0]);
    }}
    renderTags();
}}

function toggleHideFuture() {{
    hideFutureBars = !hideFutureBars;
    if (hideFutureBars) blindModeUsed = true;
    const btn = document.getElementById('hideFutureBtn');
    if (btn) {{
        btn.classList.toggle('active', hideFutureBars);
        btn.textContent = hideFutureBars ? '👁 显示后续' : '🙈 隐藏后续';
    }}
    const actives = getActiveIndices();
    if (actives.length > 0 && !deletedMap.has(currentMatchIndex)) {{
        switchMatch(currentMatchIndex);
    }}
}}

// ---- 初始化 ----
function init() {{
    hydrateExistingFeedback();
    // 渲染目标形态
    if (DATA.target && DATA.target.ohlcv) {{
        const pts = ohlcvToArray(DATA.target.ohlcv);
        const hlIdx = pts.findIndex(p => p.date === DATA.target.highlight_start);
        const zoomStartIdx = Math.max(0, hlIdx - 60);
        const zoomStart = pts.length > 0 ? zoomStartIdx / pts.length * 100 : 0;
        renderChart('chart-target', pts, DATA.target.highlight_start, DATA.target.highlight_end,
            '{target_code} {target_name}', 100, pts.length > 0 ? pts[0].date : '', zoomStart);
    }}

    // 检查匹配结果
    const emptyState = document.getElementById('empty-state');

    if (!DATA.matches || DATA.matches.length === 0) {{
        emptyState.style.display = 'block';
        document.querySelector('.match-panel').style.display = 'none';
        document.querySelector('.tags-container').style.display = 'none';
        return;
    }}

    emptyState.style.display = 'none';
    renderTags();
    switchMatch(0);
}}

// ---- 切换匹配结果 ----
function switchMatch(index) {{
    if (index < 0 || index >= DATA.matches.length || deletedMap.has(index)) return;

    currentMatchIndex = index;
    const match = DATA.matches[index];
    const actives = getActiveIndices();
    const pos = actives.indexOf(index);

    // 更新标签激活状态
    document.querySelectorAll('.match-tag').forEach(tag => {{
        tag.classList.toggle('active', parseInt(tag.dataset.index) === index);
    }});

    // 更新指示器
    document.getElementById('current-match-indicator').textContent =
        `(${{pos + 1}}/${{actives.length}})`;

    // 更新卡片头部与反馈栏
    document.getElementById('current-match-header').innerHTML = `
        <div>
            <div class="card-code">${{match.code}} ${{match.name || ''}}</div>
            <div class="card-meta">Len: ${{match.length}}K | Period: ${{match.date_range}}</div>
        </div>
        <div class="card-score">${{match.similarity.toFixed(2)}}%</div>
    `;
    renderFeedbackBar(index);

    // 销毁旧图表
    if (chartInstances['chart-current-match']) {{
        chartInstances['chart-current-match'].dispose();
        delete chartInstances['chart-current-match'];
    }}

    // 渲染新图表（盲测模式截断到 highlight_end）
    let pts = ohlcvToArray(match.ohlcv);
    if (hideFutureBars && match.highlight_end) {{
        const endIdx = pts.findIndex(p => p.date === match.highlight_end);
        if (endIdx >= 0) pts = pts.slice(0, endIdx + 1);
    }}
    const matchHlIdx = pts.findIndex(p => p.date === match.highlight_start);
    const matchZoomStart = matchHlIdx > 0 ? Math.max(0, matchHlIdx - 40) / pts.length * 100 : 0;
    renderChart('chart-current-match', pts, match.highlight_start, match.highlight_end,
        match.code, match.similarity, match.start_date, matchZoomStart);
}}

init();

// ---- 下载功能 ----
async function exportAllImagesAsZip() {{
    if (!DATA.matches || DATA.matches.length === 0 || typeof JSZip === 'undefined') return;
    const btn = document.getElementById('zipBtn');
    btn.textContent = '⏳ 打包中...';
    btn.disabled = true;

    const zip = new JSZip();
    const folder = zip.folder('K线形态_' + new Date().toISOString().split('T')[0]);

    // 导出目标形态
    if (chartInstances['chart-target']) {{
        const url = chartInstances['chart-target'].getDataURL({{ pixelRatio: 2, backgroundColor: '#080808' }});
        folder.file('target.png', dataURLToBlob(url));
    }}

    // 临时渲染所有匹配结果
    const tempContainer = document.createElement('div');
    tempContainer.style.cssText = 'position:absolute;left:-9999px;width:800px;height:400px;';
    document.body.appendChild(tempContainer);

    const tempCharts = [];
    for (let i = 0; i < DATA.matches.length; i++) {{
        const match = DATA.matches[i];
        const chartDiv = document.createElement('div');
        chartDiv.id = 'temp-chart-' + i;
        chartDiv.style.cssText = 'width:100%;height:100%;';
        tempContainer.appendChild(chartDiv);

        const pts = ohlcvToArray(match.ohlcv);
        const chart = echarts.init(chartDiv);
        const option = buildKLineOption(pts, match.highlight_start, match.highlight_end,
            match.code, match.similarity, match.start_date);
        chart.setOption(option);
        tempCharts.push({{ chart, filename: `match-${{i + 1}}_${{match.code}}.png` }});
    }}

    // 等待渲染完成后导出
    await new Promise(resolve => setTimeout(resolve, 500));

    tempCharts.forEach(item => {{
        const url = item.chart.getDataURL({{ pixelRatio: 2, backgroundColor: '#080808' }});
        folder.file(item.filename, dataURLToBlob(url));
        item.chart.dispose();
    }});

    document.body.removeChild(tempContainer);

    const content = await zip.generateAsync({{ type: 'blob' }});
    const a = document.createElement('a');
    a.href = URL.createObjectURL(content);
    a.download = 'K线形态_' + new Date().toISOString().split('T')[0] + '.zip';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    btn.textContent = '📷 存图(ZIP)';
    btn.disabled = false;
}}

function dataURLToBlob(dataURL) {{
    const arr = dataURL.split(',');
    const mime = arr[0].match(/:(.*?);/)[1];
    const bstr = atob(arr[1]);
    let n = bstr.length;
    const u8arr = new Uint8Array(n);
    while (n--) u8arr[n] = bstr.charCodeAt(n);
    return new Blob([u8arr], {{ type: mime }});
}}

function exportFeedbackJson() {{
    const fb = buildFeedbackObject();
    const ohlcvByKey = {{}};
    (DATA.matches || []).forEach(m => {{
        ohlcvByKey[matchKey(m)] = sliceOhlcvForFeedback(m.ohlcv, m.highlight_start, m.highlight_end);
    }});
    const payload = {{
        schema_version: 1,
        exported_at: new Date().toISOString(),
        source: 'offline_html',
        meta: fb.meta,
        blind_mode_used: fb.blind_mode_used,
        target: {{
            code: DATA.target ? DATA.target.code : '{target_code}',
            length: DATA.target ? DATA.target.length : null,
            date_range: DATA.target ? DATA.target.date_range : '',
            highlight_start: DATA.target ? DATA.target.highlight_start : '',
            highlight_end: DATA.target ? DATA.target.highlight_end : '',
            ohlcv: DATA.target ? sliceOhlcvForFeedback(DATA.target.ohlcv, DATA.target.highlight_start, DATA.target.highlight_end) : {{}}
        }},
        candidates: Object.keys(fb.items).map(k => Object.assign({{ key: k }}, fb.items[k], {{
            ohlcv: ohlcvByKey[k] || null
        }})).sort((a, b) => (a.original_rank || 999) - (b.original_rank || 999))
    }};
    const blob = new Blob([JSON.stringify(payload, null, 2)], {{ type: 'application/json;charset=utf-8' }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = '反馈_{target_code}_{target_name}_{today_str}.json';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}}

function saveAsSelfContainedHtml() {{
    const fb = buildFeedbackObject();
    const keptMatches = (DATA.matches || []).filter((_, idx) => !deletedMap.has(idx));
    const updatedData = Object.assign({{}}, DATA, {{ matches: keptMatches, feedback: fb }});
    const serialized = JSON.stringify(updatedData).replace(/<\\//g, '<\\\\/');
    const clone = document.documentElement.cloneNode(true);
    let htmlStr = '<!DOCTYPE html>\\n' + clone.outerHTML;
    const marker = 'const DATA = ';
    const start = htmlStr.indexOf(marker);
    if (start !== -1) {{
        let i = start + marker.length, depth = 0, inStr = false, strCh = '', esc = false;
        while (i < htmlStr.length) {{
            const c = htmlStr[i];
            if (esc) {{ esc = false; i++; continue; }}
            if (inStr && c === '\\\\') {{ esc = true; i++; continue; }}
            if (!inStr && (c === '"' || c === "'")) {{ inStr = true; strCh = c; i++; continue; }}
            if (inStr && c === strCh) {{ inStr = false; i++; continue; }}
            if (!inStr) {{
                if (c === '{{') depth++;
                else if (c === '}}') {{ depth--; if (depth === 0) break; }}
            }}
            i++;
        }}
        htmlStr = htmlStr.slice(0, start + marker.length) + serialized + htmlStr.slice(i + 1);
    }}
    const blob = new Blob([htmlStr], {{ type: 'text/html;charset=utf-8' }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = '形态匹配报告_{target_code}_{target_name}_{today_str}.html';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}}
</script>
{forecast_block}
</body>
</html>"""

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[{datetime.datetime.now()}] 报告生成完毕: {file_path}")

    return file_path
