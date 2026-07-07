"""共享配置 — 从 .env 文件加载 API token，fallback 到环境变量

封装态下路径解耦：
- INSTALL_DIR：软件安装目录（Sonetto 通过环境变量注入；dev 态 = 项目根）
- DATA_DIR：数据根（含 quant_data/、a/*.parquet、us/*.parquet 等；客户解压数据包到此）
- QUANT_DATA：行情切片根（DATA_DIR/quant_data）
- READONLY：客户模式标志。True 时禁用全市场 scheduler / crawl，
            但匹配前置的"单只更新"hook（CLAUDE.md §9）保留启用。

dev 态下三个环境变量都未设，全部回落到项目根，零行为变化。
"""
import os

ROOT = os.path.dirname(os.path.abspath(__file__))

INSTALL_DIR = os.environ.get("SONETTO_INSTALL_DIR", ROOT)
DATA_DIR = os.environ.get(
    "SONETTO_DATA_DIR",
    os.path.join(INSTALL_DIR, "data") if INSTALL_DIR != ROOT else ROOT,
)
QUANT_DATA = os.path.join(DATA_DIR, "quant_data")
A_DATA_DIR = os.path.join(DATA_DIR, "a")    # A 股数据子目录（宽表、Names、stock_pool、etf_cache 等）
US_DATA_DIR = os.path.join(DATA_DIR, "us")  # 美股数据子目录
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
XFINLINK_API_KEY = os.environ.get("XFINLINK_API_KEY", "")
FMP_API_KEY = os.environ.get("FMP_API_KEY", "")


def _validate_tokens():
    """验证必需的API密钥是否已配置"""
    missing = []
    placeholder_values = ["your_tushare_token_here", "your_xfinlink_key_here", "your_fmp_key_here"]

    if not TUSHARE_TOKEN or TUSHARE_TOKEN in placeholder_values:
        missing.append("TUSHARE_TOKEN")
    if not XFINLINK_API_KEY or XFINLINK_API_KEY in placeholder_values:
        missing.append("XFINLINK_API_KEY")
    if not FMP_API_KEY or FMP_API_KEY in placeholder_values:
        missing.append("FMP_API_KEY")

    if missing:
        # 不用 emoji（嵌入式 Python 在 GBK 终端 print 会 UnicodeEncodeError）
        print(f"[WARN] 以下 API 密钥未配置或使用默认值: {', '.join(missing)}")
        print("       请复制 .env.example 为 .env 并填入真实密钥（或通过 Sonetto 首启向导配置）")
        print("       部分功能可能受限，但系统会自动降级到其他数据源")
        return False
    return True


# 启动时验证密钥（仅警告，不阻止运行）
_validate_tokens()
