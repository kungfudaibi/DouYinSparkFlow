import os
import traceback
from pathlib import Path

from playwright.sync_api import sync_playwright


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def get_browser():
    """启动一个使用固定用户目录的 Chromium 持久上下文。"""
    user_data_dir = os.getenv("BROWSER_USER_DATA_DIR", "").strip()
    if not user_data_dir:
        raise RuntimeError(
            "缺少 BROWSER_USER_DATA_DIR；为避免登录态失效，已禁用临时 Cookie 会话"
        )

    profile_dir = Path(user_data_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)

    playwright = sync_playwright().start()
    try:
        cdp_url = os.getenv("BROWSER_CDP_URL", "").strip()
        if cdp_url:
            browser = playwright.chromium.connect_over_cdp(cdp_url, timeout=15000)
            if not browser.contexts:
                raise RuntimeError("CDP 浏览器没有可用上下文")
            return playwright, browser.contexts[0]
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=_env_bool("BROWSER_HEADLESS", True),
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            viewport={"width": 1440, "height": 1000},
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-software-rasterizer",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-domain-reliability",
                "--disable-sync",
                "--disable-features=Translate,MediaRouter,OptimizationHints",
                "--remote-debugging-address=127.0.0.1",
                "--remote-debugging-port=9222",
                "--remote-allow-origins=*",
            ],
        )
        return playwright, context
    except Exception:
        traceback.print_exc()
        playwright.stop()
        raise
