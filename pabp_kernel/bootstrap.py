"""Extension factory: wires kernel and slices into a pig_sdk.Extension."""
from __future__ import annotations

import pig_sdk

from .runtime import Runtime
from .wiring import wire_extension


def create_extension(name: str) -> pig_sdk.Extension:
    ext = pig_sdk.Extension(name)
    wire_extension(ext, Runtime(ext))
    return ext

