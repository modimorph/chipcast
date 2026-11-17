def main() -> None:
    """Console entry point (`chipcast ...`): hands over to `chipcast.cli`."""
    from chipcast.cli import main as cli_main

    raise SystemExit(cli_main())
