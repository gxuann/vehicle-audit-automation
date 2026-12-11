#!/usr/bin/env python3
"""车辆审核助手图形界面：把登录、演练、试跑、批量提交和日志查看集中到一个窗口。"""

from __future__ import annotations

import importlib
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from app_runtime import data_dir, migrate_legacy_login_state

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = data_dir()
VENV_DIR = BASE_DIR / ".venv"
PYTHON = VENV_DIR / "bin" / "python"
REQUIREMENTS = BASE_DIR / "requirements.txt"
LOG_DIR = DATA_DIR / "approval-logs"
GUI_LOG = LOG_DIR / "gui-output.log"
APPROVE_SCRIPT = BASE_DIR / "approve_vehicles.py"
LOGIN_SCRIPT = BASE_DIR / "login_and_inspect.py"
LOGIN_ONLY_SCRIPT = BASE_DIR / "login_only.py"


class AuditApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("车辆审核助手")
        self.root.geometry("940x740")
        self.root.minsize(860, 660)

        self.output_queue: queue.Queue[str] = queue.Queue()
        self.process: subprocess.Popen | None = None
        self.running = False
        self.stop_requested = False

        self.appointment_type = tk.StringVar(value="危货车辆预约")
        self.max_count = tk.StringVar(value="1")
        self.interval = tk.StringVar(value="0")
        self.result = tk.StringVar(value="通过")
        self.opinion = tk.StringVar(value="同意")
        self.plate = tk.StringVar(value="")
        self.company = tk.StringVar(value="")
        self.appointment = tk.StringVar(value="")
        self.show_browser = tk.BooleanVar(value=False)

        self._build_ui()
        self.root.after(100, self._drain_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)

        title = ttk.Label(
            outer,
            text="车辆审核助手",
            font=("PingFang SC", 20, "bold"),
        )
        title.pack(anchor=tk.W, pady=(0, 12))
        form = ttk.LabelFrame(outer, text="审核条件", padding=12)
        form.pack(fill=tk.X)

        row = 0
        ttk.Label(form, text="预约类型").grid(row=row, column=0, sticky=tk.W, padx=4, pady=5)
        ttk.Combobox(
            form,
            textvariable=self.appointment_type,
            values=["危货车辆预约", "非危货车辆预约", "访客预约"],
            state="readonly",
            width=18,
        ).grid(row=row, column=1, sticky=tk.W, padx=4, pady=5)

        ttk.Label(form, text="处理结果").grid(row=row, column=2, sticky=tk.W, padx=(18, 4), pady=5)
        ttk.Combobox(
            form,
            textvariable=self.result,
            values=["通过", "驳回"],
            state="readonly",
            width=12,
        ).grid(row=row, column=3, sticky=tk.W, padx=4, pady=5)

        row += 1
        ttk.Label(form, text="最多处理条数").grid(row=row, column=0, sticky=tk.W, padx=4, pady=5)
        ttk.Entry(form, textvariable=self.max_count, width=10).grid(row=row, column=1, sticky=tk.W, padx=4)

        ttk.Label(form, text="间隔秒数（0=连续）").grid(row=row, column=2, sticky=tk.W, padx=(18, 4), pady=5)
        ttk.Entry(form, textvariable=self.interval, width=10).grid(row=row, column=3, sticky=tk.W, padx=4)

        row += 1
        ttk.Label(form, text="处理意见（可空）").grid(row=row, column=0, sticky=tk.W, padx=4, pady=5)
        ttk.Entry(form, textvariable=self.opinion, width=42).grid(
            row=row, column=1, columnspan=5, sticky=tk.EW, padx=4
        )

        row += 1
        ttk.Label(form, text="车牌筛选").grid(row=row, column=0, sticky=tk.W, padx=4, pady=5)
        ttk.Entry(form, textvariable=self.plate, width=24).grid(row=row, column=1, sticky=tk.W, padx=4)
        ttk.Label(form, text="多个用英文逗号分隔").grid(row=row, column=2, columnspan=2, sticky=tk.W)

        row += 1
        ttk.Label(form, text="企业/单位筛选").grid(row=row, column=0, sticky=tk.W, padx=4, pady=5)
        ttk.Entry(form, textvariable=self.company, width=24).grid(row=row, column=1, sticky=tk.W, padx=4)
        ttk.Label(form, text="多个用英文逗号分隔").grid(row=row, column=2, columnspan=2, sticky=tk.W)

        row += 1
        ttk.Label(form, text="预约编号").grid(row=row, column=0, sticky=tk.W, padx=4, pady=5)
        ttk.Entry(form, textvariable=self.appointment, width=24).grid(row=row, column=1, sticky=tk.W, padx=4)
        ttk.Label(form, text="多个用英文逗号分隔").grid(row=row, column=2, columnspan=2, sticky=tk.W)

        row += 1
        ttk.Checkbutton(
            form,
            text="显示浏览器窗口（默认无头运行；仅排障时勾选）",
            variable=self.show_browser,
        ).grid(row=row, column=1, columnspan=5, sticky=tk.W, pady=(4, 0))

        form.columnconfigure(1, weight=1)

        actions = ttk.Frame(outer)
        actions.pack(fill=tk.X, pady=12)

        self.btn_setup = ttk.Button(actions, text="1. 登录/检查环境", command=self.setup_and_login)
        self.btn_dry = ttk.Button(actions, text="2. 演练（不提交）", command=self.dry_run)
        self.btn_one = ttk.Button(actions, text="3. 试跑 1 条", command=self.trial_one)
        self.btn_batch = ttk.Button(actions, text="4. 批量提交", command=self.batch_submit)
        self.btn_logs = ttk.Button(actions, text="5. 打开日志文件夹", command=self.open_logs)
        self.btn_stop = ttk.Button(actions, text="停止任务", command=self.stop_current, state=tk.DISABLED)

        for button in (
            self.btn_setup,
            self.btn_dry,
            self.btn_one,
            self.btn_batch,
            self.btn_logs,
            self.btn_stop,
        ):
            button.pack(side=tk.LEFT, padx=(0, 8))

        output_frame = ttk.LabelFrame(outer, text="运行输出", padding=8)
        output_frame.pack(fill=tk.BOTH, expand=True)

        self.output = tk.Text(output_frame, wrap=tk.WORD, height=18, font=("Menlo", 11))
        scrollbar = ttk.Scrollbar(output_frame, orient=tk.VERTICAL, command=self.output.yview)
        self.output.configure(yscrollcommand=scrollbar.set)
        self.output.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.status = tk.StringVar(value="就绪")
        ttk.Label(outer, textvariable=self.status, foreground="#555555").pack(anchor=tk.W, pady=(8, 0))

    def append(self, text: str) -> None:
        self.output.insert(tk.END, text)
        self.output.see(tk.END)

    def _drain_queue(self) -> None:
        try:
            while True:
                self.append(self.output_queue.get_nowait())
        except queue.Empty:
            pass
        self.root.after(100, self._drain_queue)

    def set_running(self, running: bool, status: str) -> None:
        self.running = running
        self.status.set(status)
        state = tk.DISABLED if running else tk.NORMAL
        for button in (self.btn_setup, self.btn_dry, self.btn_one, self.btn_batch, self.btn_logs):
            button.configure(state=state)
        self.btn_stop.configure(state=tk.NORMAL if running else tk.DISABLED)

    def _run_worker(self, commands: list[list[str]], done_message: str) -> None:
        def worker() -> None:
            LOG_DIR.mkdir(exist_ok=True)
            try:
                with GUI_LOG.open("a", encoding="utf-8") as log_file:
                    for command in commands:
                        header = f"\n$ {' '.join(command)}\n"
                        self.output_queue.put(header)
                        log_file.write(header)
                        log_file.flush()

                        worker_env = os.environ.copy()
                        worker_env["VEHICLE_AUDIT_DATA_DIR"] = str(DATA_DIR)
                        worker_env["PYTHONIOENCODING"] = "utf-8"
                        worker_env["PYTHONUTF8"] = "1"
                        self.process = subprocess.Popen(
                            command,
                            cwd=BASE_DIR,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            bufsize=1,
                            env=worker_env,
                        )
                        assert self.process.stdout is not None
                        for line in self.process.stdout:
                            self.output_queue.put(line)
                            log_file.write(line)
                            log_file.flush()

                        code = self.process.wait()
                        if code != 0 and not self.stop_requested:
                            raise RuntimeError(f"命令退出码：{code}")

                if self.stop_requested:
                    self.output_queue.put("\n[已停止] 当前任务已终止。\n")
                else:
                    self.output_queue.put(f"\n[完成] {done_message}\n")
            except Exception as exc:
                self.output_queue.put(f"\n[错误] {exc}\n")
            finally:
                self.process = None
                self.stop_requested = False
                self.root.after(0, lambda: self.set_running(False, "就绪"))

        threading.Thread(target=worker, daemon=True).start()

    def setup_and_login(self) -> None:
        if self.running:
            return

        commands: list[list[str]] = []
        if getattr(sys, "frozen", False):
            commands.append([sys.executable, "--login-worker"])
        else:
            if not PYTHON.exists():
                commands.append([sys.executable, "-m", "venv", str(VENV_DIR)])
                commands.append([str(PYTHON), "-m", "pip", "install", "--upgrade", "pip"])
                commands.append([str(PYTHON), "-m", "pip", "install", "-r", str(REQUIREMENTS)])
                commands.append([str(PYTHON), "-m", "playwright", "install", "chromium"])
            else:
                check = subprocess.run(
                    [str(PYTHON), "-c", "import playwright"],
                    cwd=BASE_DIR,
                    capture_output=True,
                    text=True,
                )
                if check.returncode != 0:
                    commands.append([str(PYTHON), "-m", "pip", "install", "-r", str(REQUIREMENTS)])
                    commands.append([str(PYTHON), "-m", "playwright", "install", "chromium"])

            commands.append([str(PYTHON), str(LOGIN_ONLY_SCRIPT)])
        self.set_running(True, "请在弹出的浏览器中完成登录；成功后会自动保存并关闭。")
        self._run_worker(commands, "登录状态已保存，可以开始演练。")

    def _approve_commands(self, execute: bool, max_count: int) -> list[str]:
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--approve-worker"]
        else:
            command = [str(PYTHON), str(APPROVE_SCRIPT)]
        command.extend([
            "--appointment-type",
            self.appointment_type.get(),
            "--max",
            str(max_count),
            "--interval",
            self.interval.get().strip() or "0",
            "--result",
            self.result.get(),
        ])
        if self.opinion.get().strip():
            command.extend(["--opinion", self.opinion.get().strip()])
        if self.plate.get().strip():
            command.extend(["--plate", self.plate.get().strip()])
        if self.company.get().strip():
            command.extend(["--company", self.company.get().strip()])
        if self.appointment.get().strip():
            command.extend(["--appointment", self.appointment.get().strip()])
        if self.show_browser.get():
            command.append("--no-headless")
        else:
            command.append("--headless")
        if execute:
            command.extend(["--execute", "--confirm"])
        return command

    def dry_run(self) -> None:
        if self.running:
            return
        try:
            max_count = int(self.max_count.get())
            if max_count < 1:
                raise ValueError
        except ValueError:
            messagebox.showwarning("参数错误", "最多处理条数必须是正整数。")
            return

        self.set_running(True, "正在演练读取列表，不会提交……")
        self._run_worker([self._approve_commands(False, max_count)], "演练结束。")

    def trial_one(self) -> None:
        if self.running:
            return
        if not messagebox.askyesno(
            "确认试跑",
            "将真实提交 1 条审核记录。\n\n建议先完成演练，并确认当前筛选条件正确。\n\n是否继续？",
        ):
            return
        self.set_running(True, "正在试跑 1 条并提交……")
        self._run_worker([self._approve_commands(True, 1)], "试跑结束，请查看输出和截图。")

    def batch_submit(self) -> None:
        if self.running:
            return
        try:
            max_count = int(self.max_count.get())
            if max_count < 1:
                raise ValueError
        except ValueError:
            messagebox.showwarning("参数错误", "最多处理条数必须是正整数。")
            return

        filters = []
        if self.plate.get().strip():
            filters.append(f"车牌：{self.plate.get().strip()}")
        if self.company.get().strip():
            filters.append(f"企业：{self.company.get().strip()}")
        if self.appointment.get().strip():
            filters.append(f"预约编号：{self.appointment.get().strip()}")
        filter_text = "\n".join(filters) if filters else "不限制筛选条件"

        if not messagebox.askyesno(
            "确认批量提交",
            f"将在“{self.appointment_type.get()}”中真实提交最多 {max_count} 条记录，"
            f"处理结果为“{self.result.get()}”。\n"
            f"{filter_text}\n\n提交后通常不可撤销，是否继续？",
            icon="warning",
        ):
            return

        self.set_running(True, f"正在批量提交，最多 {max_count} 条……")
        self._run_worker([self._approve_commands(True, max_count)], "批量处理结束，请核对日志。")

    def stop_current(self) -> None:
        if not self.process or self.process.poll() is not None:
            return
        if not messagebox.askyesno("停止任务", "确定终止当前自动化任务吗？未提交的页面操作不会保存。"):
            return
        self.stop_requested = True
        self.append("\n[停止] 正在终止当前任务……\n")
        try:
            self.process.terminate()
        except Exception:
            pass

    def open_logs(self) -> None:
        LOG_DIR.mkdir(exist_ok=True)
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(LOG_DIR)])
        elif sys.platform.startswith("win"):
            os.startfile(str(LOG_DIR))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(LOG_DIR)])

    def _on_close(self) -> None:
        if self.process and self.process.poll() is None:
            if not messagebox.askyesno("确认退出", "自动化任务仍在运行，退出会终止当前进程。是否退出？"):
                return
            self.stop_requested = True
            self.process.terminate()
        self.root.destroy()


def run_worker(module_name: str, worker_args: list[str]) -> int:
    sys.argv = [module_name, *worker_args]
    module = importlib.import_module(module_name)
    return int(module.main() or 0)


def main() -> None:
    root = tk.Tk()
    AuditApp(root)
    root.mainloop()


if __name__ == "__main__":
    migrate_legacy_login_state()

    if "--approve-worker" in sys.argv:
        index = sys.argv.index("--approve-worker")
        raise SystemExit(run_worker("approve_vehicles", sys.argv[index + 1 :]))

    if "--login-worker" in sys.argv:
        index = sys.argv.index("--login-worker")
        raise SystemExit(run_worker("login_only", sys.argv[index + 1 :]))

    main()
