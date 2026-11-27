"""Start the local ReportPrep API."""

import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="启动本地 ReportPrep API")
    parser.add_argument("--port", type=int, default=8791)
    options = parser.parse_args()
    uvicorn.run("reportprep.api.app:app", host="127.0.0.1", port=options.port)


if __name__ == "__main__":
    main()
