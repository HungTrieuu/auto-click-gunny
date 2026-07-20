#!/usr/bin/env python3
"""Threaded keyboard and mouse controller built on pynput."""

from __future__ import annotations

import logging
import queue
import random
import threading
import time
from dataclasses import dataclass
from typing import Any, Optional

try:
    from pynput import keyboard, mouse
except ImportError as exc:  # pragma: no cover - startup guard
    keyboard = None
    mouse = None
    PYNPUT_IMPORT_ERROR = exc
else:
    PYNPUT_IMPORT_ERROR = None


def setup_logging() -> None:
    logging.basicConfig(level=logging.DEBUG, format="[DEBUG] %(message)s")


def debug(message: str) -> None:
    logging.debug(message)


def jitter_sleep(min_seconds: float, max_seconds: float) -> None:
    time.sleep(random.uniform(min_seconds, max_seconds))


@dataclass(frozen=True)
class InputAction:
    kind: str
    payload: dict[str, Any]


class InputController:
    def __init__(self, stop_event: Optional[threading.Event] = None) -> None:
        self.stop_event = stop_event or threading.Event()
        self._keyboard_controller = keyboard.Controller() if keyboard is not None else None
        self._mouse_controller = mouse.Controller() if mouse is not None else None
        self._queue: queue.Queue[InputAction] = queue.Queue()
        self._worker = threading.Thread(target=self._worker_loop, name="input-controller", daemon=True)
        self._started = False

    def start(self) -> bool:
        if self._started:
            return True

        if keyboard is None or mouse is None:
            debug(f"pynput unavailable: {PYNPUT_IMPORT_ERROR}")
            return False

        self._started = True
        self._worker.start()
        debug("Input controller worker started")
        return True

    def stop(self) -> None:
        self.stop_event.set()
        if self._started:
            self._queue.put(InputAction(kind="stop", payload={}))
            self._worker.join(timeout=2.0)
            debug("Input controller worker stopped")

    def wait_until_idle(self, timeout: float = 5.0) -> bool:
        deadline = time.perf_counter() + timeout
        try:
            while time.perf_counter() < deadline:
                if self.stop_event.is_set():
                    debug("Input controller wait interrupted by stop event")
                    return False
                if self._queue.unfinished_tasks == 0:
                    return True
                jitter_sleep(0.005, 0.015)
        except Exception as exc:
            debug(f"Failed while waiting for input queue to drain: {exc}")
            return False

        debug("Timed out while waiting for input queue to drain")
        return False

    def hold_arrow(self, direction: str, duration: float) -> bool:
        if direction not in {"left", "right", "up", "down"}:
            debug(f"Invalid arrow direction requested: {direction}")
            return False
        if duration <= 0:
            debug(f"Invalid arrow hold duration requested: {duration}")
            return False

        return self._enqueue(
            InputAction(kind="hold_arrow", payload={"direction": direction, "duration": duration})
        )

    def press_power_key(self, key_value: str, hold_seconds: float = 0.08) -> bool:
        if not key_value:
            debug("Invalid power key requested: empty value")
            return False
        if hold_seconds <= 0:
            debug(f"Invalid power key hold duration requested: {hold_seconds}")
            return False

        return self._enqueue(
            InputAction(
                kind="press_key",
                payload={"key_value": key_value, "hold_seconds": hold_seconds},
            )
        )

    def left_click(self) -> bool:
        return self._enqueue(InputAction(kind="left_click", payload={}))

    def _enqueue(self, action: InputAction) -> bool:
        try:
            if self.stop_event.is_set():
                debug(f"Rejected action because stop event is set: {action.kind}")
                return False
            if not self.start():
                return False

            self._queue.put(action)
            debug(f"Queued input action: {action.kind} {action.payload}")
            return True
        except Exception as exc:
            debug(f"Failed to enqueue input action {action.kind}: {exc}")
            return False

    def _worker_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                action = self._queue.get(timeout=0.1)
            except queue.Empty:
                jitter_sleep(0.003, 0.008)
                continue
            except Exception as exc:
                debug(f"Input queue failed: {exc}")
                jitter_sleep(0.010, 0.020)
                continue

            if action.kind == "stop":
                debug("Stop action received by input worker")
                self._queue.task_done()
                break

            try:
                self._dispatch_action(action)
            except Exception as exc:
                debug(f"Input action failed: {action.kind}: {exc}")
            finally:
                self._queue.task_done()
                jitter_sleep(0.010, 0.030)

    def _dispatch_action(self, action: InputAction) -> None:
        if self.stop_event.is_set():
            debug(f"Skipping input action because stop event is set: {action.kind}")
            return

        if action.kind == "hold_arrow":
            self._perform_hold_arrow(**action.payload)
            return
        if action.kind == "press_key":
            self._perform_press_key(**action.payload)
            return
        if action.kind == "left_click":
            self._perform_left_click()
            return

        debug(f"Unknown input action received: {action.kind}")

    def _perform_hold_arrow(self, direction: str, duration: float) -> None:
        try:
            key_map = {
                "left": keyboard.Key.left,
                "right": keyboard.Key.right,
                "up": keyboard.Key.up,
                "down": keyboard.Key.down,
            }
            key = key_map[direction]
            debug(f"Holding arrow key: direction={direction}, duration={duration}")
            jitter_sleep(0.020, 0.060)
            self._keyboard_controller.press(key)
            hold_duration = max(0.01, duration + random.uniform(-0.02, 0.02))
            time.sleep(hold_duration)
            self._keyboard_controller.release(key)
            jitter_sleep(0.020, 0.050)
            debug(f"Released arrow key: direction={direction}, actual_duration={hold_duration:.3f}")
        except Exception as exc:
            debug(f"Arrow key action failed: {exc}")

    def _perform_press_key(self, key_value: str, hold_seconds: float) -> None:
        try:
            resolved_key = self._resolve_key(key_value)
            if resolved_key is None:
                debug(f"Unsupported key requested: {key_value}")
                return

            debug(f"Pressing power key: key={key_value}, hold_seconds={hold_seconds}")
            jitter_sleep(0.020, 0.050)
            self._keyboard_controller.press(resolved_key)
            actual_hold = max(0.01, hold_seconds + random.uniform(-0.015, 0.030))
            time.sleep(actual_hold)
            self._keyboard_controller.release(resolved_key)
            jitter_sleep(0.020, 0.050)
            debug(f"Released power key: key={key_value}, actual_duration={actual_hold:.3f}")
        except Exception as exc:
            debug(f"Power key action failed: {exc}")

    def _perform_left_click(self) -> None:
        try:
            debug("Performing left mouse click")
            jitter_sleep(0.020, 0.060)
            self._mouse_controller.press(mouse.Button.left)
            time.sleep(random.uniform(0.030, 0.090))
            self._mouse_controller.release(mouse.Button.left)
            jitter_sleep(0.020, 0.050)
            debug("Left mouse click completed")
        except Exception as exc:
            debug(f"Left mouse click failed: {exc}")

    def _resolve_key(self, key_value: str):
        try:
            if len(key_value) == 1:
                return key_value

            normalized = key_value.lower()
            special_keys = {
                "space": keyboard.Key.space,
                "enter": keyboard.Key.enter,
                "shift": keyboard.Key.shift,
                "ctrl": keyboard.Key.ctrl,
                "alt": keyboard.Key.alt,
            }
            return special_keys.get(normalized)
        except Exception as exc:
            debug(f"Key resolution failed for {key_value}: {exc}")
            return None


def demo() -> None:
    setup_logging()
    stop_event = threading.Event()
    controller = InputController(stop_event=stop_event)

    try:
        if not controller.start():
            return

        controller.hold_arrow("up", 0.18)
        controller.press_power_key("space", hold_seconds=0.12)
        controller.left_click()
        jitter_sleep(0.400, 0.700)
    except KeyboardInterrupt:
        debug("Input controller demo interrupted")
    finally:
        controller.stop()


if __name__ == "__main__":
    demo()
