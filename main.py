"""
main.py
=======

Project-level entry point for AI Thumbnail Studio.
Delegates execution to TAI CLI main interface.
"""

import sys
from modules.cli import main

if __name__ == "__main__":
    sys.exit(main())
