"""Generate the synthetic test videos with ground truth: uv run python scripts/make_test_media.py [DIR]"""

import json
import sys
from pathlib import Path

from video_perception_mcp.synth import make_all

out = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/media")
truths = make_all(out)
print(json.dumps({k: ("written" if v else "skipped") for k, v in truths.items()}, indent=2))
