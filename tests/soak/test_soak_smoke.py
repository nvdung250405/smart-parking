"""Integration smoke test for the soak benchmark runner."""

from __future__ import annotations

import csv
from pathlib import Path

from apps.cv_worker.worker import is_process_alive
from scripts.benchmark.soak_test import run_soak_benchmark


def test_run_soak_benchmark_smoke_and_clean_shutdown(tmp_path: Path) -> None:
    out_dir = tmp_path / "soak"
    report = run_soak_benchmark(
        duration_sec=4.0,
        warmup_sec=1.0,
        cameras=1,
        sample_interval_sec=0.5,
        out_dir=out_dir,
        with_mjpeg=True,
    )

    report_path = out_dir / "soak_report.json"
    samples_path = out_dir / "soak_samples.csv"
    assert report_path.is_file()
    assert samples_path.is_file()
    assert report["metrics"]["crash_count"] == 0
    assert report["metrics"]["detector_mode"] == "null_fallback"
    assert report["metrics"]["sample_count"] >= 1
    assert report["metrics"]["mjpeg_enabled"] is True
    assert report["metrics"]["backend_final_rss_mb"] is not None
    assert report["metrics"]["backend_final_rss_mb"] > 15.0
    assert report["metrics"]["max_wal_size_mb"] >= 0.0

    with samples_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == report["metrics"]["sample_count"]

    worker_pids = {
        int(row["worker_pid"])
        for row in rows
        if row.get("worker_pid") not in (None, "")
    }
    for pid in worker_pids:
        assert not is_process_alive(pid), f"Orphan cv_worker pid={pid} still running"
