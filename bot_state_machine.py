#!/usr/bin/env python3
"""Main bot controller built around a simple state machine."""

from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass
from enum import Enum, auto
from typing import Callable, Optional, Protocol

from ballistics_solver import ShotSolution, calculate_shot

try:
    from pynput import keyboard
except ImportError:
    keyboard = None


def setup_logging() -> None:
    logging.basicConfig(level=logging.DEBUG, format="[DEBUG] %(message)s")


def debug(message: str) -> None:
    logging.debug(message)


def jitter_sleep(min_seconds: float, max_seconds: float) -> None:
    time.sleep(random.uniform(min_seconds, max_seconds))


class BotState(Enum):
    WAITING = auto()
    READING = auto()
    CALCULATING = auto()
    EXECUTING = auto()


@dataclass(frozen=True)
class GameSnapshot:
    player_x: float
    player_y: float
    target_x: float
    target_y: float
    wind: float


@dataclass(frozen=True)
class BotCallbacks:
    on_status: Optional[Callable[[str], None]] = None
    on_stat: Optional[Callable[[str, str], None]] = None
    on_log: Optional[Callable[[str], None]] = None


class TurnSensor(Protocol):
    def is_my_turn(self) -> bool: ...


class GameReader(Protocol):
    def read_snapshot(self) -> Optional[GameSnapshot]: ...


class ShotExecutor(Protocol):
    def execute_shot(self, solution: ShotSolution) -> bool: ...


class KillSwitch:
    def __init__(self) -> None:
        self.event = threading.Event()
        self._listener: Optional[object] = None

    def start(self) -> None:
        if keyboard is None:
            debug("pynput not available; global ESC listener disabled")
            return

        def on_press(key) -> Optional[bool]:
            try:
                if key == keyboard.Key.esc:
                    debug("Kill switch triggered from global ESC listener")
                    self.stop()
                    return False
            except Exception as exc:
                debug(f"Kill switch listener error: {exc}")
            return None

        try:
            self._listener = keyboard.Listener(on_press=on_press)
            self._listener.start()
            debug("Global kill switch listener started")
        except Exception as exc:
            debug(f"Failed to start global kill switch listener: {exc}")

    def stop(self) -> None:
        self.event.set()
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception as exc:
                debug(f"Failed to stop global listener cleanly: {exc}")


class MockTurnSensor:
    def is_my_turn(self) -> bool:
        try:
            turn = random.random() > 0.35
            debug(f"Turn sensor result: is_my_turn={turn}")
            return turn
        except Exception as exc:
            debug(f"Turn sensor failed: {exc}")
            return False


class MockGameReader:
    def read_snapshot(self) -> Optional[GameSnapshot]:
        try:
            snapshot = GameSnapshot(
                player_x=120.0,
                player_y=340.0,
                target_x=510.0,
                target_y=280.0,
                wind=round(random.uniform(-8.0, 8.0), 2),
            )
            debug(
                "Detected game snapshot: "
                f"player=({snapshot.player_x}, {snapshot.player_y}), "
                f"target=({snapshot.target_x}, {snapshot.target_y}), wind={snapshot.wind}"
            )
            return snapshot
        except Exception as exc:
            debug(f"Game reader failed: {exc}")
            return None


class MockShotExecutor:
    def execute_shot(self, solution: ShotSolution) -> bool:
        try:
            debug(
                f"Executing shot with angle={solution.angle_deg} deg, power={solution.power}"
            )
            jitter_sleep(0.080, 0.180)
            debug("Simulated aim adjustment complete")
            jitter_sleep(0.120, 0.260)
            debug("Simulated fire action complete")
            return True
        except Exception as exc:
            debug(f"Shot execution failed: {exc}")
            return False


class BotStateMachine:
    def __init__(
        self,
        turn_sensor: TurnSensor,
        game_reader: GameReader,
        shot_executor: ShotExecutor,
        kill_switch: Optional[KillSwitch] = None,
        callbacks: Optional[BotCallbacks] = None,
    ) -> None:
        self.turn_sensor = turn_sensor
        self.game_reader = game_reader
        self.shot_executor = shot_executor
        self.kill_switch = kill_switch or KillSwitch()
        self.callbacks = callbacks or BotCallbacks()
        self.state = BotState.WAITING
        self.snapshot: Optional[GameSnapshot] = None
        self.solution: Optional[ShotSolution] = None
        self._last_wait_log_at = 0.0
        self._wait_log_interval = 1.5
        self._no_data_retry_range = (0.45, 0.90)

    def _emit_status(self, status: str) -> None:
        callback = self.callbacks.on_status
        if callback is None:
            return
        try:
            callback(status)
        except Exception as exc:
            debug(f"Status callback failed: {exc}")

    def _emit_stat(self, name: str, value: str) -> None:
        callback = self.callbacks.on_stat
        if callback is None:
            return
        try:
            callback(name, value)
        except Exception as exc:
            debug(f"Stat callback failed for {name}: {exc}")

    def _emit_log(self, message: str) -> None:
        callback = self.callbacks.on_log
        if callback is None:
            return
        try:
            callback(message)
        except Exception as exc:
            debug(f"Log callback failed: {exc}")

    def transition_to(self, new_state: BotState) -> None:
        message = f"State transition: {self.state.name} -> {new_state.name}"
        debug(message)
        self._emit_log(message)
        self.state = new_state

    def handle_waiting(self) -> None:
        self._emit_status("Ready")
        try:
            if self.turn_sensor.is_my_turn():
                self.transition_to(BotState.READING)
            else:
                now = time.perf_counter()
                if now - self._last_wait_log_at >= self._wait_log_interval:
                    message = "Still waiting for my turn"
                    debug(message)
                    self._emit_log(message)
                    self._last_wait_log_at = now
        except Exception as exc:
            debug(f"WAITING state failed: {exc}")

    def handle_reading(self) -> None:
        self._emit_status("Reading")
        try:
            self.snapshot = self.game_reader.read_snapshot()
            if self.snapshot is None:
                message = "READING state returned no data; falling back to WAITING"
                debug(message)
                self._emit_log(message)
                jitter_sleep(*self._no_data_retry_range)
                self.transition_to(BotState.WAITING)
                return

            message = f"Detected Wind: {self.snapshot.wind}"
            debug(message)
            self._emit_log(message)
            self._emit_stat("Wind", f"{self.snapshot.wind}")
            self.transition_to(BotState.CALCULATING)
        except Exception as exc:
            debug(f"READING state failed: {exc}")
            self.snapshot = None
            self.transition_to(BotState.WAITING)

    def handle_calculating(self) -> None:
        self._emit_status("Running")
        try:
            if self.snapshot is None:
                message = "No snapshot available for calculation"
                debug(message)
                self._emit_log(message)
                self.transition_to(BotState.WAITING)
                return

            self.solution = calculate_shot(
                x1=self.snapshot.player_x,
                y1=self.snapshot.player_y,
                x2=self.snapshot.target_x,
                y2=self.snapshot.target_y,
                wind=self.snapshot.wind,
                stop_event=self.kill_switch.event,
            )

            if self.solution is None:
                message = "No shot solution available; returning to WAITING"
                debug(message)
                self._emit_log(message)
                self.transition_to(BotState.WAITING)
                return

            message = (
                f"Calculated Angle: {self.solution.angle_deg}, "
                f"Calculated Power: {self.solution.power}"
            )
            debug(message)
            self._emit_log(message)
            self._emit_stat("Angle", f"{self.solution.angle_deg}")
            self._emit_stat("Power", f"{self.solution.power}")
            self.transition_to(BotState.EXECUTING)
        except Exception as exc:
            debug(f"CALCULATING state failed: {exc}")
            self.solution = None
            self.transition_to(BotState.WAITING)

    def handle_executing(self) -> None:
        self._emit_status("Running")
        try:
            if self.solution is None:
                message = "No shot solution ready for execution"
                debug(message)
                self._emit_log(message)
                self.transition_to(BotState.WAITING)
                return

            success = self.shot_executor.execute_shot(self.solution)
            message = f"Shot execution status: success={success}"
            debug(message)
            self._emit_log(message)
        except Exception as exc:
            debug(f"EXECUTING state failed: {exc}")
        finally:
            self.snapshot = None
            self.solution = None
            self.transition_to(BotState.WAITING)

    def run(self) -> None:
        self.kill_switch.start()
        self._emit_status("Running")
        message = "Bot state machine started"
        debug(message)
        self._emit_log(message)

        try:
            while True:
                if self.kill_switch.event.is_set():
                    debug("Kill switch detected, stopping main loop")
                    break

                if self.state == BotState.WAITING:
                    self.handle_waiting()
                elif self.state == BotState.READING:
                    self.handle_reading()
                elif self.state == BotState.CALCULATING:
                    self.handle_calculating()
                elif self.state == BotState.EXECUTING:
                    self.handle_executing()
                else:
                    message = f"Unknown state detected: {self.state}"
                    debug(message)
                    self._emit_log(message)
                    self.transition_to(BotState.WAITING)

                jitter_sleep(0.020, 0.060)
        except KeyboardInterrupt:
            debug("KeyboardInterrupt received, stopping bot")
            self.kill_switch.stop()
        except Exception as exc:
            debug(f"Main loop failed: {exc}")
            self.kill_switch.stop()
        finally:
            self.kill_switch.stop()
            self._emit_status("Stopped")
            message = "Bot state machine stopped"
            debug(message)
            self._emit_log(message)


def demo() -> None:
    setup_logging()
    bot = BotStateMachine(
        turn_sensor=MockTurnSensor(),
        game_reader=MockGameReader(),
        shot_executor=MockShotExecutor(),
    )
    bot.run()


if __name__ == "__main__":
    demo()
