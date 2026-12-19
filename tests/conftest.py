"""Load the integration's pure modules without Home Assistant."""

import sys
import types
from pathlib import Path

_package = types.ModuleType("smart_scale_enhanced")
_package.__path__ = [
    str(Path(__file__).parent.parent / "custom_components" / "smart_scale_enhanced")
]
sys.modules.setdefault("smart_scale_enhanced", _package)
