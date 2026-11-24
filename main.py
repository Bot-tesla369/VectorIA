#!/usr/bin/env python3
"""VectorIA — plataforma local de orquestación multiagente."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vectoria.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
