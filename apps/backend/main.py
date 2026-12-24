"""Backend application entry point stub."""

from __future__ import annotations

from fastapi import FastAPI

APP_TITLE = "Smart Parking Local API"


def create_app() -> FastAPI:
    """Create the base FastAPI application without business routes yet."""
    return FastAPI(title=APP_TITLE)
