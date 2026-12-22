import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mirum_terminal import use_backend  # noqa: E402

use_backend()
# The repo's shared Hypothesis profiles, loaded by path so ``backend/tests`` need not be a package here.
_spec = importlib.util.spec_from_file_location('hypothesis_profiles', ROOT / 'backend/tests/hypothesis_profiles.py')
profiles = importlib.util.module_from_spec(_spec)
sys.modules['hypothesis_profiles'] = profiles
_spec.loader.exec_module(profiles)
profiles.load()
