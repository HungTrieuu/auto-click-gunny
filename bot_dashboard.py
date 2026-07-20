#!/usr/bin/env python3
"""Tkinter dashboard wrapper for the automation runtime."""

from __future__ import annotations

import logging
import threading
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from bot_state_machine import BotCallbacks
from main_bot import BotRuntime, OCRRegionConfig, RuntimeConfig
from screen_capture_debug import setup_logging


DEFAULT_RUNTIME_CONFIG = RuntimeConfig(
    wind_region=OCRRegionConfig(name="wind", x=100, y=200, width=120, height=50),
    power_region=OCRRegionConfig(name="power", x=250, y=200, width=120, height=50),
    player_x=120.0,
    player_y=340.0,
    target_x=510.0,
    target_y=280.0,
    base_angle_deg=0.0,
    angle_seconds_per_degree=0.02,
    power_key="space",
    power_seconds_per_unit=0.01,
    ocr_languages=("en",),
)


class TkLogHandler(logging.Handler):
    def __init__(self, dashboard: "BotDashboard") -> None:
        super().__init__(level=logging.DEBUG)
        self.dashboard = dashboard
        self.setFormatter(logging.Formatter("[DEBUG] %(message)s"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
            self.dashboard.schedule_log_append(message)
        except Exception:
            return


class BotDashboard:
    def __init__(self, runtime_config: RuntimeConfig) -> None:
        setup_logging()
        self.root = tk.Tk()
        self.root.title("Automation Dashboard")
        self.root.geometry("920x620")
        self.root.minsize(800, 560)
        self.root.configure(bg="#0f172a")

        self.runtime_config = runtime_config
        self.runtime: BotRuntime | None = None
        self.shutdown_started = False

        self.status_var = tk.StringVar(value="Ready")
        self.wind_var = tk.StringVar(value="--")
        self.power_var = tk.StringVar(value="--")
        self.angle_var = tk.StringVar(value="--")

        self._build_styles()
        self._build_layout()
        self._install_log_handler()
        self._bind_events()

    def _build_styles(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Panel.TFrame", background="#111827")
        style.configure("Card.TFrame", background="#1f2937")
        style.configure("Header.TLabel", background="#111827", foreground="#e5e7eb", font=("Segoe UI", 20, "bold"))
        style.configure("LabelTitle.TLabel", background="#1f2937", foreground="#93c5fd", font=("Segoe UI", 10, "bold"))
        style.configure("Value.TLabel", background="#1f2937", foreground="#f8fafc", font=("Segoe UI", 22, "bold"))
        style.configure("StatusValue.TLabel", background="#1f2937", foreground="#34d399", font=("Segoe UI", 22, "bold"))
        style.configure("Section.TLabel", background="#111827", foreground="#cbd5e1", font=("Segoe UI", 12, "bold"))
        style.configure("Start.TButton", font=("Segoe UI", 12, "bold"))
        style.configure("Stop.TButton", font=("Segoe UI", 12, "bold"))
        style.map(
            "Start.TButton",
            foreground=[("!disabled", "#f8fafc")],
            background=[("!disabled", "#15803d"), ("active", "#166534")],
        )
        style.map(
            "Stop.TButton",
            foreground=[("!disabled", "#f8fafc")],
            background=[("!disabled", "#b91c1c"), ("active", "#991b1b")],
        )

    def _build_layout(self) -> None:
        container = ttk.Frame(self.root, style="Panel.TFrame", padding=20)
        container.pack(fill="both", expand=True)
        container.columnconfigure(0, weight=1)
        container.rowconfigure(2, weight=1)

        header = ttk.Label(container, text="Bot Control Dashboard", style="Header.TLabel")
        header.grid(row=0, column=0, sticky="w")

        top = ttk.Frame(container, style="Panel.TFrame")
        top.grid(row=1, column=0, sticky="ew", pady=(18, 18))
        for index in range(4):
            top.columnconfigure(index, weight=1)

        self._build_stat_card(top, 0, "Status", self.status_var, "StatusValue.TLabel")
        self._build_stat_card(top, 1, "Wind", self.wind_var, "Value.TLabel")
        self._build_stat_card(top, 2, "Power", self.power_var, "Value.TLabel")
        self._build_stat_card(top, 3, "Angle", self.angle_var, "Value.TLabel")

        middle = ttk.Frame(container, style="Panel.TFrame")
        middle.grid(row=2, column=0, sticky="nsew")
        middle.columnconfigure(0, weight=1)
        middle.rowconfigure(1, weight=1)

        controls = ttk.Frame(middle, style="Panel.TFrame")
        controls.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        ttk.Label(controls, text="Controls", style="Section.TLabel").pack(anchor="w", pady=(0, 8))

        button_row = ttk.Frame(controls, style="Panel.TFrame")
        button_row.pack(anchor="w")
        self.start_button = ttk.Button(button_row, text="START", style="Start.TButton", command=self.start_bot)
        self.start_button.pack(side="left", padx=(0, 10), ipadx=24, ipady=10)
        self.stop_button = ttk.Button(button_row, text="STOP", style="Stop.TButton", command=self.stop_bot)
        self.stop_button.pack(side="left", ipadx=24, ipady=10)

        ttk.Label(middle, text="System Log", style="Section.TLabel").grid(row=1, column=0, sticky="w", pady=(0, 8))
        self.log_area = ScrolledText(
            middle,
            wrap="word",
            height=18,
            bg="#020617",
            fg="#e2e8f0",
            insertbackground="#e2e8f0",
            relief="flat",
            borderwidth=0,
            font=("Consolas", 10),
        )
        self.log_area.grid(row=2, column=0, sticky="nsew")
        self.log_area.configure(state="disabled")

    def _build_stat_card(self, parent: ttk.Frame, column: int, title: str, variable: tk.StringVar, value_style: str) -> None:
        card = ttk.Frame(parent, style="Card.TFrame", padding=18)
        card.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 10, 0))
        ttk.Label(card, text=title, style="LabelTitle.TLabel").pack(anchor="w")
        ttk.Label(card, textvariable=variable, style=value_style).pack(anchor="w", pady=(10, 0))

    def _install_log_handler(self) -> None:
        self.log_handler = TkLogHandler(self)
        logging.getLogger().addHandler(self.log_handler)

    def _bind_events(self) -> None:
        self.root.bind("<Escape>", self._on_escape)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def build_callbacks(self) -> BotCallbacks:
        return BotCallbacks(
            on_status=lambda status: self.root.after(0, self._set_status, status),
            on_stat=lambda name, value: self.root.after(0, self._set_stat, name, value),
            on_log=None,
        )

    def schedule_log_append(self, message: str) -> None:
        self.root.after(0, self._append_log, message)

    def _set_status(self, status: str) -> None:
        self.status_var.set(status)

    def _set_stat(self, name: str, value: str) -> None:
        normalized = name.strip().lower()
        if normalized == "wind":
            self.wind_var.set(value)
        elif normalized == "power":
            self.power_var.set(value)
        elif normalized == "angle":
            self.angle_var.set(value)

    def _append_log(self, message: str) -> None:
        self.log_area.configure(state="normal")
        self.log_area.insert("end", f"{message}\n")
        self.log_area.see("end")
        self.log_area.configure(state="disabled")

    def start_bot(self) -> None:
        threading.Thread(target=self._start_bot_worker, name="dashboard-start", daemon=True).start()

    def _start_bot_worker(self) -> None:
        try:
            if self.runtime is not None and self.runtime.is_running():
                self.root.after(0, self._append_log, "[DEBUG] Start requested while bot is already running")
                return

            self.root.after(0, self._set_status, "Running")
            self.root.after(0, self._append_log, "[DEBUG] Starting bot runtime from dashboard")
            self.runtime = BotRuntime(self.runtime_config, callbacks=self.build_callbacks())
            started = self.runtime.start()
            if not started:
                self.root.after(0, self._set_status, "Stopped")
                self.root.after(0, self._append_log, "[DEBUG] Failed to start bot runtime")
        except Exception as exc:
            self.root.after(0, self._set_status, "Stopped")
            self.root.after(0, self._append_log, f"[DEBUG] Dashboard start failed: {exc}")

    def stop_bot(self) -> None:
        threading.Thread(target=self._stop_bot_worker, name="dashboard-stop", daemon=True).start()

    def _stop_bot_worker(self) -> None:
        try:
            self.root.after(0, self._append_log, "[DEBUG] Stop requested from dashboard")
            if self.runtime is not None:
                self.runtime.stop()
            self.root.after(0, self._set_status, "Stopped")
        except Exception as exc:
            self.root.after(0, self._append_log, f"[DEBUG] Dashboard stop failed: {exc}")

    def _on_escape(self, _event: tk.Event) -> None:
        self.on_close()

    def on_close(self) -> None:
        if self.shutdown_started:
            return
        self.shutdown_started = True
        threading.Thread(target=self._shutdown_worker, name="dashboard-shutdown", daemon=True).start()

    def _shutdown_worker(self) -> None:
        try:
            self.root.after(0, self._set_status, "Stopped")
            self.root.after(0, self._append_log, "[DEBUG] Kill switch triggered, shutting down dashboard")
            if self.runtime is not None:
                self.runtime.stop()
        finally:
            try:
                logging.getLogger().removeHandler(self.log_handler)
            except Exception:
                pass
            self.root.after(0, self.root.destroy)

    def run(self) -> None:
        self.root.mainloop()


def main() -> int:
    dashboard = BotDashboard(DEFAULT_RUNTIME_CONFIG)
    dashboard.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
