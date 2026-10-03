"""长桥 OAuth 一次性浏览器授权。

首次运行会打开浏览器；成功后 SDK 将 token 保存到用户目录。后续程序启动直接
复用缓存并自动刷新，不再要求登录。
"""
import os
import sys
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import config  # noqa: F401  # 加载 %APPDATA%\Sonetto\.env
from sonetto.longbridge_fetchers import OAUTH_CLIENT_ID_ENV, oauth_config_kwargs, oauth_token_path


def main():
    client_id = os.environ.get(OAUTH_CLIENT_ID_ENV, "").strip()
    if not client_id:
        raise SystemExit(
            f"缺少 {OAUTH_CLIENT_ID_ENV}；请先注册 OAuth client 并将 client_id 写入 "
            "%APPDATA%\\Sonetto\\.env"
        )
    try:
        from longbridge.openapi import Config, OAuthBuilder
    except ImportError:
        raise SystemExit("未安装 longbridge SDK，请先安装 requirements") from None

    def open_authorization(url):
        print("正在打开长桥授权页面；请在浏览器中登录并确认授权。")
        if not webbrowser.open(url, new=1):
            print(f"浏览器未自动打开，请手动访问：{url}")

    try:
        oauth = OAuthBuilder(client_id).build(open_authorization)
        Config.from_oauth(
            oauth,
            enable_print_quote_packages=False,
            **oauth_config_kwargs(),
        )
    except Exception as exc:
        raise SystemExit(f"长桥 OAuth 授权失败：{str(exc)[:300]}") from None

    token_path = oauth_token_path(client_id)
    if not token_path.is_file():
        raise SystemExit(f"OAuth 已返回但未找到 token 缓存：{token_path}")
    print(f"长桥 OAuth 授权成功；token 已由 SDK 保存到：{token_path}")
    print("后续启动会自动复用并刷新，无需再次登录。")


if __name__ == "__main__":
    main()
