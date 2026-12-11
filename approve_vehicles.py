#!/usr/bin/env python3
"""园区车辆预约审核自动化脚本。

默认是安全演练模式：只读取待审核列表并打印，不打开审核详情、不提交。
真正执行必须显式传入 --execute --confirm，建议先 --max 1 试跑一条。
"""

from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime
from pathlib import Path

from app_runtime import data_dir, ensure_chromium
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = data_dir()
PROFILE_DIR = DATA_DIR / ".browser-profile"
LOG_DIR = DATA_DIR / "approval-logs"
SCREENSHOT_DIR = LOG_DIR / "screenshots"
NETWORK_LOG = LOG_DIR / "network-requests.jsonl"
DEFAULT_ORIGIN = "http://222.80.227.121:30003"
DEFAULT_LIST_URL = (
    "http://222.80.227.121:30003/personnel-vehicle/#/auditList?type=0"
)
DEFAULT_LIST_URL_PATTERN = "**/auditList**"
DEFAULT_DETAIL_URL_PATTERN = "**/auditDetail**"

# 页面顶部三个预约类型。列表路由 type=0 表示“待审核”，具体类别由列表内选项卡切换。
APPOINTMENT_TYPES: dict[str, dict] = {
    "危货车辆预约": {
        "tab_index": 1,
        "list_api_part": "/park-back/dangerousCarInfo/pagePkDangerousCarInfo",
        "examine_api_part": "/park-back/dangerousCarInfo/examine",
        "approval_type": "危货车辆预约管理",
        "detail_type": "1",
        "submit_mode": "vehicle",
        "person_labels": ["驾驶员姓名"],
        "company_labels": ["所属运输企业", "装卸企业名称"],
    },
    "非危货车辆预约": {
        "tab_index": 2,
        "list_api_part": "/park-back/carInfo/PagePkCarInfo",
        "examine_api_part": "/park-back/carInfo/examine",
        "approval_type": "非危货车辆预约管理",
        "detail_type": "2",
        "submit_mode": "vehicle",
        "person_labels": ["驾驶员姓名"],
        "company_labels": ["所属单位", "到访单位", "装卸企业名称"],
    },
    "访客预约": {
        "tab_index": 3,
        "list_api_part": "/park-back/personAppointment/listPersonAppointment",
        "examine_api_part": "/park-back/personAppointment/examine",
        "approval_type": "访客预约管理",
        "detail_type": "3",
        "submit_mode": "visitor",
        "person_labels": ["访客姓名"],
        "company_labels": ["到访单位", "到访单位联系人"],
    },
}

# 列表接口返回的 appointmentNo -> 行 id（即审核接口需要的审批 id）。
APPROVAL_MAP: dict[str, str] = {}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="园区车辆/访客待审核记录批量处理")
    parser.add_argument(
        "--appointment-type",
        choices=list(APPOINTMENT_TYPES),
        default="危货车辆预约",
        help="审核列表顶部的预约类型；默认危货车辆预约",
    )
    parser.add_argument("--list-url", default=DEFAULT_LIST_URL, help="待审核列表地址")
    parser.add_argument("--max", type=int, default=1, help="本次最多处理条数，默认 1")
    parser.add_argument("--interval", type=float, default=0.0, help="每条之间的额外等待秒数；默认0，表示等下一条卡片就绪后立即处理")
    parser.add_argument("--result", choices=["通过", "驳回"], default="通过", help="处理结果")
    parser.add_argument("--opinion", default="", help="处理意见；通过时通常可留空")
    parser.add_argument("--plate", default="", help="只处理车牌包含该文本的记录，多个用逗号分隔")
    parser.add_argument("--company", default="", help="只处理企业/单位包含该文本的记录，多个用逗号分隔")
    parser.add_argument("--appointment", default="", help="只处理指定预约编号，多个用逗号分隔")
    parser.add_argument("--execute", action="store_true", help="真正点击提交；不加则只演练")
    parser.add_argument("--confirm", action="store_true", help="确认执行不可逆的审核提交")
    parser.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="无头模式，默认开启；加 --no-headless 可显示浏览器窗口用于排障",
    )
    parser.add_argument(
        "--ui-submit",
        action="store_true",
        help="强制使用浏览器页面点击流程；默认优先调用审核接口，未取得审批ID时回退页面流程",
    )
    parser.add_argument("--timeout", type=int, default=45000, help="页面元素等待超时毫秒")
    parser.add_argument(
        "--form-retry-after",
        type=int,
        default=12000,
        help="详情表单首次未渲染时，多少毫秒后刷新重试；避免前端竞争导致空等45秒",
    )
    args = parser.parse_args()
    args.type_config = APPOINTMENT_TYPES[args.appointment_type]
    args.list_api_part = args.type_config["list_api_part"]
    args.examine_api_part = args.type_config["examine_api_part"]
    args.examine_url = DEFAULT_ORIGIN + args.examine_api_part
    args.detail_type = args.type_config["detail_type"]
    return args


def safe_filename(text: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9_-]+", "_", text.strip())
    return text[:80] or "unknown"


def extract_field(text: str, label: str) -> str:
    match = re.search(rf"{re.escape(label)}[：:]\s*([^\n\r]+)", text)
    return match.group(1).strip() if match else ""


def extract_any_field(text: str, labels: list[str]) -> str:
    for label in labels:
        value = extract_field(text, label)
        if value:
            return value
    return ""


def display_name(item: dict) -> str:
    return item.get("plate") or item.get("person") or "-"


def wait_for_login_or_list(page, timeout_ms: int) -> None:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        if page.locator(".card").count() > 0 or page.locator(".van-list").count() > 0:
            return
        if page.locator("input[placeholder*='用户名']").count() > 0:
            print("[等待登录] 请在浏览器中完成企业级登录和验证码校验……")
        time.sleep(1)
    raise TimeoutError("等待登录或待审核列表超时")


def extract_cards(page, args: argparse.Namespace | None = None) -> list[dict]:
    cards = []
    person_labels = ["驾驶员姓名", "访客姓名"]
    company_labels = ["所属运输企业", "所属单位", "到访单位", "装卸企业名称"]
    visit_labels = ["到访时间", "来访时间"]
    if args is not None:
        person_labels = args.type_config.get("person_labels", person_labels)
        company_labels = args.type_config.get("company_labels", company_labels)
        visit_labels = ["到访时间", "来访时间"]

    count = page.locator(".card").count()
    for index in range(count):
        card = page.locator(".card").nth(index)
        text = card.inner_text()
        cards.append(
            {
                "index": index,
                "appointment": extract_field(text, "预约编号"),
                "plate": extract_field(text, "车牌号码"),
                "person": extract_any_field(text, person_labels),
                "driver": extract_any_field(text, person_labels),
                "company": extract_any_field(text, company_labels),
                "loading_company": extract_field(text, "装卸企业名称"),
                "visit_time": extract_any_field(text, visit_labels),
                "text": text,
            }
        )
    return cards


def scroll_list_once(page) -> None:
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    page.wait_for_timeout(180)


def collect_cards(page, args: argparse.Namespace, max_scrolls: int = 8) -> list[dict]:
    """需要筛选/翻页时使用；无筛选的常规批量处理会直接取第一张卡，避免无谓滚动。"""
    previous_count = -1
    stable_rounds = 0

    for _ in range(max_scrolls):
        cards = extract_cards(page, args)
        body_text = page.locator("body").inner_text()
        if "没有更多了" in body_text:
            break

        if len(cards) == previous_count:
            stable_rounds += 1
            if stable_rounds >= 2:
                break
        else:
            stable_rounds = 0

        previous_count = len(cards)
        scroll_list_once(page)

    return extract_cards(page, args)


def matches_filters(item: dict, args: argparse.Namespace) -> bool:
    def contains_any(value: str, filters: str) -> bool:
        if not filters:
            return True
        return any(keyword.strip() and keyword.strip() in value for keyword in filters.split(","))

    if args.appointment and not contains_any(item["appointment"], args.appointment):
        return False
    if args.plate and not contains_any(display_name(item), args.plate):
        return False
    if args.company and not contains_any(item["company"], args.company):
        return False
    return True


def wait_for_success_toast_gone(page, timeout_ms: int = 3000) -> None:
    """提交后上一条的成功提示仍在时，不立即点下一条，避免列表/路由刷新竞争。"""
    try:
        page.wait_for_function(
            """() => {
                const visible = (el) => {
                    if (!el) return false;
                    const style = getComputedStyle(el);
                    const rect = el.getBoundingClientRect();
                    return style.display !== 'none'
                        && style.visibility !== 'hidden'
                        && rect.width > 0
                        && rect.height > 0;
                };
                return ![...document.querySelectorAll('.van-toast,.van-dialog')].some((el) =>
                    visible(el) && /审核成功|提交成功|操作成功/.test(el.textContent || '')
                );
            }""",
            timeout=timeout_ms,
        )
    except PlaywrightTimeoutError:
        # 提示层异常残留时不无限阻塞；后续点击仍由 Playwright 做可操作性检查。
        pass


def find_next_candidate(
    page,
    args: argparse.Namespace,
    exclude_appointments: set[str] | None = None,
) -> dict | None:
    """优先读取当前已加载卡片；提交后跳过本轮所有已处理编号，等列表刷新出下一条。"""
    exclude_appointments = exclude_appointments or set()
    deadline = time.monotonic() + 8
    scroll_rounds = 0

    if exclude_appointments:
        wait_for_success_toast_gone(page, min(3000, args.timeout))

    while time.monotonic() < deadline:
        cards = extract_cards(page, args)
        candidates = [
            item
            for item in cards
            if matches_filters(item, args)
            and item["appointment"] not in exclude_appointments
        ]
        for item in candidates:
            item["approval_id"] = APPROVAL_MAP.get(item["appointment"], "")
        if candidates:
            return candidates[0]

        body_text = page.locator("body").inner_text()
        if "没有更多了" in body_text:
            break

        # 列表正在刷新时不要立刻滚动；短暂轮询，新卡片出现后立即返回。
        if DEFAULT_LIST_URL_PATTERN in page.url:
            page.wait_for_timeout(120)
        else:
            try:
                page.wait_for_url(DEFAULT_LIST_URL_PATTERN, timeout=500)
            except PlaywrightTimeoutError:
                pass

        scroll_rounds += 1
        if scroll_rounds >= 12:
            scroll_list_once(page)
            scroll_rounds = 0

    return None


def select_appointment_tab(page, args: argparse.Namespace) -> None:
    """审核列表顶部的三个类别是页内选项卡，URL 不携带类别，需要显式切换。"""
    label = args.appointment_type
    active_label = ""
    try:
        active_label = page.locator(".tab.active .label").first.inner_text(timeout=1500).strip()
    except Exception:
        pass

    if active_label == label:
        return

    tab = page.locator(".tab", has_text=label).first
    tab.wait_for(state="visible", timeout=args.timeout)
    try:
        with page.expect_response(
            lambda response: args.list_api_part in response.url,
            timeout=min(args.timeout, 15000),
        ):
            tab.click()
    except PlaywrightTimeoutError:
        tab.click()

    page.wait_for_timeout(250)


def ensure_list_page(page, args: argparse.Namespace, appointment: str = "") -> None:
    already_on_list = DEFAULT_LIST_URL_PATTERN in page.url
    stale_target = (
        appointment
        and page.locator(".card", has_text=appointment).count() > 0
    )

    if not already_on_list or stale_target:
        page.goto(args.list_url, wait_until="domcontentloaded")
        wait_for_login_or_list(page, args.timeout)
    else:
        try:
            page.wait_for_selector(".card", state="visible", timeout=min(args.timeout, 8000))
        except PlaywrightTimeoutError:
            page.goto(args.list_url, wait_until="domcontentloaded")
            wait_for_login_or_list(page, args.timeout)

    select_appointment_tab(page, args)


def save_screenshot(page, appointment: str, stage: str, full_page: bool = False) -> Path:
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOT_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{safe_filename(appointment)}-{stage}.png"
    page.screenshot(path=str(path), full_page=full_page)
    return path


def write_log(record: dict, log_path: Path) -> None:
    with log_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def extract_appointment_ids(payload) -> list[tuple[str, str]]:
    """从列表接口的嵌套 JSON 中提取预约编号和行 id。"""
    found: list[tuple[str, str]] = []

    def walk(value) -> None:
        if isinstance(value, dict):
            appointment = value.get("appointmentNo")
            row_id = value.get("approvalId") or value.get("id")
            if appointment and row_id:
                found.append((str(appointment).strip(), str(row_id).strip()))
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(payload)
    return found


def log_network_response(response, args: argparse.Namespace | None = None) -> None:
    try:
        if response.request.resource_type not in {"xhr", "fetch"}:
            return
        LOG_DIR.mkdir(exist_ok=True)
        record = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "method": response.request.method,
            "status": response.status,
            "url": response.url,
        }
        with NETWORK_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

        list_api_part = args.list_api_part if args is not None else ""
        if list_api_part and list_api_part in response.url and response.status == 200:
            try:
                payload = response.json()
                for appointment, row_id in extract_appointment_ids(payload):
                    APPROVAL_MAP[appointment] = row_id
            except Exception:
                pass
    except Exception:
        pass


def wait_for_detail_form(page, args: argparse.Namespace, appointment: str) -> None:
    first_timeout = min(args.timeout, max(3000, args.form_retry_after))
    try:
        page.wait_for_selector("#van-field-1-input", state="visible", timeout=first_timeout)
    except PlaywrightTimeoutError:
        # 前端路由/列表刷新竞争可能导致数据已返回但表单未渲染；先留现场，再刷新重试。
        save_screenshot(page, appointment, "form-slow", full_page=True)
        page.reload(wait_until="domcontentloaded", timeout=args.timeout)
        page.wait_for_url(DEFAULT_DETAIL_URL_PATTERN, timeout=args.timeout)
        page.wait_for_selector("#van-field-1-input", state="visible", timeout=args.timeout)

    page.wait_for_selector("textarea", state="visible", timeout=5000)


def choose_process_result(page, result: str, timeout_ms: int) -> None:
    picker = page.locator(".van-picker").last

    if not picker.is_visible():
        page.locator(".van-cell", has_text="处理结果").first.click()
        picker.wait_for(state="visible", timeout=5000)

    selected = picker.locator(".van-picker-column__item--selected").first
    try:
        selected_text = selected.inner_text(timeout=1000).strip()
    except PlaywrightTimeoutError:
        selected_text = ""

    if selected_text != result:
        option = picker.locator(".van-picker-column__item", has_text=result).first
        option.click()
        selected.wait_for_function(
            "(element, expected) => element.textContent.trim() === expected",
            arg=result,
            timeout=2000,
        )

    confirm = picker.locator(".van-picker__confirm").first
    confirm.click()

    try:
        picker.wait_for(state="hidden", timeout=3000)
    except PlaywrightTimeoutError:
        # 动画未结束时确认按钮可能仍可点；只在仍可见且可用时补点一次。
        if confirm.is_enabled():
            confirm.click()
        picker.wait_for(state="hidden", timeout=3000)

    try:
        page.wait_for_selector(".van-overlay", state="hidden", timeout=1000)
    except PlaywrightTimeoutError:
        # 选择器动画残留时不直接判失败；提交点击仍会等待元素可操作，超时再进入未知状态处理。
        pass


def click_secondary_confirm(page) -> bool:
    """提交后若出现 Vant 二次确认弹窗，立即点击；没有弹窗时不等待。"""
    dialog = page.locator(".van-dialog:visible, .van-popup:visible").last
    try:
        if dialog.count() == 0 or not dialog.is_visible():
            return False
    except Exception:
        return False

    confirm = dialog.locator(
        "button, .van-button", has_text=re.compile(r"^(确认|确定|提交)$")
    ).last
    if confirm.count() == 0:
        return False

    confirm.click(timeout=3000)
    page.wait_for_timeout(150)
    return True


def submit_via_api(page, item: dict, args: argparse.Namespace, result: dict, log_path: Path) -> dict:
    """直接调用前端同一个审核接口，跳过详情页、选择器和动画等待。"""
    appointment = item["appointment"]
    started_at = time.monotonic()
    token = page.evaluate("() => window.localStorage.getItem('access_token') || ''")
    if not token:
        raise RuntimeError("未读取到登录令牌，请重新登录后再运行")

    finding_audit = "1" if args.result == "通过" else "2"
    if args.type_config.get("submit_mode") == "visitor":
        # 访客预约前端提交的是对象，字段为 checkType/checkReason。
        payload = {
            "id": item["approval_id"],
            "checkType": finding_audit,
            "checkReason": args.opinion,
        }
    else:
        payload = [
            {
                "id": item["approval_id"],
                "findingAudit": finding_audit,
                "reviewComments": args.opinion,
            }
        ]

    try:
        api_result = page.evaluate(
            """async ({url, payload, token}) => {
                const controller = new AbortController();
                const timer = setTimeout(() => controller.abort(), 20000);
                try {
                    const response = await fetch(url, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json;charset=UTF-8',
                            'Authorization': 'Bearer ' + token
                        },
                        body: JSON.stringify(payload),
                        signal: controller.signal
                    });
                    const text = await response.text();
                    let body = null;
                    try { body = JSON.parse(text); } catch (_) {}
                    return {httpStatus: response.status, body, text: text.slice(0, 1000)};
                } finally {
                    clearTimeout(timer);
                }
            }""",
            {"url": args.examine_url, "payload": payload, "token": token},
        )
    except Exception as exc:
        result["status"] = "unknown"
        result["message"] = f"审核接口请求异常，可能已提交但未确认：{exc}"
        result["timings"]["api_submit"] = round(time.monotonic() - started_at, 2)
        write_log(result, log_path)
        print(f"[unknown] {appointment} / {display_name(item)} / {result['message']}")
        return result

    result["timings"]["api_submit"] = round(time.monotonic() - started_at, 2)
    http_status = api_result.get("httpStatus")
    body = api_result.get("body")
    business_code = body.get("code") if isinstance(body, dict) else None
    business_msg = body.get("msg") if isinstance(body, dict) else ""

    if http_status == 200 and str(business_code) == "200":
        result["status"] = "success"
        result["message"] = f"接口提交成功：{business_msg or '审核成功'}"
        APPROVAL_MAP.pop(appointment, None)
    else:
        result["status"] = "failed"
        result["message"] = (
            f"审核接口未成功：HTTP {http_status}，code={business_code}，{business_msg or api_result.get('text', '')}"
        )

    write_log(result, log_path)
    print(
        f"[{result['status']}] {appointment} / {display_name(item)} / "
        f"{result['message']} / 接口耗时 {result['timings']['api_submit']}s"
    )
    return result


def approve_one(page, item: dict, args: argparse.Namespace, log_path: Path) -> dict:
    appointment = item["appointment"]
    started_at = time.monotonic()
    timings: dict[str, float] = {}
    result = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "appointment_type": args.appointment_type,
        "appointment": appointment,
        "plate": display_name(item),
        "company": item["company"],
        "action": "dry-run" if not args.execute else "submit",
        "status": "unknown",
        "message": "",
        "screenshots": [],
        "timings": timings,
    }

    ensure_list_page(page, args, appointment)
    timings["list_ready"] = round(time.monotonic() - started_at, 2)

    card = page.locator(".card", has_text=appointment).first
    try:
        card.wait_for(state="visible", timeout=8000)
    except PlaywrightTimeoutError:
        page.reload(wait_until="domcontentloaded", timeout=args.timeout)
        wait_for_login_or_list(page, args.timeout)
        card.wait_for(state="visible", timeout=args.timeout)

    card.scroll_into_view_if_needed()
    before_shot = save_screenshot(page, appointment, "before")
    result["screenshots"].append(str(before_shot))

    if not args.execute:
        result["status"] = "dry-run"
        result["message"] = "已定位待审核记录；未打开详情、未提交"
        timings["total"] = round(time.monotonic() - started_at, 2)
        write_log(result, log_path)
        print(f"[演练] {appointment} / {display_name(item)} / {item['company']}")
        return result

    if not args.ui_submit and item.get("approval_id"):
        api_result = submit_via_api(page, item, args, result, log_path)
        api_result["timings"]["total"] = round(time.monotonic() - started_at, 2)
        return api_result

    audit_button = card.locator("span").filter(has_text=re.compile(r"^\s*审核\s*$")).first
    audit_button.wait_for(state="visible", timeout=args.timeout)
    audit_button.click()
    page.wait_for_url(DEFAULT_DETAIL_URL_PATTERN, timeout=args.timeout)

    form_started = time.monotonic()
    wait_for_detail_form(page, args, appointment)
    timings["detail_form"] = round(time.monotonic() - form_started, 2)

    picker_started = time.monotonic()
    choose_process_result(page, args.result, args.timeout)
    timings["result_picker"] = round(time.monotonic() - picker_started, 2)

    if args.opinion:
        page.locator("textarea").first.fill(args.opinion)

    submit_button = page.locator("button.next").first
    submit_button.wait_for(state="visible", timeout=args.timeout)
    if not submit_button.is_enabled():
        raise RuntimeError("提交按钮当前不可用，可能存在未完成的必填项或页面仍在加载")
    submit_button.scroll_into_view_if_needed()

    submit_response: dict[str, object] = {"value": None}

    def on_examine_response(response) -> None:
        if args.examine_api_part in response.url:
            submit_response["value"] = response

    page.on("response", on_examine_response)
    submit_started = time.monotonic()
    secondary_clicked = False

    try:
        try:
            submit_button.click(timeout=15000)
        except PlaywrightTimeoutError as exc:
            error_shot = save_screenshot(page, appointment, "submit-timeout", full_page=True)
            result["screenshots"].append(str(error_shot))
            result["status"] = "unknown"
            result["message"] = (
                "提交按钮点击超时；可能已提交但响应未返回，请勿直接重试，先在系统列表核对"
            )
            timings["submit_wait"] = round(time.monotonic() - submit_started, 2)
            timings["total"] = round(time.monotonic() - started_at, 2)
            write_log(result, log_path)
            print(f"[unknown] {appointment} / {display_name(item)} / {result['message']}")
            return result

        # 等提交接口、返回列表或二次确认弹窗；不再无条件固定等待 2.5 秒。
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if not secondary_clicked and click_secondary_confirm(page):
                secondary_clicked = True

            if submit_response["value"] is not None:
                break
            if DEFAULT_LIST_URL_PATTERN in page.url:
                break
            page.wait_for_timeout(100)

        if not secondary_clicked:
            secondary_clicked = click_secondary_confirm(page)

        try:
            page.wait_for_url(DEFAULT_LIST_URL_PATTERN, timeout=3000)
        except PlaywrightTimeoutError:
            pass

        timings["submit_wait"] = round(time.monotonic() - submit_started, 2)
        after_shot = save_screenshot(page, appointment, "after")
        result["screenshots"].append(str(after_shot))

        body_text = page.locator("body").inner_text()
        error_keywords = ["失败", "错误", "不能为空", "请选择", "异常"]
        hit_error = next((word for word in error_keywords if word in body_text), "")
        returned_to_list = DEFAULT_LIST_URL_PATTERN in page.url
        success_toast = any(word in body_text for word in ["成功", "提交成功", "审核成功"])
        response = submit_response["value"]
        http_status = response.status if response is not None else None
        business_code = None
        business_msg = ""
        if response is not None:
            try:
                response_body = response.json()
                if isinstance(response_body, dict):
                    business_code = response_body.get("code")
                    business_msg = str(response_body.get("msg") or "")
            except Exception:
                pass

        if http_status is not None and http_status >= 400:
            result["status"] = "failed"
            result["message"] = f"提交接口返回 HTTP {http_status}"
        elif business_code is not None and str(business_code) != "200":
            result["status"] = "failed"
            result["message"] = f"提交接口返回业务错误：{business_msg or business_code}"
        elif hit_error and not success_toast and not returned_to_list:
            result["status"] = "failed"
            result["message"] = f"页面提示可能存在问题：{hit_error}"
        elif returned_to_list or success_toast or secondary_clicked or http_status == 200:
            result["status"] = "success"
            result["message"] = "已提交；请结合截图和系统列表复核"
        else:
            result["status"] = "unknown"
            result["message"] = "未确认返回列表或成功提示，请人工核对截图"

        # 不在此处固定等待旧卡片消失；下一轮会跳过刚处理的编号，并等待新卡片就绪。
    finally:
        try:
            page.remove_listener("response", on_examine_response)
        except Exception:
            pass

    timings["total"] = round(time.monotonic() - started_at, 2)
    write_log(result, log_path)
    print(
        f"[{result['status']}] {appointment} / {display_name(item)} / "
        f"{result['message']} / 耗时 {timings['total']}s"
    )
    return result


def main() -> None:
    args = parse_args()
    if args.execute and not args.confirm:
        raise SystemExit("真正提交必须同时传入 --execute --confirm。建议先执行不带 --execute 的演练。")

    # 页面上“处理意见”为必填项；未显式指定时，通过默认填写“同意”。
    if args.result == "通过" and not args.opinion.strip():
        args.opinion = "同意"

    LOG_DIR.mkdir(exist_ok=True)
    log_path = LOG_DIR / f"approval-{datetime.now():%Y%m%d-%H%M%S}.jsonl"

    PROFILE_DIR.mkdir(exist_ok=True)
    ensure_chromium()
    APPROVAL_MAP.clear()
    print(f"[模式] {'真实提交' if args.execute else '安全演练'}；类型：{args.appointment_type}；最多处理 {args.max} 条")
    print(f"[日志] {log_path}")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=args.headless,
            viewport={"width": 1440, "height": 900},
            args=["--start-maximized"],
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.on("dialog", lambda dialog: dialog.accept())
        page.on("response", lambda response: log_network_response(response, args))

        page.goto(args.list_url, wait_until="domcontentloaded")
        wait_for_login_or_list(page, args.timeout)
        select_appointment_tab(page, args)

        processed = 0
        processed_appointments: set[str] = set()
        while processed < args.max:
            item = find_next_candidate(
                page,
                args,
                exclude_appointments=processed_appointments,
            )
            if not item:
                print("[完成] 当前没有符合条件的待审核记录。")
                break

            try:
                result = approve_one(page, item, args, log_path)
            except Exception as exc:
                error_shot = save_screenshot(page, item["appointment"], "error", full_page=True)
                result = {
                    "time": datetime.now().isoformat(timespec="seconds"),
                    "appointment_type": args.appointment_type,
                    "appointment": item["appointment"],
                    "plate": display_name(item),
                    "company": item["company"],
                    "action": "submit" if args.execute else "dry-run",
                    "status": "failed",
                    "message": f"脚本异常：{exc}",
                    "screenshots": [str(error_shot)],
                    "timings": {},
                }
                write_log(result, log_path)
                print(f"[failed] {item['appointment']} / {display_name(item)} / {exc}")

            processed += 1
            if result.get("status") == "success":
                processed_appointments.add(item["appointment"])

            # 提交结果不明确或失败时停止，避免重复提交或连续误操作。
            if args.execute and result.get("status") in {"failed", "unknown"}:
                print("[停止] 存在失败或状态不明确的记录，已停止后续批量处理；请查看日志和截图。")
                break

            if args.execute and processed < args.max and args.interval > 0:
                time.sleep(args.interval)
            elif not args.execute:
                # 演练模式只展示第一条，避免无意义地反复滚动。
                break

        try:
            context.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
