"""Entry point for Vercel. Everything else is in src/pyvault/vercel_app.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from pyvault.vercel_app import create_app  # noqa: E402

app = create_app()
