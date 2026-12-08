"""Project-root paths shared by every module (data folders stay at the project root)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
