# Double-click launcher for StateForge.
# Keeps config/error files next to this launcher and opens without a console window.
from pathlib import Path
import os
import runpy

APP_DIR = Path(__file__).resolve().parent
os.chdir(APP_DIR)
runpy.run_path(str(APP_DIR / "stateforge.py"), run_name="__main__")
