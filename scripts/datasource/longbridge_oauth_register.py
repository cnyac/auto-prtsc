"""注册长桥 OAuth public client（一次性，会创建远端 client）。"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import config  # noqa: F401  # 加载 %APPDATA%\Sonetto\.env


def _region() -> str:
    configured = os.environ.get("LONGBRIDGE_REGION", "").strip().lower()
    if configured in ("cn", "global"):
        return configured
    try:
        with urllib.request.urlopen("https://geotest.lbkrs.com", timeout=3):
            return "cn"
    except Exception:
        return "global"


def main():
    ap = argparse.ArgumentParser(description="注册长桥 OAuth public client")
    ap.add_argument("--region", choices=("auto", "cn", "global"), default="auto")
    args = ap.parse_args()
    region = _region() if args.region == "auto" else args.region
    host = "https://openapi.longbridge.cn" if region == "cn" else "https://openapi.longbridge.com"
    body = json.dumps({
        "redirect_uris": ["http://localhost:60355/callback"],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_name": "Sonetto Local",
    }).encode("utf-8")
    request = urllib.request.Request(
        f"{host}/oauth2/register",
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "Sonetto/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise SystemExit(f"OAuth client 注册失败：HTTP {exc.code} {detail}") from None
    except Exception as exc:
        raise SystemExit(f"OAuth client 注册失败：{str(exc)[:300]}") from None

    client_id = result.get("client_id")
    if not client_id:
        raise SystemExit("OAuth client 注册返回中缺少 client_id")
    print(f"region={region}")
    print(client_id)


if __name__ == "__main__":
    main()
