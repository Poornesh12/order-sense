"""python -m evals — see evals/harness/cli.py for the options."""

import asyncio
import sys

from evals.harness.cli import main

sys.exit(asyncio.run(main(sys.argv[1:])))
