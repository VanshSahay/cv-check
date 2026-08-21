"""Allow running as ``python -m cybervidya_checker``."""

import sys

from cybervidya_checker.cli import main

if __name__ == "__main__":
    sys.exit(main())
