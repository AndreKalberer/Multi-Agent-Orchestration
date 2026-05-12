"""Allows `py -m dashboard` (or `python -m dashboard`) to launch the server."""
import sys

from dashboard.server import main

if __name__ == "__main__":
    sys.exit(main())
