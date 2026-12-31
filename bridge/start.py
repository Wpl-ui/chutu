"""Launch the stdio server from the installed application directory."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bridge.service import run

if __name__ == "__main__":
    run()
