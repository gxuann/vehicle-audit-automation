#!/usr/bin/env python3
"""打开园区车辆审核系统，等待人工登录并采集页面结构。

只保存页面结构、可见文本、URL 和接口地址；不保存账号、密码或请求体。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / ".browser-profile"
OUTPUT_DIR = BASE_DIR / "inspect-output"
STORAGE_STATE = BASE_DIR / "storage-state.json"
LOGIN_URL = "http://222.80.227.121:30003/personnel-vehicle/#/login"
TIMEOUT_SECONDS = 3600
POLL_INTERVAL = 2
SAVE_DEBOUNCE = 3

OUTPUT_DIR.mkdir(exist_ok=True)
NETWORK_LOG = OUTPUT_DIR / "network-requests.jsonl"


def safe_name(text: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9_-]+", "-", text)
    return text.strip("-")[:80] or "page"


def collect_elements(page) -> list[dict]:
    return page.evaluate(
        """
        () => Array.from(document.querySelectorAll(
          'button, a, [role="button"], input, select, textarea, .el-button, .el-link'
        )).map((el) => {
          const rect = el.getBoundingClientRect();
          const style = getComputedStyle(el);
          return {
            tag: el.tagName.toLowerCase(),
            text: (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' '),
            value: el.value || '',
            placeholder: el.placeholder || '',
            ariaLabel: el.getAttribute('aria-label') || '',
            title: el.getAttribute('title') || '',
            id: el.id || '',
            className: typeof el.className === 'string' ? el.className : '',
            href: el.href || '',
            type: el.getAttribute('type') || '',
            disabled: el.disabled || el.getAttribute('aria-disabled') === 'true',
            visible: rect.width > 0 && rect.height > 0 &&
              style.visibility !== 'hidden' && style.display !== 'none',
            x: Math.round(rect.x),
            y: Math.round(rect.y),
            width: Math.round(rect.width),
            height: Math.round(rect.height)
          };
        }).filter((el) => el.visible || el.text || el.placeholder)
        """
    )


def page_text(page) -> str:
    try:
        return page.evaluate("() => document.body?.innerText || ''")
    except Exception:
        return ""


def page_signature(page, text: str) -> str:
    # 只取前 3000 个字符，避免时间戳、轮询数字等无关变化导致频繁保存。
    raw = f"{page.url}\n{text[:3000]}"
    return hashlib.md5(raw.encode("utf-8", errors="ignore")).hexdigest()


def save_snapshot(page, label: str) -> None:
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{timestamp}-{safe_name(label)}"
    html_path = OUTPUT_DIR / f"{name}.html"
    png_path = OUTPUT_DIR / f"{name}.png"
    elements_path = OUTPUT_DIR / f"{name}-elements.json"

    try:
        html_path.write_text(page.content(), encoding="utf-8")
        page.screenshot(path=str(png_path), full_page=True)
        elements = collect_elements(page)
        elements_path.write_text(
            json.dumps(elements, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as exc:
        print(f"[采集失败] {page.url}: {exc}")
        return

    print(f"[采集] {page.url}")
    print(f"[采集] HTML: {html_path}")
    print(f"[采集] 截图: {png_path}")
    print(f"[采集] 元素: {elements_path}")


def main() -> None:
    PROFILE_DIR.mkdir(exist_ok=True)
    print("正在打开浏览器。请在浏览器中选择“企业级”，手动输入账号、密码和验证码登录。")
    print("登录后请进入“待审核”列表页；脚本会监听所有标签页并在内容变化时自动保存。")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1440, "height": 900},
            args=["--start-maximized"],
        )

        def on_response(response) -> None:
            try:
                if response.request.resource_type not in {"xhr", "fetch"}:
                    return
                record = {
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "method": response.request.method,
                    "status": response.status,
                    "url": response.url,
                }
                with NETWORK_LOG.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
            except Exception:
                pass

        context.on("response", on_response)

        def attach_page(page) -> None:
            page.on("response", on_response)

        for page in context.pages:
            attach_page(page)

        context.on("page", attach_page)

        page = context.pages[0] if context.pages else context.new_page()
        page.goto(LOGIN_URL, wait_until="domcontentloaded")

        last_signatures: dict[int, str] = {}
        last_save_at: dict[int, float] = {}
        login_saved = False
        start = time.time()

        while time.time() - start < TIMEOUT_SECONDS:
            if not context.pages:
                print("[退出] 浏览器已关闭。")
                break

            for index, current_page in enumerate(context.pages):
                try:
                    url = current_page.url
                    text = page_text(current_page)
                    signature = page_signature(current_page, text)
                    now = time.time()

                    changed = last_signatures.get(index) != signature
                    debounced = now - last_save_at.get(index, 0) >= SAVE_DEBOUNCE
                    if changed and debounced:
                        is_login = "/login" in url or "请输入用户名" in text
                        has_audit = "待审核" in text or "审核" in text
                        label = "login" if is_login else ("pending" if has_audit else "page")
                        time.sleep(0.8)
                        save_snapshot(current_page, label)
                        last_signatures[index] = signature
                        last_save_at[index] = now

                        if not is_login and not login_saved:
                            context.storage_state(path=str(STORAGE_STATE))
                            login_saved = True
                            print(f"[登录] 登录状态已保存: {STORAGE_STATE}")
                except Exception as exc:
                    print(f"[轮询跳过] {exc}")

            time.sleep(POLL_INTERVAL)

        try:
            context.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
