import argparse
import sys
from src.backend.server import launch_desktop_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Barem — Pazaryeri Kâr ve Kargo Baremi Denetçisi")
    parser.add_argument("--headless-port", type=int, default=None, help="Arayüz penceresi açmadan test sunucusu başlat")
    args = parser.parse_args()
    launch_desktop_app(headless_test_port=args.headless_port)


if __name__ == "__main__":
    main()
