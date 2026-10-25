import shutil
import os

import pytest

HAS_STOCKFISH = bool(
    os.environ.get("STOCKFISH_PATH") or shutil.which("stockfish") or os.path.exists("/usr/games/stockfish")
)
needs_stockfish = pytest.mark.skipif(not HAS_STOCKFISH, reason="stockfish not installed")
