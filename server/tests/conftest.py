import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SERVER_ROOT.parent

sys.path.insert(0, str(SERVER_ROOT))

CONTRACTS_DIR = REPO_ROOT / "docs" / "contracts"
