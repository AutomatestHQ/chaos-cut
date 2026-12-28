#!/usr/bin/env python3
"""CLI entrypoint forwarding to scripts/setup/export_portable_skills.py."""
import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).resolve().parent / "setup" / "export_portable_skills.py"), run_name="__main__")
