"""Compatibility entry point for uvicorn main:app."""
from app.main import APP_VERSION, app

__all__ = ["APP_VERSION", "app"]
