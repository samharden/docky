"""Offline diagnostics with a real sample render and no persisted answers."""

from .api import ROOT, health, worker
from .crypto import CryptoError
from .model import FL, propose


def main():
    try:
        print(health())
    except CryptoError as exc:
        print({"storage": False, "encryption_status": exc.public_message})
    source = (ROOT / "fixtures/12.915.pdf").read_bytes()
    info = worker("inspect", source)
    if info["hash"] != FL or info["pages"] != [0, 0, 17, 26]:
        raise SystemExit("Unexpected Form 12.915 fixture")
    data = worker("tests", source, info=info, spec=propose(info).model_dump())
    if len(data["cases"]) != 2 or any(c["issues"] for c in data["cases"]):
        raise SystemExit("Sample render check failed")
    print("PDF worker OK · 43 fields · 2 sample documents verified")


if __name__ == "__main__":
    main()
