"""Launch entrypoint for `python -m desktop`."""
from .ui import DevHiveDesktopApp


def main() -> None:
    app = DevHiveDesktopApp()
    app.run()


if __name__ == "__main__":
    main()
