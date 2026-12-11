#!/usr/bin/env python3
"""打开审核详情并展开“处理结果”选择器，只采集选项，不提交。"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / ".browser-profile"
OUTPUT_DIR = BASE_DIR / "inspect-output"
DETAIL_URL = (
    "http://222.80.227.121:30003/personnel-vehicle/#/auditDetail"
    "?id=1da5b81e9f43499d98d11d6012f0b74c&type=1&tab=1"
)


def safe_name(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", text).strip("-")[:80] or "page"


def save(page, label: str) -> None:
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = f"{ts}-{safe_name(label)}"
    (OUTPUT_DIR / f"{name}.html").write_text(page.content(), encoding="utf-8")
    page.screenshot(path=str(OUTPUT_DIR / f"{name}.png"), full_page=True)
    text = page.locator("body").inner_text()
    (OUTPUT_DIR / f"{name}-text.txt").write_text(text, encoding="utf-8")
    print(f"[采集] {OUTPUT_DIR / f'{name}.png'}")
    print(f"[文本]\n{text}")


def main() -> None:
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1440, "height": 900},
            args=["--start-maximized"],
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(DETAIL_URL, wait_until="domcontentloaded")
        page.wait_for_selector("#van-field-1-input", state="visible", timeout=15000)

        page.locator(".van-cell", has_text="处理结果").first.click()
        page.wait_for_timeout(1500)
        save(page, "result-picker")

        # 只读取选项，不点击确认/提交。
        options = page.evaluate(
            """
            () => Array.from(document.querySelectorAll(
              '.van-picker__column, .van-picker__option, .van-picker-column__item, li, .van-picker__toolbar'
            )).map(el => ({
              tag: el.tagName.toLowerCase(),
              text: (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' '),
              className: el.className || ''
            })).filter(x => x.text)
            """
        )
        print("[选项]")
        print(json.dumps(options, ensure_ascii=False, indent=2))

        while context.pages:
            time.sleep(2)
        try:
            context.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
