#!/usr/bin/env python3
"""只负责打开登录页、等待人工登录并保存登录状态。

登录成功后立即退出，不做页面截图或结构采集，避免页面轮询/截图导致卡住。
"""

from __future__ import annotations

import time
from pathlib import Path

from app_runtime import data_dir, ensure_chromium
from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = data_dir()
PROFILE_DIR = DATA_DIR / ".browser-profile"
STORAGE_STATE = DATA_DIR / "storage-state.json"
LOGIN_URL = "http://222.80.227.121:30003/personnel-vehicle/#/login"
TIMEOUT_SECONDS = 600


def main() -> int:
    PROFILE_DIR.mkdir(exist_ok=True)
    ensure_chromium()
    print("正在打开登录页……")
    print("请在浏览器中选择“企业级”，手动输入账号、密码和图形验证码。")
    print("登录成功后脚本会自动保存状态并关闭浏览器。")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1440, "height": 900},
            args=["--start-maximized"],
        )
        page = context.pages[0] if context.pages else context.new_page()

        try:
            page.goto(LOGIN_URL, wait_until="domcontentloaded")

            # 登录成功后 hash 路由会离开 /login；给前端跳转和 token 写入留 3 秒。
            page.wait_for_function(
                """
                () => !location.hash.includes('/login')
                  && document.body
                  && document.body.innerText.trim().length > 0
                """,
                timeout=TIMEOUT_SECONDS * 1000,
            )
            page.wait_for_timeout(3000)
            context.storage_state(path=str(STORAGE_STATE))
            print(f"[成功] 登录状态已保存：{STORAGE_STATE}")
            print("[完成] 可以回到图形界面点击“演练”或“试跑 1 条”。")
            return 0
        except Exception as exc:
            print(f"[提示] 未检测到登录完成或浏览器已关闭：{exc}")
            print("如果已经登录但脚本未自动退出，请直接关闭浏览器后重新点击“登录/检查环境”。")
            return 0
        finally:
            try:
                context.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
