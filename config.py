"""共享配置 — 从 .env 文件加载 API token，fallback 到环境变量

路径契约：
- ROOT / INSTALL_DIR：代码根 / 软件安装根。
- DATA_DIR：默认 data/ 下的 quant_data/ 与 tdx_db/；未迁移的旧工作目录仍读根目录。
- A_DATA_DIR / US_DATA_DIR：开发态保留根 a/、us/ 宽表与池；客户显式数据根仍含 a/、us/。
- WEB_DIR：开发态 web/；旧客户软件包仍可用安装根 templates/、static/。
- RUNTIME_DIR：日志、上传、断点与历史产物；可用 SONETTO_RUNTIME_DIR 显式覆盖。
- READONLY：客户模式标志。True 时禁用全市场 scheduler / crawl，
            但匹配前置的"单只更新"hook（CLAUDE.md §9）保留启用。

旧路径兼容只用于 2026-10-04 前的工作目录和客户包；全部迁移后可撤掉存在性回退。
"""
import os

ROOT = os.path.dirname(os.path.abspath(__file__))

INSTALL_DIR = os.environ.get("SONETTO_INSTALL_DIR", ROOT)
_explicit_data_dir = os.environ.get("SONETTO_DATA_DIR")
_local_layout = _explicit_data_dir is None and os.path.normcase(os.path.abspath(INSTALL_DIR)) == os.path.normcase(ROOT)
_default_data_dir = os.path.join(INSTALL_DIR, "data")
_consolidated_data_present = any(os.path.isdir(os.path.join(_default_data_dir, name)) for name in ("quant_data", "tdx_db"))
DATA_DIR = os.environ.get(
    "SONETTO_DATA_DIR",
    _default_data_dir if not _local_layout or _consolidated_data_present else ROOT,
)
QUANT_DATA = os.path.join(DATA_DIR, "quant_data")
TDX_DATA_DIR = os.path.join(DATA_DIR, "tdx_db")
A_DATA_DIR = os.path.join(ROOT if _local_layout else DATA_DIR, "a")
US_DATA_DIR = os.path.join(ROOT if _local_layout else DATA_DIR, "us")
_consolidated_web = os.path.join(INSTALL_DIR, "web")
WEB_DIR = _consolidated_web if all(os.path.isdir(os.path.join(_consolidated_web, name)) for name in ("templates", "static")) else INSTALL_DIR

# Explicit custom data roots must keep their runtime isolated too (including tests).
_standard_data_dir = os.path.normcase(os.path.abspath(DATA_DIR)) == os.path.normcase(os.path.abspath(_default_data_dir))
RUNTIME_DIR = os.environ.get("SONETTO_RUNTIME_DIR", os.path.join(ROOT if _local_layout or _standard_data_dir else DATA_DIR, "runtime"))


def _runtime_path(name, legacy):
    """Preserve pre-2026-10-04 runtime files until that installation is migrated.

    Remove this fallback after legacy installations have migrated. An explicit
    SONETTO_RUNTIME_DIR always wins, even when an old directory exists.
    """
    preferred = os.path.join(RUNTIME_DIR, name)
    if "SONETTO_RUNTIME_DIR" not in os.environ and not os.path.isdir(preferred) and os.path.isdir(legacy):
        return legacy
    return preferred


_legacy_runtime_root = ROOT if _local_layout or _standard_data_dir else DATA_DIR
LOG_DIR = _runtime_path("logs", os.path.join(_legacy_runtime_root, "logs"))
UPLOAD_DIR = _runtime_path("semi_daily_data", os.path.join(_legacy_runtime_root, "semi_daily_data"))
STATE_DIR = _runtime_path(".update_state", os.path.join(DATA_DIR, ".update_state"))
ETF_WEIGHT_REPORT_DIR = _runtime_path("etf_weight_reports", os.path.join(_legacy_runtime_root, "etf_weight_reports"))
REPORTS_DIR = os.environ.get("SONETTO_REPORTS_DIR", os.path.join(ROOT, "reports"))
A_REPORT_DIR = os.path.join(REPORTS_DIR, "a")
US_REPORT_DIR = os.path.join(REPORTS_DIR, "us")


def report_directories(market):
    """New reports first; retain pre-centralization paths for older clients.

    Drop legacy reads when all clients and external report managers have migrated.
    An explicit SONETTO_REPORTS_DIR is isolated and does not read legacy reports.
    """
    market = str(market).lower()
    if market not in ("a", "us"):
        raise ValueError("Unknown report market")
    candidates = [os.path.join(REPORTS_DIR, market)]
    if "SONETTO_REPORTS_DIR" not in os.environ:
        candidates.append(os.path.join(ROOT, market, "报告"))
    result, seen = [], set()
    for directory in candidates:
        identity = os.path.normcase(os.path.realpath(directory))
        if identity not in seen:
            result.append(directory)
            seen.add(identity)
    return result


def find_report_path(market, filename):
    """Return a flat report file without allowing directory traversal."""
    if not filename or filename in (".", "..") or os.path.basename(filename) != filename:
        return None
    for directory in report_directories(market):
        path = os.path.join(directory, filename)
        if os.path.isfile(path):
            return path
    return None
READONLY = os.environ.get("SONETTO_READONLY", "0") == "1"
TDX_ONLY = os.environ.get("SONETTO_TDX_ONLY", "").strip() == "1"


def _load_dotenv_file(env_path):
    """手动解析单个 .env 文件 (无 python-dotenv 依赖)；先到的 key 优先"""
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip()
            if key not in os.environ:
                os.environ[key] = val


def _load_dotenv():
    """按优先级加载 .env：用户态（%APPDATA%\\Sonetto\\.env）> 项目根"""
    appdata = os.environ.get("APPDATA")
    if appdata:
        _load_dotenv_file(os.path.join(appdata, "Sonetto", ".env"))  # 封装态
    _load_dotenv_file(os.path.join(ROOT, ".env"))                    # dev 兜底


_load_dotenv()

TUSHARE_TOKEN = os.environ.get("TUSHARE_TOKEN", "")
FMP_API_KEY = os.environ.get("FMP_API_KEY", "")


def _validate_tokens():
    """验证必需的API密钥是否已配置"""
    missing = []
    placeholder_values = ["your_tushare_token_here", "your_fmp_key_here"]

    if not TUSHARE_TOKEN or TUSHARE_TOKEN in placeholder_values:
        missing.append("TUSHARE_TOKEN")
    if not FMP_API_KEY or FMP_API_KEY in placeholder_values:
        missing.append("FMP_API_KEY")

    if missing:
        # 不用 emoji（嵌入式 Python 在 GBK 终端 print 会 UnicodeEncodeError）
        print(f"[WARN] 以下 API 密钥未配置或使用默认值: {', '.join(missing)}")
        print("       开发环境：复制 scripts/dev/env.example 为 .env；客户版：按安装手册配置")
        print("       部分功能可能受限，但系统会自动降级到其他数据源")
        return False
    return True


# 启动时验证密钥（仅警告，不阻止运行）
_validate_tokens()
