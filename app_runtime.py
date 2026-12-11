#!/usr/bin/env python3
"""打包后的运行时路径、旧登录态迁移和 Chromium 检查。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

APP_NAME = "车辆审核助手"
LEGACY_PROJECT_DIR = Path.home() / "Desktop" / "vehicle-audit-automation"
BROWSER_DIR_NAMES = ("chromium-", "chromium_headless_shell-")


def configure_stdio_encoding() -> None:
    """Windows 打包环境默认可能是 cp1252，统一改成 UTF-8，避免中文日志/帮助报错。"""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


configure_stdio_encoding()


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def default_browser_cache() -> Path:
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base / "ms-playwright"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def resource_dir() -> Path | None:
    """PyInstaller onedir 产物的只读资源目录，Windows 下通常是 _internal。"""
    if not is_frozen():
        return None
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(sys.executable).resolve().parent / "_internal"


def bundled_browser_dir() -> Path | None:
    """随安装包分发的 Chromium 目录；存在浏览器版本目录时才启用。"""
    root = resource_dir()
    if root is None:
        return None
    candidate = root / "ms-playwright"
    if not candidate.is_dir():
        return None
    has_browser = any(
        path.is_dir() and path.name.startswith(BROWSER_DIR_NAMES)
        for path in candidate.iterdir()
    )
    return candidate if has_browser else None


_BUNDLED_BROWSER_DIR = bundled_browser_dir()
if _BUNDLED_BROWSER_DIR is not None:
    # 优先使用安装包内置 Chromium，避免依赖目标电脑是否安装过 Playwright。
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_BUNDLED_BROWSER_DIR)
elif is_frozen():
    # 没有内置浏览器时，使用当前用户可写缓存，也允许首次运行自动下载。
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(default_browser_cache()))


def data_dir() -> Path:
    """开发时使用项目目录；打包后使用各系统的用户数据目录。"""
    env_dir = os.environ.get("VEHICLE_AUDIT_DATA_DIR")
    if env_dir:
        return Path(env_dir)
    if is_frozen():
        if sys.platform == "win32":
            app_data = os.environ.get("APPDATA")
            base = Path(app_data) if app_data else Path.home() / "AppData" / "Roaming"
            return base / APP_NAME
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / APP_NAME
        return Path.home() / ".local" / "share" / APP_NAME
    return Path(__file__).resolve().parent


def migrate_legacy_login_state() -> None:
    """首次运行独立 App 时，复用桌面项目里已经登录好的浏览器配置。"""
    if not is_frozen():
        return

    target = data_dir()
    profile_target = target / ".browser-profile"
    storage_target = target / "storage-state.json"
    legacy_profile = LEGACY_PROJECT_DIR / ".browser-profile"
    legacy_storage = LEGACY_PROJECT_DIR / "storage-state.json"

    try:
        target.mkdir(parents=True, exist_ok=True)
        if legacy_profile.exists() and not profile_target.exists():
            shutil.copytree(legacy_profile, profile_target)
        if legacy_storage.exists() and not storage_target.exists():
            shutil.copy2(legacy_storage, storage_target)
    except Exception:
        # 迁移失败不应阻止应用启动；用户仍可手动登录。
        pass


def ensure_chromium() -> None:
    """若当前机器缺少 Playwright Chromium，尝试用内置驱动安装。"""
    bundled = bundled_browser_dir()
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            executable = Path(playwright.chromium.executable_path)
        if executable.exists():
            return
    except Exception:
        pass

    # 内置目录不可写或浏览器不完整时，回退到当前用户缓存目录。
    if bundled is not None:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(default_browser_cache())

    try:
        from playwright._impl._driver import compute_driver_executable

        driver = compute_driver_executable()
        if isinstance(driver, tuple):
            command = [*driver, "install", "chromium"]
        else:
            command = [str(driver), "install", "chromium"]
        subprocess.run(command, check=True)
    except Exception as exc:
        raise RuntimeError(
            "Chromium 运行环境缺失且自动安装失败，请联网后重试，或先在原项目执行 "
            "python -m playwright install chromium。"
        ) from exc
