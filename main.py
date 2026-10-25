"""ASGI entrypoint for hosting platforms (Vercel detects `app` in a root main.py).

Locally, `python -m dontblunder serve` is simpler.
"""
from dontblunder.app import create_app

app = create_app()
