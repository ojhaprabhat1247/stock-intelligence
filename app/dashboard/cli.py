"""CLI runner to launch the Stock Intelligence Dashboard Control Center."""
import argparse
import sys
import time

from .server import ControlCenterServer


def main(args_list: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.dashboard.cli",
        description="Launch the Stock Intelligence Interactive Dashboard & Control Center.",
    )
    parser.add_argument("--host", type=str, default="127.0.0.1", help="Host interface (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port to bind (default: 8000)")

    args = parser.parse_args(args_list)

    print("=" * 65)
    print("STOCK INTELLIGENCE — INTERACTIVE CONTROL CENTER")
    print("=" * 65)
    print(f"Dashboard URL : http://{args.host}:{args.port}/")
    print(f"REST API Root : http://{args.host}:{args.port}/api/status")
    print("Press Ctrl+C to terminate the dashboard server.")
    print("=" * 65)

    server = ControlCenterServer(host=args.host, port=args.port)
    server.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping dashboard server...")
        server.stop()
        return 0


if __name__ == "__main__":
    sys.exit(main())
