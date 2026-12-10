"""Make the regression fixtures shared with the explicit sweep suite importable."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
