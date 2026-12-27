"""Per-game adapters. Importing this package registers every adapter."""

from pathlib import Path as _Path

from . import iw5  # noqa: F401

if (_Path(__file__).parent / "t4" / "__init__.py").is_file():
    from . import t4  # noqa: F401
