import os
import sys
import tempfile
from pathlib import Path

# tests never touch the user's real data folder
os.environ["BASKET_COMPARE_HOME"] = tempfile.mkdtemp(prefix="basket-compare-test-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "shop" / "scripts"))
