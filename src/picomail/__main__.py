"""Entry point for PicoMail."""

import sys


def main() -> int:
    """Main entry point for PicoMail application."""
    from picomail.app import run_app

    return run_app(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
