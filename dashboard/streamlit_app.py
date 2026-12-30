"""Entry point for Streamlit Community Cloud.

The cloud installs the requirements file next to the entry point, so this folder lets the hosted
dashboard skip the analysis stack (Docker, Locust, tree-sitter, ...) in the root requirements.txt.
"""

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
runpy.run_path(str(ROOT / "app.py"), run_name="__main__")
