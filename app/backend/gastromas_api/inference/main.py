"""Run with uvicorn gastromas_api.inference.main:app --port 8001."""

from .api import create_app

app = create_app()
