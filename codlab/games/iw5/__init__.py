"""Modern Warfare 3 (Infinity Ward IW5) support."""

from ... import modstore
from . import proficiencies
from .adapter import IW5Adapter  # noqa: F401

# Versions saved under the legacy proficiency list are upgraded cleanly on read.
modstore.PROFICIENCY_LISTS["iw5"] = (proficiencies.LIST_VERSION, proficiencies.read_saved)
