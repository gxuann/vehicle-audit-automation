#!/usr/bin/env python3
"""打开第一条待审核记录的审核弹窗，只采集结构，不点击同意或提交。"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / ".browser-profile"
OUTPUT_DIR = BASE_DIR / "inspect-output"
AUDIT_URL = "http://222.80.227.121:30003/personnel-vehicle/#/auditList?type=0"
WAIT_SECONDS = 600

OUTPUT_DIR.mkdir(exist_ok=True)


def safe_name(text: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9_-]+", "-", text)
    return text.strip("-")[:80] or "page"


def collect_visible_text_elements(page) -> list[dict]:
    return page.evaluate(
        """
        () => {
          const nodes = document.querySelectorAll(
            'button,a,[role="button"],input,select,textarea,.van-button,.van-popup,.van-dialog,span,div,p,label,li'
          );
          const result = [];
          const seen = new Set();
          for (const el of nodes) {
            const rect = el.getBoundingClientRect();
            const style = getComputedStyle(el);
            if (rect.width <= 0 || rect.height <= 0 ||
                style.visibility === 'hidden' || style.display === 'none') continue;

            const directText = Array.from(el.childNodes)
              .filter(n => n.nodeType === Node.TEXT_NODE)
              .map(n => n.textContent.trim())
              .join(' ')
              .replace(/\\s+/g, ' ');
            const fullText = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
            const text = directText || fullText;
            if (!text || text.length > 120) continue;

            const key = [
              el.tagName, text, el.className, Math.round(rect.x), Math.round(rect.y)
            ].join('|');
            if (seen.has(key)) continue;
            seen.add(key);

            result.push({
              tag: el.tagName.toLowerCase(),
              text,
              fullText: fullText.slice(0, 300),
              placeholder: el.placeholder || '',
              ariaLabel: el.getAttribute('aria-label') || '',
              className: typeof el.className === 'string' ? el.className : '',
              id: el.id || '',
              disabled: el.disabled || el.getAttribute('aria-disabled') === 'true',
              x: Math.round(rect.x),
              y: Math.round(rect.y),
              width: Math.round(rect.width),
              height: Math.round(rect.height)
            });
          }
          return result;
        }
        """
    )


def save(page, label: str) -> None:
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{timestamp}-{safe_name(label)}"
    html_path = OUTPUT_DIR / f"{name}.html"
    png_path = OUTPUT_DIR / f"{name}.png"
    elements_path = OUTPUT_DIR / f"{name}-elements.json"
    text_path = OUTPUT_DIR / f"{name}-text.txt"

    html_path.write_text(page.content(), encoding="utf-8")
    page.screenshot(path=str(png_path), full_page=True)
    elements = collect_visible_text_elements(page)
    elements_path.write_text(json.dumps(elements, ensure_ascii=False, indent=2), encoding="utf-8")
    text_path.write_text(page.locator("body").inner_text(), encoding="utf-8")

    print(f"[采集] URL: {page.url}")
    print(f"[采集] HTML: {html_path}")
    print(f"[采集] 截图: {png_path}")
    print(f"[采集] 元素: {elements_path}")
    print(f"[采集] 文本: {text_path}")


def main() -> None:
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=False,
            viewport={"width": 1440, "height": 900},
            args=["--start-maximized"],
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(AUDIT_URL, wait_until="domcontentloaded")

        start = time.time()
        while time.time() - start < WAIT_SECONDS:
            if page.locator(".card").count() > 0:
                break
            if "/login" in page.url:
                print("请在浏览器中完成登录，脚本等待审核列表出现……")
            time.sleep(2)
        else:
            raise RuntimeError("等待审核列表超时")

        page.wait_for_selector(".card", state="visible", timeout=10000)
        first_card = page.locator(".card").first
        appointment = first_card.locator(".title .left").inner_text().strip()
        print(f"[当前记录] {appointment}")

        audit_button = first_card.locator(".text3 .right span", has_text="审核").first
        audit_button.scroll_into_view_if_needed()
        audit_button.click()

        page.wait_for_timeout(2500)
        save(page, "audit-modal")

        print("[完成] 已打开审核弹窗并保存结构。脚本不会点击同意或提交。")
        print("浏览器保持打开；确认采集完成后可关闭，或由我停止任务。")

        # 保持浏览器和登录状态，直到用户关闭或任务被停止。
        while context.pages:
            time.sleep(2)

        try:
            context.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
