#!/usr/bin/env python3
"""Production-style entrypoint that wires Vision, Math, and Action together."""

from __future__ import annotations

import argparse
import logging
import threading
from dataclasses import dataclass
from typing import Optional

from ballistics_solver import ShotSolution
from bot_state_machine import BotCallbacks, BotStateMachine, GameReader, GameSnapshot, ShotExecutor, TurnSensor
from input_controller import InputController, jitter_sleep as input_jitter_sleep
from screen_capture_debug import (
    CaptureRegion,
    EasyOCRDigitReader,
    OCRState,
    ScreenCaptureWorker,
    SharedFrame,
    debug,
    keyboard,
    setup_logging,
)
from screen_capture_debug import OCRWorker as VisionOCRWorker


@dataclass(frozen=True)
class OCRRegionConfig:
    name: str
    x: int
    y: int
    width: int
    height: int

    def to_region(self) -> CaptureRegion:
        return CaptureRegion.from_args(self.x, self.y, self.width, self.height)


@dataclass(frozen=True)
class AimCalibration:
    base_angle_deg: float = 0.0
    angle_key_up: str = "up"
    angle_key_down: str = "down"
    seconds_per_degree: float = 0.02
    power_key: str = "space"
    seconds_per_power_unit: float = 0.01
    click_after_power: bool = True


@dataclass(frozen=True)
class RuntimeConfig:
    wind_region: OCRRegionConfig
    player_x: float
    player_y: float
    target_x: float
    target_y: float
    base_angle_deg: float = 0.0
    angle_seconds_per_degree: float = 0.02
    power_key: str = "space"
    power_seconds_per_unit: float = 0.01
    ocr_languages: tuple[str, ...] = ("en",)
    power_region: Optional[OCRRegionConfig] = None


class UnifiedKillSwitch:
    def __init__(self) -> None:
        self.event = threading.Event()
        self._listener: Optional[object] = None
        self._started = False

    def start(self) -> None:
        if self._started:
            return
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
            self._started = True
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

    def is_set(self) -> bool:
        return self.event.is_set()


class AlwaysReadyTurnSensor(TurnSensor):
    def is_my_turn(self) -> bool:
        try:
            debug("Turn sensor stub: treating turn as ready")
            return True
        except Exception as exc:
            debug(f"Turn sensor failed: {exc}")
            return False


class VisionReadyTurnSensor(TurnSensor):
    def __init__(self, vision: "VisionCoordinator", callbacks: Optional[BotCallbacks] = None) -> None:
        self.vision = vision
        self.callbacks = callbacks or BotCallbacks()
        self._last_ready_state: Optional[bool] = None

    def _emit_status(self, status: str) -> None:
        callback = self.callbacks.on_status
        if callback is None:
            return
        try:
            callback(status)
        except Exception as exc:
            debug(f"Vision-ready status callback failed: {exc}")

    def is_my_turn(self) -> bool:
        try:
            ready = self.vision.get_numeric_value("wind") is not None
            if ready != self._last_ready_state:
                if ready:
                    debug("Turn sensor: OCR data ready, allowing read cycle")
                    self._emit_status("Ready")
                else:
                    debug("Turn sensor: waiting for OCR wind value")
                    self._emit_status("Waiting for OCR")
                self._last_ready_state = ready
            return ready
        except Exception as exc:
            debug(f"Vision-ready turn sensor failed: {exc}")
            return False


class VisionChannel:
    def __init__(self, config: OCRRegionConfig, kill_switch: UnifiedKillSwitch, languages: list[str]) -> None:
        self.name = config.name
        self.shared_frame = SharedFrame()
        self.ocr_state = OCRState()
        self.capture_worker = ScreenCaptureWorker(config.to_region(), self.shared_frame, kill_switch)
        self.ocr_worker = VisionOCRWorker(
            shared_frame=self.shared_frame,
            ocr_state=self.ocr_state,
            kill_switch=kill_switch,
            ocr_reader=EasyOCRDigitReader(languages),
        )

    def start(self) -> None:
        self.capture_worker.start()
        self.ocr_worker.start()
        debug(f"Vision channel started: {self.name}")

    def stop(self) -> None:
        self.capture_worker.join(timeout=2.0)
        self.ocr_worker.join(timeout=2.0)
        debug(f"Vision channel stopped: {self.name}")

    def get_value(self) -> Optional[int]:
        try:
            return self.ocr_state.get_value()
        except Exception as exc:
            debug(f"Vision channel read failed for {self.name}: {exc}")
            return None


class VisionCoordinator:
    def __init__(
        self,
        kill_switch: UnifiedKillSwitch,
        wind_region: OCRRegionConfig,
        languages: list[str],
        power_region: Optional[OCRRegionConfig] = None,
    ) -> None:
        self.kill_switch = kill_switch
        self.channels = {
            "wind": VisionChannel(wind_region, kill_switch=kill_switch, languages=languages)
        }
        if power_region is not None:
            self.channels["power"] = VisionChannel(power_region, kill_switch=kill_switch, languages=languages)

    def start(self) -> None:
        for channel in self.channels.values():
            channel.start()

    def stop(self) -> None:
        for channel in self.channels.values():
            channel.stop()

    def get_numeric_value(self, name: str) -> Optional[int]:
        channel = self.channels.get(name)
        if channel is None:
            debug(f"Vision channel not configured: {name}")
            return None
        return channel.get_value()


class VisionGameReader(GameReader):
    def __init__(
        self,
        vision: VisionCoordinator,
        player_x: float,
        player_y: float,
        target_x: float,
        target_y: float,
        callbacks: Optional[BotCallbacks] = None,
    ) -> None:
        self.vision = vision
        self.player_x = player_x
        self.player_y = player_y
        self.target_x = target_x
        self.target_y = target_y
        self.callbacks = callbacks or BotCallbacks()

    def _emit_stat(self, name: str, value: str) -> None:
        callback = self.callbacks.on_stat
        if callback is None:
            return
        try:
            callback(name, value)
        except Exception as exc:
            debug(f"Vision stat callback failed for {name}: {exc}")

    def read_snapshot(self) -> Optional[GameSnapshot]:
        try:
            wind = self.vision.get_numeric_value("wind")
            power_reading = self.vision.get_numeric_value("power")
            debug(f"Vision readings: wind={wind}, power={power_reading}")
            self._emit_stat("Wind", "--" if wind is None else str(wind))
            self._emit_stat("Power", "--" if power_reading is None else str(power_reading))

            if wind is None:
                debug("Wind OCR returned no numeric value")
                return None

            return GameSnapshot(
                player_x=self.player_x,
                player_y=self.player_y,
                target_x=self.target_x,
                target_y=self.target_y,
                wind=float(wind),
            )
        except Exception as exc:
            debug(f"Vision game reader failed: {exc}")
            return None


class PynputShotExecutor(ShotExecutor):
    def __init__(self, input_controller: InputController, calibration: AimCalibration) -> None:
        self.input_controller = input_controller
        self.calibration = calibration

    def execute_shot(self, solution: ShotSolution) -> bool:
        try:
            angle_delta = solution.angle_deg - self.calibration.base_angle_deg
            direction = self.calibration.angle_key_up if angle_delta >= 0 else self.calibration.angle_key_down
            angle_duration = abs(angle_delta) * self.calibration.seconds_per_degree
            power_duration = max(0.03, solution.power * self.calibration.seconds_per_power_unit)

            debug(
                f"Executing real shot: target_angle={solution.angle_deg}, "
                f"base_angle={self.calibration.base_angle_deg}, "
                f"angle_duration={angle_duration:.3f}, power_duration={power_duration:.3f}"
            )

            if angle_duration > 0.005:
                if not self.input_controller.hold_arrow(direction, angle_duration):
                    return False

            input_jitter_sleep(0.040, 0.090)

            if not self.input_controller.press_power_key(
                self.calibration.power_key,
                hold_seconds=power_duration,
            ):
                return False

            if self.calibration.click_after_power:
                input_jitter_sleep(0.040, 0.090)
                if not self.input_controller.left_click():
                    return False

            drained = self.input_controller.wait_until_idle(timeout=6.0)
            debug(f"Input queue drained: {drained}")
            return drained
        except Exception as exc:
            debug(f"Real shot execution failed: {exc}")
            return False


class BotRuntime:
    def __init__(self, config: RuntimeConfig, callbacks: Optional[BotCallbacks] = None) -> None:
        self.config = config
        self.callbacks = callbacks or BotCallbacks()
        self.kill_switch = UnifiedKillSwitch()
        self.input_controller = InputController(stop_event=self.kill_switch.event)
        self.vision: Optional[VisionCoordinator] = None
        self.bot: Optional[BotStateMachine] = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def start(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                debug("Bot runtime start requested while already running")
                return False

            self.kill_switch = UnifiedKillSwitch()
            self.input_controller = InputController(stop_event=self.kill_switch.event)
            self._thread = threading.Thread(target=self._run, name="bot-runtime", daemon=True)
            self._thread.start()
            return True

    def stop(self) -> None:
        self.kill_switch.stop()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=3.0)

    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def _run(self) -> None:
        try:
            self.kill_switch.start()
            self.vision = VisionCoordinator(
                kill_switch=self.kill_switch,
                wind_region=self.config.wind_region,
                power_region=self.config.power_region,
                languages=list(self.config.ocr_languages),
            )
            reader = VisionGameReader(
                vision=self.vision,
                player_x=self.config.player_x,
                player_y=self.config.player_y,
                target_x=self.config.target_x,
                target_y=self.config.target_y,
                callbacks=self.callbacks,
            )
            executor = PynputShotExecutor(
                input_controller=self.input_controller,
                calibration=AimCalibration(
                    base_angle_deg=self.config.base_angle_deg,
                    power_key=self.config.power_key,
                    seconds_per_degree=self.config.angle_seconds_per_degree,
                    seconds_per_power_unit=self.config.power_seconds_per_unit,
                ),
            )
            self.bot = BotStateMachine(
                turn_sensor=VisionReadyTurnSensor(self.vision, callbacks=self.callbacks),
                game_reader=reader,
                shot_executor=executor,
                kill_switch=self.kill_switch,
                callbacks=self.callbacks,
            )

            self.vision.start()
            self.input_controller.start()
            debug("Bot runtime pipeline started")
            if self.callbacks.on_log is not None:
                self.callbacks.on_log("Bot runtime pipeline started")
            self.bot.run()
        except Exception as exc:
            debug(f"Bot runtime failed: {exc}")
            if self.callbacks.on_log is not None:
                try:
                    self.callbacks.on_log(f"Bot runtime failed: {exc}")
                except Exception:
                    pass
        finally:
            self.kill_switch.stop()
            self.input_controller.stop()
            if self.vision is not None:
                try:
                    self.vision.stop()
                except Exception as exc:
                    debug(f"Vision shutdown failed: {exc}")
            if self.callbacks.on_status is not None:
                try:
                    self.callbacks.on_status("Stopped")
                except Exception:
                    pass
            debug("Bot runtime pipeline stopped")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Main bot entrypoint for Vision -> Math -> Action flow")
    parser.add_argument("--wind-x", type=int, required=True)
    parser.add_argument("--wind-y", type=int, required=True)
    parser.add_argument("--wind-width", type=int, required=True)
    parser.add_argument("--wind-height", type=int, required=True)
    parser.add_argument("--power-x", type=int)
    parser.add_argument("--power-y", type=int)
    parser.add_argument("--power-width", type=int)
    parser.add_argument("--power-height", type=int)
    parser.add_argument("--player-x", type=float, required=True)
    parser.add_argument("--player-y", type=float, required=True)
    parser.add_argument("--target-x", type=float, required=True)
    parser.add_argument("--target-y", type=float, required=True)
    parser.add_argument("--base-angle-deg", type=float, default=0.0)
    parser.add_argument("--angle-seconds-per-degree", type=float, default=0.02)
    parser.add_argument("--power-key", default="space")
    parser.add_argument("--power-seconds-per-unit", type=float, default=0.01)
    parser.add_argument("--ocr-languages", nargs="+", default=["en"])
    return parser


def maybe_build_power_region(args: argparse.Namespace) -> Optional[OCRRegionConfig]:
    values = (args.power_x, args.power_y, args.power_width, args.power_height)
    if any(value is None for value in values):
        return None
    return OCRRegionConfig(
        name="power",
        x=args.power_x,
        y=args.power_y,
        width=args.power_width,
        height=args.power_height,
    )


def main() -> int:
    setup_logging()
    parser = build_parser()
    args = parser.parse_args()
    runtime = BotRuntime(
        config=RuntimeConfig(
            wind_region=OCRRegionConfig(
                name="wind",
                x=args.wind_x,
                y=args.wind_y,
                width=args.wind_width,
                height=args.wind_height,
            ),
            power_region=maybe_build_power_region(args),
            player_x=args.player_x,
            player_y=args.player_y,
            target_x=args.target_x,
            target_y=args.target_y,
            base_angle_deg=args.base_angle_deg,
            angle_seconds_per_degree=args.angle_seconds_per_degree,
            power_key=args.power_key,
            power_seconds_per_unit=args.power_seconds_per_unit,
            ocr_languages=tuple(args.ocr_languages),
        )
    )

    try:
        runtime.start()
        while runtime.is_running():
            input_jitter_sleep(0.050, 0.120)
        return 0
    except KeyboardInterrupt:
        debug("Main bot interrupted by user")
        runtime.stop()
        return 0
    except Exception as exc:
        debug(f"Main bot failed: {exc}")
        runtime.stop()
        return 1
    finally:
        runtime.stop()
        debug("Main bot pipeline stopped")


if __name__ == "__main__":
    raise SystemExit(main())
