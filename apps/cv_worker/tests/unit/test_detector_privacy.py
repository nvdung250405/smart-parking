"""Unit tests for Sub-slice 4A detector and privacy modules."""

from __future__ import annotations

import base64
import json
from typing import Any

import cv2
import jsonschema
import numpy as np
import pytest

from apps.cv_worker.detector import (
    FrameDetections,
    NullDetector,
    OnnxYoloDetector,
    _build_session_options,
    _infer_static_square_input_size,
    decode_yolo_output,
    letterbox_bgr,
    nms_xyxy,
    select_execution_providers,
)
from apps.cv_worker.privacy import (
    _MAX_BLUR_KERNEL,
    MAX_SNAPSHOT_BASE64_LEN,
    MAX_SNAPSHOT_BYTES,
    _to_ascii_label,
    annotate_violation_regions,
    anonymize_frame_in_memory,
    build_anonymized_snapshot_payload,
    compute_face_regions,
    compute_plate_regions,
    encode_jpeg_bounded,
)
from apps.cv_worker.spatial import NormalizedBBox, VehicleDetection
from tests._helpers import CV_SCHEMA_PATH as _SCHEMA_PATH

_VALID_PROVIDERS = {"CUDA", "OPENVINO", "CPU"}


def _make_checkerboard(height: int, width: int, cell: int = 2) -> np.ndarray:
    yy, xx = np.indices((height, width))
    pattern = (((yy // cell) + (xx // cell)) % 2) * 255
    return np.repeat(pattern[:, :, np.newaxis].astype(np.uint8), 3, axis=2)


def _laplacian_variance(image_bgr: np.ndarray) -> float:
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def test_select_execution_providers_priority_and_fallback() -> None:
    providers, name = select_execution_providers(
        ["CPUExecutionProvider", "OpenVINOExecutionProvider", "CUDAExecutionProvider"]
    )
    assert name == "CUDA"
    assert providers == [
        "CUDAExecutionProvider",
        "OpenVINOExecutionProvider",
        "CPUExecutionProvider",
    ]

    providers, name = select_execution_providers(
        ["CPUExecutionProvider", "OpenVINOExecutionProvider"]
    )
    assert name == "OPENVINO"
    assert providers == ["OpenVINOExecutionProvider", "CPUExecutionProvider"]

    providers, name = select_execution_providers(["CPUExecutionProvider"])
    assert name == "CPU"
    assert providers == ["CPUExecutionProvider"]

    assert select_execution_providers([]) == (["CPUExecutionProvider"], "CPU")
    assert select_execution_providers(["UnknownExecutionProvider"]) == (
        ["CPUExecutionProvider"],
        "CPU",
    )

    real_providers, real_name = select_execution_providers()
    assert real_name in _VALID_PROVIDERS
    assert "CPUExecutionProvider" in real_providers


def test_letterbox_bgr_shape_dtype_range_and_padding() -> None:
    frame = np.full((360, 640, 3), 255, dtype=np.uint8)
    blob, scale, (pad_x, pad_y) = letterbox_bgr(frame, input_size=640)

    assert blob.shape == (1, 3, 640, 640)
    assert blob.dtype == np.float32
    assert blob.flags["C_CONTIGUOUS"] is True
    assert float(blob.min()) >= 0.0
    assert float(blob.max()) <= 1.0
    assert scale == pytest.approx(1.0)
    assert (pad_x, pad_y) == pytest.approx((0.0, 140.0))
    assert float(blob[0, 0, 0, 0]) == pytest.approx(114.0 / 255.0, abs=1e-4)
    assert float(blob[0, 0, 320, 320]) == pytest.approx(1.0, abs=1e-4)


def test_letterbox_bgr_uses_inter_area_when_downscaling() -> None:
    frame = _make_checkerboard(1080, 1920, cell=1)
    blob, scale, (pad_x, pad_y) = letterbox_bgr(frame, input_size=640)

    assert scale == pytest.approx(640 / 1920)
    assert (pad_x, pad_y) == pytest.approx((0.0, 140.0))

    active = blob[0, :, 140:500, :]
    expected_area = (
        np.transpose(
            cv2.cvtColor(
                cv2.resize(frame, (640, 360), interpolation=cv2.INTER_AREA),
                cv2.COLOR_BGR2RGB,
            ),
            (2, 0, 1),
        ).astype(np.float32)
        / 255.0
    )
    expected_linear = (
        np.transpose(
            cv2.cvtColor(
                cv2.resize(frame, (640, 360), interpolation=cv2.INTER_LINEAR),
                cv2.COLOR_BGR2RGB,
            ),
            (2, 0, 1),
        ).astype(np.float32)
        / 255.0
    )

    assert np.allclose(active, expected_area, atol=1e-6)
    assert not np.allclose(active, expected_linear, atol=1e-3)


def test_infer_static_square_input_size() -> None:
    assert _infer_static_square_input_size([1, 3, 960, 960]) == 960
    assert _infer_static_square_input_size([1, 3, 640, 640]) == 640
    assert _infer_static_square_input_size([1, 3, "h", "w"]) == 640
    assert _infer_static_square_input_size([1, 3, 480, 640]) == 640
    assert _infer_static_square_input_size([1, 960, 960]) == 640
    assert _infer_static_square_input_size([1, 3, 0, 0]) == 640
    assert _infer_static_square_input_size([1, 3, True, True]) == 640
    assert _infer_static_square_input_size(None) == 640


def test_nms_xyxy_empty_and_suppression() -> None:
    assert nms_xyxy(np.empty((0, 4), dtype=np.float32), np.empty((0,), dtype=np.float32)) == []

    boxes = np.array(
        [
            [0.10, 0.10, 0.50, 0.50],
            [0.12, 0.12, 0.52, 0.52],
            [0.70, 0.70, 0.90, 0.90],
        ],
        dtype=np.float32,
    )
    scores = np.array([0.60, 0.90, 0.80], dtype=np.float32)

    assert nms_xyxy(boxes, scores, iou_threshold=0.45) == [1, 2]


@pytest.mark.parametrize("transpose", [False, True])
def test_decode_yolo_output_both_layouts(transpose: bool) -> None:
    # 5 anchors with 84 channels (4 box + 80 COCO classes)
    anchors = np.zeros((5, 84), dtype=np.float32)

    # Anchor 0: car (class 2), lower score, overlaps anchor 1
    anchors[0, :4] = [320.0, 320.0, 120.0, 80.0]
    anchors[0, 4 + 2] = 0.60

    # Anchor 1: car (class 2), higher score, overlaps anchor 0
    anchors[1, :4] = [324.0, 322.0, 120.0, 80.0]
    anchors[1, 4 + 2] = 0.90

    # Anchor 2: person (class 0)
    anchors[2, :4] = [100.0, 300.0, 60.0, 140.0]
    anchors[2, 4 + 0] = 0.85

    # Anchor 3: dog (class 16), must be dropped
    anchors[3, :4] = [500.0, 360.0, 80.0, 60.0]
    anchors[3, 4 + 16] = 0.95

    # Anchor 4: low-confidence truck (class 7), must be dropped
    anchors[4, :4] = [420.0, 340.0, 100.0, 90.0]
    anchors[4, 4 + 7] = 0.10

    raw = anchors.T[np.newaxis, ...] if not transpose else anchors[np.newaxis, ...]
    expected_shape = (1, 5, 84) if transpose else (1, 84, 5)
    assert raw.shape == expected_shape

    vehicles, persons = decode_yolo_output(
        raw,
        orig_shape=(720, 1280),
        input_size=640,
        scale=0.5,
        pad_xy=(0.0, 140.0),
        conf_threshold=0.25,
        iou_threshold=0.45,
    )

    assert len(vehicles) == 1
    car = vehicles[0]
    assert car.label == "car"
    assert car.confidence == pytest.approx(0.90, abs=1e-4)
    assert 0.0 <= car.bbox.x1 < car.bbox.x2 <= 1.0
    assert 0.0 <= car.bbox.y1 < car.bbox.y2 <= 1.0
    assert car.bbox.x1 == pytest.approx((264.0 / 0.5) / 1280.0, abs=1e-3)
    assert car.bbox.y1 == pytest.approx(((282.0 - 140.0) / 0.5) / 720.0, abs=1e-3)

    assert len(persons) == 1
    person = persons[0]
    assert 0.0 <= person.x1 < person.x2 <= 1.0
    assert 0.0 <= person.y1 < person.y2 <= 1.0


def test_null_detector_contract() -> None:
    detector = NullDetector(provider="CPU")
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    detections = detector.detect(frame)

    assert detector.provider == "CPU"
    assert isinstance(detections, FrameDetections)
    assert detections == FrameDetections(vehicles=(), persons=(), inference_ms=0.0)
    detector.close()


def test_anonymize_frame_blurs_plates_and_faces_without_mutating_original() -> None:
    frame = np.full((720, 1280, 3), 120, dtype=np.uint8)
    vehicle = VehicleDetection(
        label="car",
        confidence=0.92,
        bbox=NormalizedBBox(x1=0.10, y1=0.20, x2=0.40, y2=0.70),
    )
    person = NormalizedBBox(x1=0.60, y1=0.15, x2=0.75, y2=0.65)

    plate_rois = compute_plate_regions([vehicle], frame_width=1280, frame_height=720)
    face_rois = compute_face_regions([person], frame_width=1280, frame_height=720)
    assert len(plate_rois) == 1
    assert len(face_rois) == 1

    px1, py1, px2, py2 = plate_rois[0]
    fx1, fy1, fx2, fy2 = face_rois[0]
    bg_roi = (1000, 500, 1180, 650)

    frame[py1:py2, px1:px2] = _make_checkerboard(py2 - py1, px2 - px1)
    frame[fy1:fy2, fx1:fx2] = _make_checkerboard(fy2 - fy1, fx2 - fx1)
    frame[bg_roi[1] : bg_roi[3], bg_roi[0] : bg_roi[2]] = _make_checkerboard(
        bg_roi[3] - bg_roi[1], bg_roi[2] - bg_roi[0]
    )

    original_copy = frame.copy()
    plate_var_before = _laplacian_variance(frame[py1:py2, px1:px2])
    face_var_before = _laplacian_variance(frame[fy1:fy2, fx1:fx2])

    anonymized = anonymize_frame_in_memory(frame, [vehicle], [person])

    assert np.array_equal(frame, original_copy)
    plate_var_after = _laplacian_variance(anonymized[py1:py2, px1:px2])
    face_var_after = _laplacian_variance(anonymized[fy1:fy2, fx1:fx2])
    assert plate_var_after < plate_var_before * 0.1
    assert face_var_after < face_var_before * 0.1
    assert np.array_equal(
        anonymized[bg_roi[1] : bg_roi[3], bg_roi[0] : bg_roi[2]],
        original_copy[bg_roi[1] : bg_roi[3], bg_roi[0] : bg_roi[2]],
    )


def test_anonymize_frame_handles_tiny_roi() -> None:
    frame = np.full((10, 10, 3), 180, dtype=np.uint8)
    tiny_vehicle = VehicleDetection(
        label="car",
        confidence=0.8,
        bbox=NormalizedBBox(x1=0.1, y1=0.1, x2=0.15, y2=0.15),
    )
    tiny_person = NormalizedBBox(x1=0.5, y1=0.5, x2=0.55, y2=0.55)
    out = anonymize_frame_in_memory(frame, [tiny_vehicle], [tiny_person])
    assert out.shape == frame.shape
    assert out.dtype == frame.dtype


def test_build_anonymized_snapshot_payload_matches_schema() -> None:
    schema_doc = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    snapshot_schema = {
        "$schema": schema_doc["$schema"],
        "$defs": schema_doc["$defs"],
        "$ref": "#/$defs/AnonymizedSnapshotPayload",
    }
    validator = jsonschema.Draft202012Validator(snapshot_schema)

    rng = np.random.default_rng(42)
    frame = rng.integers(0, 256, size=(720, 1280, 3), dtype=np.uint8)
    vehicle = VehicleDetection(
        label="car",
        confidence=0.9,
        bbox=NormalizedBBox(x1=0.2, y1=0.3, x2=0.5, y2=0.8),
    )
    person = NormalizedBBox(x1=0.7, y1=0.2, x2=0.85, y2=0.7)

    payload = build_anonymized_snapshot_payload(
        frame,
        [vehicle],
        [person],
        snapshot_id="snap-001",
        captured_at="2026-12-24T12:00:00Z",
    )

    validator.validate(payload)
    assert payload["anonymized"] is True
    assert payload["mime_type"] == "image/jpeg"
    assert len(payload["image_base64"]) <= MAX_SNAPSHOT_BASE64_LEN

    raw_bytes = base64.b64decode(payload["image_base64"], validate=True)
    assert raw_bytes.startswith(b"\xff\xd8\xff")
    assert len(raw_bytes) <= MAX_SNAPSHOT_BYTES


def test_encode_jpeg_bounded_respects_max_height_and_max_bytes() -> None:
    rng = np.random.default_rng(7)
    tall_frame = rng.integers(0, 256, size=(1080, 1920, 3), dtype=np.uint8)

    jpeg_height = encode_jpeg_bounded(tall_frame, max_bytes=MAX_SNAPSHOT_BYTES, max_height=720)
    assert jpeg_height.startswith(b"\xff\xd8\xff")
    decoded = cv2.imdecode(np.frombuffer(jpeg_height, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None
    assert decoded.shape[0] <= 720

    tight_limit = 20 * 1024
    jpeg_small = encode_jpeg_bounded(tall_frame, max_bytes=tight_limit, max_height=720)
    assert jpeg_small.startswith(b"\xff\xd8\xff")
    assert len(jpeg_small) <= tight_limit


def test_to_ascii_label_normalizes_and_truncates() -> None:
    assert _to_ascii_label("A-01") == "A-01"
    assert _to_ascii_label("Đường Trước 1") == "Duong Truoc 1"
    assert _to_ascii_label("đỗ   xe\t cấm") == "do xe cam"
    assert _to_ascii_label("") == "NO_PARKING"
    assert _to_ascii_label("   ") == "NO_PARKING"
    assert _to_ascii_label(None) == "NO_PARKING"
    assert _to_ascii_label("12345678901234567890123 456") == "12345678901234567890123"
    long_label = "ZONE-" + "X" * 30
    normalized = _to_ascii_label(long_label)
    assert len(normalized) == 24
    assert normalized == ("ZONE-" + "X" * 19)


def test_annotate_violation_regions_draws_overlays_without_mutating_or_unblurring() -> None:
    frame = np.full((720, 1280, 3), 120, dtype=np.uint8)
    vehicle = VehicleDetection(
        label="car",
        confidence=0.95,
        bbox=NormalizedBBox(x1=0.25, y1=0.30, x2=0.55, y2=0.75),
    )
    zone_polygon = ((0.20, 0.55), (0.60, 0.55), (0.60, 0.85), (0.20, 0.85))

    px1, py1, px2, py2 = compute_plate_regions([vehicle], frame_width=1280, frame_height=720)[0]
    frame[py1:py2, px1:px2] = _make_checkerboard(py2 - py1, px2 - px1)
    plate_var_raw = _laplacian_variance(frame[py1:py2, px1:px2])

    anonymized = anonymize_frame_in_memory(frame, [vehicle], [])
    anonymized_copy = anonymized.copy()

    annotated = annotate_violation_regions(
        anonymized,
        zone_polygon,
        [vehicle.bbox],
        label_text="Đường A-01",
    )

    assert np.array_equal(anonymized, anonymized_copy)
    assert annotated.shape == anonymized.shape

    amber_bgr = np.array([11, 158, 245], dtype=np.uint8)
    red_bgr = np.array([68, 68, 239], dtype=np.uint8)
    dark_bgr = np.array([42, 23, 15], dtype=np.uint8)
    white_bgr = np.array([248, 250, 252], dtype=np.uint8)

    top_edge_y = int(round(0.55 * 720))
    top_edge_row = annotated[top_edge_y, int(round(0.22 * 1280)) : int(round(0.58 * 1280))]
    amber_edge_hits = np.all(np.abs(top_edge_row.astype(np.int16) - amber_bgr) <= 5, axis=1)
    assert int(amber_edge_hits.sum()) > 20
    assert int((~amber_edge_hits).sum()) > 20

    interior_pixel = annotated[int(round(0.80 * 720)), int(round(0.22 * 1280))]
    expected_fill = np.round(0.14 * amber_bgr + 0.86 * np.array([120, 120, 120])).astype(np.uint8)
    assert np.all(np.abs(interior_pixel.astype(np.int16) - expected_fill) <= 2)

    bbox_top_y = int(round(0.30 * 720))
    bbox_top_row = annotated[bbox_top_y, int(round(0.26 * 1280)) : int(round(0.54 * 1280))]
    red_hits = np.all(np.abs(bbox_top_row.astype(np.int16) - red_bgr) <= 5, axis=1)
    assert int(red_hits.mean() * 100) >= 95

    badge_band = annotated[
        top_edge_y - 60 : top_edge_y - 2,
        int(round(0.25 * 1280)) : int(round(0.55 * 1280)),
    ]
    assert bool(np.any(np.all(np.abs(badge_band.astype(np.int16) - dark_bgr) <= 5, axis=2)))
    assert bool(np.any(np.all(np.abs(badge_band.astype(np.int16) - amber_bgr) <= 5, axis=2)))
    assert bool(np.any(np.all(np.abs(badge_band.astype(np.int16) - white_bgr) <= 15, axis=2)))

    inset_plate = annotated[py1 + 20 : py2 - 20, px1 + 20 : px2 - 20]
    assert _laplacian_variance(inset_plate) < plate_var_raw * 0.1

    top_clamped = annotate_violation_regions(
        anonymized,
        ((0.0, 0.0), (0.3, 0.0), (0.3, 0.2), (0.0, 0.2)),
        [],
        label_text="TOP-01",
    )
    assert top_clamped.shape == anonymized.shape


def test_build_anonymized_snapshot_payload_with_violation_overlay() -> None:
    schema_doc = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    snapshot_schema = {
        "$schema": schema_doc["$schema"],
        "$defs": schema_doc["$defs"],
        "$ref": "#/$defs/AnonymizedSnapshotPayload",
    }
    validator = jsonschema.Draft202012Validator(snapshot_schema)

    frame = np.full((720, 1280, 3), 110, dtype=np.uint8)
    vehicle = VehicleDetection(
        label="car",
        confidence=0.91,
        bbox=NormalizedBBox(x1=0.25, y1=0.30, x2=0.55, y2=0.75),
    )
    person = NormalizedBBox(x1=0.70, y1=0.20, x2=0.82, y2=0.65)
    zone_polygon = ((0.20, 0.58), (0.60, 0.58), (0.60, 0.84), (0.20, 0.84))

    px1, py1, px2, py2 = compute_plate_regions([vehicle], frame_width=1280, frame_height=720)[0]
    frame[py1:py2, px1:px2] = _make_checkerboard(py2 - py1, px2 - px1)
    plate_var_raw = _laplacian_variance(frame[py1:py2, px1:px2])

    plain_payload = build_anonymized_snapshot_payload(
        frame,
        [vehicle],
        [person],
        snapshot_id="snap-plain",
        captured_at="2026-12-24T12:00:00Z",
    )
    annotated_payload = build_anonymized_snapshot_payload(
        frame,
        [vehicle],
        [person],
        snapshot_id="snap-annotated",
        captured_at="2026-12-24T12:00:00Z",
        violation_zone_polygon=zone_polygon,
        offending_bboxes=[vehicle.bbox],
        violation_label="A-01",
    )

    validator.validate(annotated_payload)
    assert annotated_payload["anonymized"] is True
    assert annotated_payload["mime_type"] == "image/jpeg"
    assert len(annotated_payload["image_base64"]) <= MAX_SNAPSHOT_BASE64_LEN

    raw_plain = base64.b64decode(plain_payload["image_base64"], validate=True)
    raw_annotated = base64.b64decode(annotated_payload["image_base64"], validate=True)
    assert raw_annotated.startswith(b"\xff\xd8\xff")
    assert len(raw_annotated) <= MAX_SNAPSHOT_BYTES
    assert raw_annotated != raw_plain

    img_plain = cv2.imdecode(np.frombuffer(raw_plain, dtype=np.uint8), cv2.IMREAD_COLOR)
    img_annotated = cv2.imdecode(np.frombuffer(raw_annotated, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert img_plain is not None and img_annotated is not None
    assert float(np.mean(np.abs(img_annotated.astype(np.int16) - img_plain.astype(np.int16)))) > 0.5

    inset_plate = img_annotated[py1 + 25 : py2 - 25, px1 + 25 : px2 - 25]
    assert _laplacian_variance(inset_plate) < plate_var_raw * 0.1


def test_annotate_violation_regions_anchors_badge_near_top_vertices_on_slanted_polygon() -> None:
    frame = np.full((720, 1280, 3), 120, dtype=np.uint8)
    slanted_polygon = ((0.15, 0.85), (0.25, 0.85), (0.86, 0.20), (0.80, 0.20))

    annotated = annotate_violation_regions(
        frame,
        slanted_polygon,
        [],
        label_text="A-01",
    )

    dark_bgr = np.array([42, 23, 15], dtype=np.uint8)
    top_y = int(round(0.20 * 720))
    band_top = max(0, top_y - 60)
    band_bottom = max(band_top + 1, top_y - 2)

    near_top_vertices = annotated[band_top:band_bottom, 900:1220]
    near_bbox_center = annotated[band_top:band_bottom, 550:740]

    assert bool(np.any(np.all(np.abs(near_top_vertices.astype(np.int16) - dark_bgr) <= 5, axis=2)))
    assert not bool(
        np.any(np.all(np.abs(near_bbox_center.astype(np.int16) - dark_bgr) <= 5, axis=2))
    )


def test_letterbox_bgr_handles_grayscale_and_bgra_and_rejects_invalid_shapes() -> None:
    gray = np.full((240, 320), 200, dtype=np.uint8)
    blob_gray, scale_gray, (pad_x_g, pad_y_g) = letterbox_bgr(gray, input_size=640)
    assert blob_gray.shape == (1, 3, 640, 640)
    assert blob_gray.dtype == np.float32
    assert scale_gray == pytest.approx(2.0)
    assert (pad_x_g, pad_y_g) == pytest.approx((0.0, 80.0))
    assert float(blob_gray[0, 0, 320, 320]) == pytest.approx(200.0 / 255.0, abs=1e-3)

    bgra = np.full((360, 640, 4), 180, dtype=np.uint8)
    bgra[:, :, 3] = 255
    blob_bgra, scale_bgra, (pad_x_b, pad_y_b) = letterbox_bgr(bgra, input_size=640)
    assert blob_bgra.shape == (1, 3, 640, 640)
    assert blob_bgra.dtype == np.float32
    assert scale_bgra == pytest.approx(1.0)
    assert (pad_x_b, pad_y_b) == pytest.approx((0.0, 140.0))

    for bad_frame in (
        np.empty((0, 0), dtype=np.uint8),
        np.empty((0, 10, 3), dtype=np.uint8),
        np.zeros((10, 10, 2), dtype=np.uint8),
        np.zeros((1, 10, 10, 3), dtype=np.uint8),
    ):
        with pytest.raises(ValueError):
            letterbox_bgr(bad_frame, input_size=640)


def test_onnx_yolo_detector_casts_blob_to_float16_for_fp16_model(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pytest.TempPathFactory,
) -> None:
    seen_dtypes: list[np.dtype[np.generic]] = []

    class _FakeInputMeta:
        name = "images"
        shape = [1, 3, 640, 640]
        type = "tensor(float16)"

    class _FakeSession:
        def __init__(
            self,
            _model_path: str,
            providers: list[str],
            sess_options: object = None,
        ) -> None:
            self._providers = providers
            self._sess_options = sess_options

        def get_providers(self) -> list[str]:
            return ["CPUExecutionProvider"]

        def get_inputs(self) -> list[_FakeInputMeta]:
            return [_FakeInputMeta()]

        def run(self, _outputs: object, feed: dict[str, np.ndarray]) -> list[np.ndarray]:
            blob = feed["images"]
            seen_dtypes.append(blob.dtype)
            return [np.zeros((1, 84, 5), dtype=np.float16)]

    monkeypatch.setattr("apps.cv_worker.detector.ort.InferenceSession", _FakeSession)
    monkeypatch.setattr(
        "apps.cv_worker.detector.select_execution_providers",
        lambda: (["CPUExecutionProvider"], "CPU"),
    )
    monkeypatch.delenv("APP_WORKER_CPU_MEM_ARENA", raising=False)
    monkeypatch.setenv("APP_WORKER_INTRA_THREADS", "4")

    detector = OnnxYoloDetector(model_path=tmp_path / "fp16.onnx")  # type: ignore[operator]
    assert detector._session is not None
    sess_opts = detector._session._sess_options  # type: ignore[attr-defined]
    assert sess_opts is not None
    assert sess_opts.inter_op_num_threads == 1
    assert sess_opts.intra_op_num_threads == 4
    assert sess_opts.enable_cpu_mem_arena is False
    assert sess_opts.enable_mem_reuse is True
    assert sess_opts.enable_mem_pattern is True
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    result = detector.detect(frame)

    assert seen_dtypes == [np.dtype(np.float16)]
    assert result.vehicles == ()
    assert result.persons == ()
    detector.close()


def test_build_session_options_cpu_mem_arena_defaults_off_and_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("APP_WORKER_CPU_MEM_ARENA", raising=False)
    monkeypatch.delenv("APP_WORKER_INTRA_THREADS", raising=False)

    default_opts = _build_session_options()
    assert default_opts.enable_cpu_mem_arena is False
    assert default_opts.enable_mem_reuse is True
    assert default_opts.enable_mem_pattern is True
    assert default_opts.inter_op_num_threads == 1

    for truthy in ("1", "true", "TRUE", "yes", "on"):
        monkeypatch.setenv("APP_WORKER_CPU_MEM_ARENA", truthy)
        opts = _build_session_options()
        assert opts.enable_cpu_mem_arena is True
        assert opts.enable_mem_reuse is True
        assert opts.enable_mem_pattern is True

    for falsy in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("APP_WORKER_CPU_MEM_ARENA", falsy)
        opts = _build_session_options()
        assert opts.enable_cpu_mem_arena is False


def test_build_session_options_ort_spinning_defaults_off_and_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("APP_WORKER_ORT_SPINNING", raising=False)
    default_opts = _build_session_options()
    assert default_opts.get_session_config_entry("session.intra_op.allow_spinning") == "0"
    assert default_opts.get_session_config_entry("session.inter_op.allow_spinning") == "0"

    for truthy in ("1", "true", "TRUE", "yes", "on"):
        monkeypatch.setenv("APP_WORKER_ORT_SPINNING", truthy)
        opts = _build_session_options()
        assert opts.get_session_config_entry("session.intra_op.allow_spinning") == "1"
        assert opts.get_session_config_entry("session.inter_op.allow_spinning") == "1"

    for falsy in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("APP_WORKER_ORT_SPINNING", falsy)
        opts = _build_session_options()
        assert opts.get_session_config_entry("session.intra_op.allow_spinning") == "0"
        assert opts.get_session_config_entry("session.inter_op.allow_spinning") == "0"


def test_decode_yolo_output_applies_class_agnostic_vehicle_nms_but_keeps_person() -> None:
    anchors = np.zeros((3, 84), dtype=np.float32)

    # Same vehicle predicted as both car (0.88) and truck (0.76) with high IoU overlap.
    anchors[0, :4] = [320.0, 320.0, 140.0, 90.0]
    anchors[0, 4 + 2] = 0.88

    anchors[1, :4] = [322.0, 321.0, 138.0, 88.0]
    anchors[1, 4 + 7] = 0.76

    # Overlapping person box must remain isolated for privacy blurring.
    anchors[2, :4] = [320.0, 320.0, 140.0, 90.0]
    anchors[2, 4 + 0] = 0.82

    raw = anchors.T[np.newaxis, ...]
    vehicles, persons = decode_yolo_output(
        raw,
        orig_shape=(720, 1280),
        input_size=640,
        scale=0.5,
        pad_xy=(0.0, 140.0),
        conf_threshold=0.25,
        iou_threshold=0.45,
    )

    assert len(vehicles) == 1
    assert vehicles[0].label == "car"
    assert vehicles[0].confidence == pytest.approx(0.88, abs=1e-4)
    assert len(persons) == 1


def test_onnx_yolo_detector_falls_back_to_cpu_on_cuda_error_and_rejects_detect_after_close(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pytest.TempPathFactory,
) -> None:
    attempted_providers: list[list[str]] = []

    class _FakeInputMeta:
        name = "images"
        shape = [1, 3, 640, 640]
        type = "tensor(float32)"

    class _FallbackSession:
        def __init__(
            self,
            _model_path: str,
            providers: list[str],
            sess_options: object = None,
        ) -> None:
            self._sess_options = sess_options
            attempted_providers.append(list(providers))
            if "CUDAExecutionProvider" in providers:
                raise RuntimeError("CUDA driver unavailable")

        def get_providers(self) -> list[str]:
            return ["CPUExecutionProvider"]

        def get_inputs(self) -> list[_FakeInputMeta]:
            return [_FakeInputMeta()]

        def run(self, _outputs: object, _feed: dict[str, np.ndarray]) -> list[np.ndarray]:
            return [np.zeros((1, 84, 2), dtype=np.float32)]

    monkeypatch.setattr("apps.cv_worker.detector.ort.InferenceSession", _FallbackSession)
    monkeypatch.setattr(
        "apps.cv_worker.detector.select_execution_providers",
        lambda: (["CUDAExecutionProvider", "CPUExecutionProvider"], "CUDA"),
    )

    detector = OnnxYoloDetector(model_path=tmp_path / "model.onnx")  # type: ignore[operator]
    assert detector.provider == "CPU"
    assert attempted_providers == [
        ["CUDAExecutionProvider", "CPUExecutionProvider"],
        ["CPUExecutionProvider"],
    ]

    detector.close()
    with pytest.raises(RuntimeError, match="closed"):
        detector.detect(np.zeros((360, 640, 3), dtype=np.uint8))


def test_privacy_handles_grayscale_and_bgra_frames_and_caps_blur_kernel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vehicle = VehicleDetection(
        label="car",
        confidence=0.95,
        bbox=NormalizedBBox(x1=0.05, y1=0.05, x2=0.95, y2=0.95),
    )
    zone_polygon = ((0.1, 0.5), (0.9, 0.5), (0.9, 0.9), (0.1, 0.9))

    gray = np.full((360, 640), 140, dtype=np.uint8)
    bgra = np.full((360, 640, 4), 160, dtype=np.uint8)
    bgra[:, :, 3] = 255

    for frame in (gray, bgra):
        anon = anonymize_frame_in_memory(frame, [vehicle], [])
        assert anon.shape == (360, 640, 3)

        annotated = annotate_violation_regions(frame, zone_polygon, [vehicle.bbox], label_text="NP")
        assert annotated.shape == (360, 640, 3)

        payload = build_anonymized_snapshot_payload(
            frame,
            [vehicle],
            [],
            snapshot_id="snap-fmt",
            captured_at="2026-12-25T10:00:00Z",
            violation_zone_polygon=zone_polygon,
            offending_bboxes=[vehicle.bbox],
            violation_label="NP",
        )
        raw = base64.b64decode(payload["image_base64"], validate=True)
        assert raw.startswith(b"\xff\xd8\xff")

    # Large vehicle ROI on 1080p frame must cap GaussianBlur kernel to _MAX_BLUR_KERNEL.
    large_frame = _make_checkerboard(1080, 1920, cell=4)
    seen_kernels: list[tuple[int, int]] = []
    real_blur = cv2.GaussianBlur

    def _spy_blur(src: np.ndarray, ksize: tuple[int, int], *args: object, **kwargs: object) -> Any:
        seen_kernels.append(ksize)
        return real_blur(src, ksize, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr("apps.cv_worker.privacy.cv2.GaussianBlur", _spy_blur)
    px1, py1, px2, py2 = compute_plate_regions([vehicle], frame_width=1920, frame_height=1080)[0]
    var_before = _laplacian_variance(large_frame[py1:py2, px1:px2])
    blurred = anonymize_frame_in_memory(large_frame, [vehicle], [])
    var_after = _laplacian_variance(blurred[py1:py2, px1:px2])

    assert seen_kernels
    assert all(kw <= _MAX_BLUR_KERNEL and kh <= _MAX_BLUR_KERNEL for kw, kh in seen_kernels)
    assert var_after < var_before * 0.1
