#!/usr/bin/env python3
"""Projectile solver with a simple wind-drag model for game automation."""

from __future__ import annotations

import logging
import math
import random
import threading
import time
from dataclasses import dataclass
from typing import Optional


def setup_logging() -> None:
    logging.basicConfig(level=logging.DEBUG, format="[DEBUG] %(message)s")


def debug(message: str) -> None:
    logging.debug(message)


def jitter_sleep(min_seconds: float, max_seconds: float) -> None:
    time.sleep(random.uniform(min_seconds, max_seconds))


@dataclass(frozen=True)
class SolverConfig:
    gravity: float = 9.81
    wind_scale: float = 0.85
    drag_coefficient: float = 0.035
    time_step: float = 0.02
    max_time: float = 8.0
    angle_min_deg: float = 15.0
    angle_max_deg: float = 80.0
    angle_step_deg: float = 1.0
    speed_min: float = 10.0
    speed_max: float = 120.0
    speed_step: float = 1.0
    acceptable_error: float = 8.0
    cooldown_every: int = 400


@dataclass(frozen=True)
class ShotSolution:
    angle_deg: float
    power: float
    impact_x: float
    impact_y: float
    error: float
    flight_time: float


def _frange(start: float, stop: float, step: float):
    value = start
    while value <= stop + 1e-9:
        yield value
        value += step


def simulate_trajectory(
    x1: float,
    y1: float,
    angle_deg: float,
    power: float,
    wind: float,
    config: SolverConfig,
) -> tuple[float, float, float]:
    """Numerically simulate a shot under gravity, wind, and linear drag."""
    angle_rad = math.radians(angle_deg)
    vx = power * math.cos(angle_rad)
    vy = power * math.sin(angle_rad)
    x = x1
    y = y1
    elapsed = 0.0
    wind_acceleration = wind * config.wind_scale

    while elapsed < config.max_time:
        drag_ax = -config.drag_coefficient * vx
        drag_ay = -config.drag_coefficient * vy
        ax = wind_acceleration + drag_ax
        ay = -config.gravity + drag_ay

        vx += ax * config.time_step
        vy += ay * config.time_step
        x += vx * config.time_step
        y += vy * config.time_step
        elapsed += config.time_step

        if y < min(y1, 0.0) - 1000:
            break

    return x, y, elapsed


def calculate_shot(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    wind: float,
    config: Optional[SolverConfig] = None,
    stop_event: Optional[threading.Event] = None,
) -> Optional[ShotSolution]:
    """
    Search for a practical angle/power pair that lands closest to the target.

    Returns None if no usable solution is found or if computation fails.
    """
    cfg = config or SolverConfig()
    iterations = 0
    best_solution: Optional[ShotSolution] = None

    try:
        debug(
            "Calculating shot with "
            f"start=({x1}, {y1}), target=({x2}, {y2}), wind={wind}"
        )

        if cfg.time_step <= 0 or cfg.max_time <= 0:
            raise ValueError("time_step and max_time must be positive")
        if cfg.angle_step_deg <= 0 or cfg.speed_step <= 0:
            raise ValueError("angle_step_deg and speed_step must be positive")

        for angle_deg in _frange(cfg.angle_min_deg, cfg.angle_max_deg, cfg.angle_step_deg):
            if stop_event is not None and stop_event.is_set():
                debug("Shot calculation stopped by kill switch")
                return None

            for power in _frange(cfg.speed_min, cfg.speed_max, cfg.speed_step):
                if stop_event is not None and stop_event.is_set():
                    debug("Shot calculation stopped by kill switch")
                    return None

                try:
                    impact_x, impact_y, flight_time = simulate_trajectory(
                        x1=x1,
                        y1=y1,
                        angle_deg=angle_deg,
                        power=power,
                        wind=wind,
                        config=cfg,
                    )
                except Exception as exc:
                    debug(f"Trajectory simulation failed at angle={angle_deg}, power={power}: {exc}")
                    continue

                error = math.hypot(x2 - impact_x, y2 - impact_y)
                if best_solution is None or error < best_solution.error:
                    best_solution = ShotSolution(
                        angle_deg=round(angle_deg, 2),
                        power=round(power, 2),
                        impact_x=round(impact_x, 2),
                        impact_y=round(impact_y, 2),
                        error=round(error, 2),
                        flight_time=round(flight_time, 2),
                    )
                    debug(
                        "Calculated candidate shot: "
                        f"angle={best_solution.angle_deg}, power={best_solution.power}, "
                        f"error={best_solution.error}"
                    )

                    if best_solution.error <= cfg.acceptable_error:
                        debug(
                            f"Acceptable solution found: angle={best_solution.angle_deg}, "
                            f"power={best_solution.power}"
                        )
                        return best_solution

                iterations += 1
                if iterations % cfg.cooldown_every == 0:
                    jitter_sleep(0.0005, 0.0020)

        if best_solution is None:
            debug("No valid shot solution found")
            return None

        debug(
            f"Returning best-effort solution: angle={best_solution.angle_deg}, "
            f"power={best_solution.power}, error={best_solution.error}"
        )
        return best_solution
    except Exception as exc:
        debug(f"Shot calculation failed: {exc}")
        return None


def demo() -> None:
    setup_logging()
    stop_event = threading.Event()

    try:
        solution = calculate_shot(
            x1=120.0,
            y1=340.0,
            x2=510.0,
            y2=280.0,
            wind=6.5,
            stop_event=stop_event,
        )
        if solution is None:
            debug("Demo result: no solution")
            return

        debug(
            "Demo result: "
            f"angle={solution.angle_deg} deg, power={solution.power}, "
            f"impact=({solution.impact_x}, {solution.impact_y}), error={solution.error}"
        )
    except KeyboardInterrupt:
        stop_event.set()
        debug("Demo interrupted by user")


if __name__ == "__main__":
    demo()
