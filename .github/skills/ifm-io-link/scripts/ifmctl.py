"""Run the installed IFM connector without depending on the working directory."""

from ifm_connector.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
