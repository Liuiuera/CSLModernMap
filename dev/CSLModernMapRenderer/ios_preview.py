"""Share an existing CMM HTML export without building the Windows frontend."""
import argparse
from pathlib import Path

from csmodernmap.engine.phone_share import PhoneShare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", type=Path, help="CMM HTML export")
    parser.add_argument("address", help="This computer's private IPv4 address")
    args = parser.parse_args()
    if args.html.suffix.lower() != ".html" or not args.html.is_file():
        parser.error("Select a complete CMM HTML export.")
    try:
        share = PhoneShare(args.address)
        share.publish(args.html, args.html.stem)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    try:
        import segno
        print("CMM · 在 Safari 中添加到主屏幕", share.host)
        print("连接码", share.code, "按 Ctrl+C 结束。", flush=True)
        if sys.stdout.isatty():
            segno.make_qr(share.url, error="m").terminal(compact=True)
        while share.worker.is_alive():
            share.worker.join(.5)
        print(share.state)
    except KeyboardInterrupt:
        print("Cancelled")
    finally:
        share.cancel()


if __name__ == "__main__":
    main()
