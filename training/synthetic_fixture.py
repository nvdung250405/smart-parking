"""Deterministic synthetic parking-lot AVI generator for soak and smoke tests."""

from __future__ import annotations

import argparse
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any


def _draw_background(height: int, width: int, seed: int) -> Any:
    import cv2
    import numpy as np

    rng = np.random.default_rng(seed)
    base = np.full((height, width, 3), (68, 70, 74), dtype=np.int16)
    noise = rng.integers(-6, 7, size=(height, width, 1), dtype=np.int16)
    frame = np.clip(base + noise, 0, 255).astype(np.uint8)

    sx = width / 1280.0
    sy = height / 720.0

    slot_xs = (140, 380, 620, 860)
    slot_w = int(round(190 * sx))
    slot_top = int(round(110 * sy))
    slot_bottom = int(round(360 * sy))
    for raw_x in slot_xs:
        x1 = int(round(raw_x * sx))
        x2 = x1 + slot_w
        cv2.rectangle(frame, (x1, slot_top), (x2, slot_bottom), (235, 235, 235), 3)

    np_x1, np_y1 = int(round(140 * sx)), int(round(470 * sy))
    np_x2, np_y2 = int(round(1050 * sx)), int(round(635 * sy))
    cv2.rectangle(frame, (np_x1, np_y1), (np_x2, np_y2), (0, 210, 240), 3)
    step = max(20, int(round(48 * sx)))
    for offset in range(np_x1, np_x2, step):
        end_x = min(np_x2, offset + int(round(70 * sx)))
        cv2.line(frame, (offset, np_y2), (end_x, np_y1), (0, 175, 205), 2)

    return frame


def _draw_car(
    frame: Any,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    body_bgr: tuple[int, int, int],
) -> None:
    import cv2

    cv2.rectangle(frame, (x1, y1), (x2, y2), body_bgr, -1)
    cv2.rectangle(frame, (x1, y1), (x2, y2), (25, 25, 25), 2)
    inset_x = max(4, (x2 - x1) // 6)
    inset_y = max(4, (y2 - y1) // 5)
    cv2.rectangle(
        frame,
        (x1 + inset_x, y1 + inset_y),
        (x2 - inset_x, y2 - inset_y),
        (190, 210, 225),
        -1,
    )


def generate_synthetic_parking_video(
    output_path: Path,
    *,
    duration_sec: float = 20.0,
    fps: float = 4.0,
    width: int = 1280,
    height: int = 720,
    seed: int = 42,
) -> Path:
    """Write a deterministic MJPG AVI showing parked, moving, and violating vehicles."""
    if not math.isfinite(duration_sec) or duration_sec <= 0.0:
        raise ValueError(f"duration_sec must be positive and finite, got {duration_sec}.")
    if not math.isfinite(fps) or fps <= 0.0:
        raise ValueError(f"fps must be positive and finite, got {fps}.")
    if width <= 0 or height <= 0:
        raise ValueError(f"width and height must be positive, got ({width}, {height}).")

    import cv2

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fourcc = cv2.VideoWriter.fourcc(*"MJPG")
    writer = cv2.VideoWriter(str(destination), fourcc, float(fps), (int(width), int(height)))
    if not writer.isOpened():
        raise RuntimeError(f"Failed to open VideoWriter for output path: {destination}")

    sx = width / 1280.0
    sy = height / 720.0
    total_frames = max(1, int(round(duration_sec * fps)))
    background = _draw_background(int(height), int(width), seed)

    try:
        for idx in range(total_frames):
            t = idx / float(fps)
            phase = t / duration_sec
            frame = background.copy()

            _draw_car(
                frame,
                int(round(165 * sx)),
                int(round(145 * sy)),
                int(round(305 * sx)),
                int(round(335 * sy)),
                (45, 70, 185),
            )

            slot2_y = int(round((145 + max(0.0, abs(phase - 0.5) - 0.2) * 520) * sy))
            _draw_car(
                frame,
                int(round(405 * sx)),
                slot2_y,
                int(round(545 * sx)),
                slot2_y + int(round(180 * sy)),
                (170, 120, 40),
            )

            lane_x = int(round((40 + phase * 1020) * sx))
            _draw_car(
                frame,
                lane_x,
                int(round(385 * sy)),
                lane_x + int(round(170 * sx)),
                int(round(455 * sy)),
                (60, 145, 65),
            )

            if 0.2 <= phase <= 0.85:
                _draw_car(
                    frame,
                    int(round(520 * sx)),
                    int(round(500 * sy)),
                    int(round(710 * sx)),
                    int(round(605 * sy)),
                    (35, 35, 200),
                )

            writer.write(frame)
    finally:
        writer.release()

    return destination


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a synthetic parking-lot AVI video fixture."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/reports/synthetic_parking.avi"),
        help="Destination AVI path (default: data/reports/synthetic_parking.avi).",
    )
    parser.add_argument("--duration", type=float, default=20.0, help="Duration in seconds.")
    parser.add_argument("--fps", type=float, default=4.0, help="Frame rate.")
    parser.add_argument("--width", type=int, default=1280, help="Frame width.")
    parser.add_argument("--height", type=int, default=720, help="Frame height.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    out = generate_synthetic_parking_video(
        args.output,
        duration_sec=args.duration,
        fps=args.fps,
        width=args.width,
        height=args.height,
        seed=args.seed,
    )
    print(str(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
