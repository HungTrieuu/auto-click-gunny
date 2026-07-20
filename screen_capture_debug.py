#!/usr/bin/env python3
"""High-FPS ROI capture, preprocessing, and OCR preview for game automation."""

from __future__ import annotations

import argparse
import logging
import random
import re
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

try:
    import cv2
except ImportError as exc:  # pragma: no cover - startup guard
    cv2 = None
    CV2_IMPORT_ERROR = exc
else:
    CV2_IMPORT_ERROR = None

try:
    import easyocr
except ImportError as exc:  # pragma: no cover - startup guard
    easyocr = None
    EASYOCR_IMPORT_ERROR = exc
else:
    EASYOCR_IMPORT_ERROR = None

try:
    import mss
except ImportError as exc:  # pragma: no cover - startup guard
    mss = None
    MSS_IMPORT_ERROR = exc
else:
    MSS_IMPORT_ERROR = None

try:
    import numpy as np
except ImportError as exc:  # pragma: no cover - startup guard
    np = None
    NUMPY_IMPORT_ERROR = exc
else:
    NUMPY_IMPORT_ERROR = None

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


@dataclass(frozen=True)
class CaptureRegion:
    left: int
    top: int
    width: int
    height: int

    @classmethod
    def from_args(cls, x: int, y: int, width: int, height: int) -> "CaptureRegion":
        if width <= 0 or height <= 0:
            raise ValueError("width and height must be positive integers")
        return cls(left=x, top=y, width=width, height=height)

    def to_mss_dict(self) -> dict[str, int]:
        return {
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
        }


class SharedFrame:
    def __init__(self) -> None:
        self._frame = None
        self._lock = threading.Lock()

    def set(self, frame) -> None:
        with self._lock:
            self._frame = frame

    def get(self):
        with self._lock:
            if self._frame is None:
                return None
            return self._frame.copy()


class OCRState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._processed_frame = None
        self._value: Optional[int] = None
        self._raw_text = ""

    def update(self, processed_frame, value: Optional[int], raw_text: str) -> None:
        with self._lock:
            self._processed_frame = None if processed_frame is None else processed_frame.copy()
            self._value = value
            self._raw_text = raw_text

    def get_processed_frame(self):
        with self._lock:
            if self._processed_frame is None:
                return None
            return self._processed_frame.copy()

    def get_value(self) -> Optional[int]:
        with self._lock:
            return self._value


class KillSwitch:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._listener: Optional[object] = None

    def start(self) -> None:
        if keyboard is None:
            debug("pynput not available; global ESC listener disabled, cv2 window ESC still works")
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
        self._event.set()
        listener = self._listener
        if listener is not None:
            try:
                listener.stop()
            except Exception as exc:
                debug(f"Failed to stop global listener cleanly: {exc}")

    def is_set(self) -> bool:
        return self._event.is_set()


def preprocess_for_ocr(frame) -> Optional["np.ndarray"]:
    if cv2 is None or np is None:
        return None

    try:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        denoised = cv2.GaussianBlur(gray, (3, 3), 0)
        contrast = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(denoised)
        scaled = cv2.resize(contrast, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
        _, thresholded = cv2.threshold(
            scaled, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
        )
        kernel = np.ones((2, 2), dtype=np.uint8)
        cleaned = cv2.morphologyEx(thresholded, cv2.MORPH_CLOSE, kernel, iterations=1)
        return cleaned
    except Exception as exc:
        debug(f"Image preprocessing failed: {exc}")
        return None


class EasyOCRDigitReader:
    def __init__(self, languages: list[str]) -> None:
        self.languages = languages
        self._reader = None

    def _get_reader(self):
        if easyocr is None:
            raise RuntimeError(f"easyocr unavailable: {EASYOCR_IMPORT_ERROR}")
        if self._reader is None:
            debug(f"Initializing EasyOCR reader with languages={self.languages}")
            self._reader = easyocr.Reader(self.languages, gpu=False, verbose=False)
        return self._reader

    def read_number(self, processed_frame) -> tuple[Optional[int], str]:
        if processed_frame is None:
            return None, ""

        try:
            reader = self._get_reader()
            results = reader.readtext(
                processed_frame,
                detail=0,
                allowlist="0123456789",
                paragraph=False,
            )
            raw_text = " ".join(results).strip()
            digits = re.findall(r"\d+", raw_text)
            if not digits:
                debug("OCR did not detect any digits")
                return None, raw_text

            value = int("".join(digits))
            debug(f"Detected numeric value: {value} from OCR text '{raw_text}'")
            return value, raw_text
        except Exception as exc:
            debug(f"OCR failed: {exc}")
            return None, ""


class ScreenCaptureWorker(threading.Thread):
    def __init__(self, region: CaptureRegion, shared_frame: SharedFrame, kill_switch: KillSwitch) -> None:
        super().__init__(name="screen-capture", daemon=True)
        self.region = region
        self.shared_frame = shared_frame
        self.kill_switch = kill_switch
        self.capture_fps = 0.0

    def run(self) -> None:
        if mss is None or np is None:
            debug("Capture worker skipped because dependencies are missing")
            self.kill_switch.stop()
            return

        frame_count = 0
        started_at = time.perf_counter()
        last_fps_log = started_at

        try:
            with mss.mss() as sct:
                monitor = self.region.to_mss_dict()
                debug(f"Capture region configured: {monitor}")

                while not self.kill_switch.is_set():
                    loop_started = time.perf_counter()

                    try:
                        raw = sct.grab(monitor)
                        frame = np.asarray(raw)[:, :, :3]
                        self.shared_frame.set(frame)
                        frame_count += 1
                    except Exception as exc:
                        debug(f"Screen capture failed: {exc}")
                        jitter_sleep(0.010, 0.030)
                        continue

                    now = time.perf_counter()
                    if now - last_fps_log >= 1.0:
                        elapsed = max(now - started_at, 1e-6)
                        self.capture_fps = frame_count / elapsed
                        debug(f"Capture FPS: {self.capture_fps:.2f}")
                        last_fps_log = now

                    if time.perf_counter() - loop_started < 0.002:
                        jitter_sleep(0.0005, 0.0015)
        except Exception as exc:
            debug(f"Capture worker crashed: {exc}")
            self.kill_switch.stop()


class OCRWorker(threading.Thread):
    def __init__(
        self,
        shared_frame: SharedFrame,
        ocr_state: OCRState,
        kill_switch: KillSwitch,
        ocr_reader: EasyOCRDigitReader,
    ) -> None:
        super().__init__(name="ocr-worker", daemon=True)
        self.shared_frame = shared_frame
        self.ocr_state = ocr_state
        self.kill_switch = kill_switch
        self.ocr_reader = ocr_reader
        self.last_value: Optional[int] = None

    def run(self) -> None:
        debug("OCR worker started")

        while not self.kill_switch.is_set():
            frame = self.shared_frame.get()
            if frame is None:
                jitter_sleep(0.005, 0.015)
                continue

            try:
                processed_frame = preprocess_for_ocr(frame)
                value, raw_text = self.ocr_reader.read_number(processed_frame)
                self.ocr_state.update(processed_frame, value, raw_text)

                if value != self.last_value:
                    debug(f"Detected Wind/Power value: {value}")
                    self.last_value = value
                elif value is None and raw_text:
                    debug(f"OCR raw output without numeric parse: '{raw_text}'")
            except Exception as exc:
                debug(f"OCR worker loop failed: {exc}")
                self.ocr_state.update(None, None, "")

            jitter_sleep(0.020, 0.060)


def validate_dependencies() -> bool:
    missing = []
    if mss is None:
        missing.append(f"mss ({MSS_IMPORT_ERROR})")
    if cv2 is None:
        missing.append(f"opencv-python ({CV2_IMPORT_ERROR})")
    if np is None:
        missing.append(f"numpy ({NUMPY_IMPORT_ERROR})")
    if easyocr is None:
        missing.append(f"easyocr ({EASYOCR_IMPORT_ERROR})")

    if missing:
        debug("Missing dependencies detected")
        for item in missing:
            debug(f"Missing: {item}")
        print("Install required packages:", file=sys.stderr)
        print("  pip install -r requirements.txt", file=sys.stderr)
        return False
    return True


def render_loop(
    shared_frame: SharedFrame,
    ocr_state: OCRState,
    kill_switch: KillSwitch,
    window_name: str,
    show_processed: bool,
) -> None:
    if cv2 is None:
        return

    try:
        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
        if show_processed:
            cv2.namedWindow("Processed ROI", cv2.WINDOW_NORMAL)
    except Exception as exc:
        debug(f"Failed to create preview window: {exc}")
        kill_switch.stop()
        return

    empty_frame_logged = False

    while not kill_switch.is_set():
        try:
            frame = shared_frame.get()
            if frame is None:
                if not empty_frame_logged:
                    debug("Waiting for first captured frame")
                    empty_frame_logged = True
                jitter_sleep(0.003, 0.007)
            else:
                empty_frame_logged = False
                cv2.imshow(window_name, frame)

                if show_processed:
                    processed = ocr_state.get_processed_frame()
                    if processed is not None:
                        cv2.imshow("Processed ROI", processed)
        except Exception as exc:
            debug(f"Frame display failed: {exc}")
            jitter_sleep(0.010, 0.020)

        try:
            key = cv2.waitKey(1) & 0xFF
            if key in (27, ord("q")):
                debug("Kill switch triggered from preview window")
                kill_switch.stop()
                break
        except Exception as exc:
            debug(f"Window event processing failed: {exc}")
            kill_switch.stop()
            break

        jitter_sleep(0.0005, 0.0015)

    try:
        cv2.destroyAllWindows()
    except Exception as exc:
        debug(f"Failed to destroy OpenCV windows cleanly: {exc}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Capture a specific ROI, preprocess it, and OCR digits from the image."
    )
    parser.add_argument("--x", type=int, required=True, help="ROI x coordinate")
    parser.add_argument("--y", type=int, required=True, help="ROI y coordinate")
    parser.add_argument("--width", type=int, required=True, help="ROI width")
    parser.add_argument("--height", type=int, required=True, help="ROI height")
    parser.add_argument("--window-name", default="ROI Preview", help="OpenCV preview window title")
    parser.add_argument(
        "--show-processed",
        action="store_true",
        help="Show the OCR-preprocessed ROI in a separate OpenCV window",
    )
    parser.add_argument(
        "--languages",
        nargs="+",
        default=["en"],
        help="EasyOCR language list",
    )
    return parser


def main() -> int:
    setup_logging()

    if not validate_dependencies():
        return 1

    parser = build_parser()
    args = parser.parse_args()

    try:
        region = CaptureRegion.from_args(args.x, args.y, args.width, args.height)
    except ValueError as exc:
        debug(f"Invalid region: {exc}")
        return 1

    debug(
        f"Starting ROI preview with x={region.left}, y={region.top}, "
        f"width={region.width}, height={region.height}"
    )
    debug("Press ESC anywhere or q inside the preview window to stop")

    shared_frame = SharedFrame()
    ocr_state = OCRState()
    kill_switch = KillSwitch()
    capture_worker = ScreenCaptureWorker(region=region, shared_frame=shared_frame, kill_switch=kill_switch)
    ocr_reader = EasyOCRDigitReader(args.languages)
    ocr_worker = OCRWorker(
        shared_frame=shared_frame,
        ocr_state=ocr_state,
        kill_switch=kill_switch,
        ocr_reader=ocr_reader,
    )

    kill_switch.start()
    capture_worker.start()
    ocr_worker.start()

    try:
        render_loop(
            shared_frame=shared_frame,
            ocr_state=ocr_state,
            kill_switch=kill_switch,
            window_name=args.window_name,
            show_processed=args.show_processed,
        )
    except KeyboardInterrupt:
        debug("KeyboardInterrupt received, shutting down")
        kill_switch.stop()
    except Exception as exc:
        debug(f"Main loop error: {exc}")
        kill_switch.stop()
    finally:
        kill_switch.stop()
        capture_worker.join(timeout=2.0)
        ocr_worker.join(timeout=2.0)
        debug("Shutdown complete")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
