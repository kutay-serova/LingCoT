# =============================================================================
#  nllb_config.py, where the translator's settings file is and how it is written
#  Copyright (c) 2026 Kutay Serova  |  SPDX-License-Identifier: MIT
# =============================================================================
#  source/config/ is not in the repository: it holds only this file, which is
#  tuned to one computer. So a new install has no such folder, and whoever writes
#  the file has to create it. setup.py and corpus_optimize.py each had their own
#  write, and neither did (B-241). This is now the only one.
# =============================================================================

import json
from pathlib import Path

CONFIG_FILE = Path(__file__).resolve().parent / "config" / "annotator_config.json"


# @fn write_config_file
def write_config_file(config: dict, path: Path = CONFIG_FILE) -> None:
    """Write the settings as JSON, creating the folder first. Raises OSError."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
