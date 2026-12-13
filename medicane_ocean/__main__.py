"""``python -m medicane_ocean`` is the same command as ``medicane``."""
import sys

from .cli import main

sys.exit(main())
