"""python -m evals [id-regex] [--dry-run]"""

import asyncio
import sys

from evals.harness import main

args = [a for a in sys.argv[1:] if a != "--dry-run"]
sys.exit(asyncio.run(main(args[0] if args else None, dry_run="--dry-run" in sys.argv)))
