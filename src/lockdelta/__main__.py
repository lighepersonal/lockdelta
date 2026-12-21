"""Allow running lockdelta via `python -m lockdelta`."""

from __future__ import annotations

from .cli import main

raise SystemExit(main())
