import sys

if sys.version_info < (3, 15):
    raise SystemExit("Cadence requires Python 3.15 or newer.")

try:
    from cadence.cli import main
except ModuleNotFoundError as error:
    if error.name not in {"pydantic", "pydantic_core"}:
        raise
    raise SystemExit(
        "Missing Pydantic. Run 'uv sync --locked' and use .venv/bin/python3."
    ) from None

raise SystemExit(main())
