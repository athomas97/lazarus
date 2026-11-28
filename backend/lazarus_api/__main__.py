"""Run the API: `uv run python -m lazarus_api [--fake] [--host 127.0.0.1] [--port 8000]`."""

import argparse

import uvicorn

from lazarus_api.app import create_app, env_flag


def main() -> None:
    parser = argparse.ArgumentParser(prog="lazarus_api")
    parser.add_argument("--fake", action="store_true", default=env_flag("LAZARUS_FAKE"),
                        help="run every AI backend on FakeBackend, no keys (or set LAZARUS_FAKE=1)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--frontend-dist", help="serve a built frontend (e.g. ../frontend/lazarus-frontend/dist)")
    args = parser.parse_args()
    uvicorn.run(create_app(fake=args.fake, frontend_dist=args.frontend_dist), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
