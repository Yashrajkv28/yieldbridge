from __future__ import annotations

import sys
from pathlib import Path

API_SRC = Path(__file__).parents[1] / "src"
CONTRACTS_SRC = Path(__file__).parents[3] / "packages" / "contracts" / "src"
sys.path.insert(0, str(API_SRC))
sys.path.insert(0, str(CONTRACTS_SRC))

