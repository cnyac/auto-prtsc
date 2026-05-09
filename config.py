"""共享配置 — 从 .env 文件加载 API token，fallback 到环境变量"""
import os

ROOT = os.path.dirname(os.path.abspath(__file__))


def _load_dotenv():
    """手动解析 .env 文件 (无 python-dotenv 依赖)"""
    env_path = os.path.join(ROOT, ".env")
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
        print(f"⚠️ 警告：以下API密钥未配置或使用默认值：{', '.join(missing)}")
        print("请复制 .env.example 为 .env 并填入真实密钥")
        print("部分功能可能受限，但系统会自动降级到其他数据源")
        return False
    return True


# 启动时验证密钥（仅警告，不阻止运行）
_validate_tokens()
