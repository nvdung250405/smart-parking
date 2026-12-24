"""Offline AI training, ONNX export, NFR evaluation, and synthetic video fixtures.

This package is strictly isolated from the runtime backend and desktop packages
(see ``training/README.md`` and ``docs/adr/``). Do not add heavy training
dependencies such as ``torch`` or ``ultralytics`` to runtime ``pyproject.toml``.
"""

__all__ = [
    "eval_nfr",
    "export_onnx",
    "synthetic_fixture",
]
