"""pig-agy-bridge — Python PiG extension composition root."""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import pig_sdk  # noqa: E402

from bridge_kernel.bootstrap import create_extension  # noqa: E402

EXTENSION_NAME = "pig-agy-bridge"


def new_extension() -> pig_sdk.Extension:
    """PiG extension factory (return annotation is required by the host)."""
    return create_extension(EXTENSION_NAME)
