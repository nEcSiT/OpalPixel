#!/usr/bin/env python3

"""
Entry point for running the OpalPixel application.

Usage:
    python3 run.py                   # development (default)
    FLASK_ENV=production python3 run.py
"""

import os
import sys

# Auto-activate local virtual environment if invoked via system python
_venv_python = os.path.join(os.path.dirname(os.path.abspath(__file__)), "venv", "bin", "python3")
if sys.prefix == sys.base_prefix and os.path.isfile(_venv_python) and sys.executable != _venv_python:
    os.execv(_venv_python, [_venv_python] + sys.argv)

from dotenv import load_dotenv

load_dotenv()

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(debug=app.config.get("DEBUG", False))
