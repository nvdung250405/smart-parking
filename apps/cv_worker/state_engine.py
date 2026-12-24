"""Pure deterministic zone state machine module (AI Sandwich core)."""

from __future__ import annotations

from typing import Literal

SlotStatus = Literal["EMPTY", "OCCUPIED", "UNKNOWN"]
