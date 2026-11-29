"""Download the speech models listed in models.lock and verify every file (size + sha256).

    python fetch_models.py /srv/speech-models      (run while building the speech image)

Any mismatch stops the build and removes the partial file. At runtime the container has no
network, so models can only come from this verified step."""

import hashlib
import sys
import urllib.request
from pathlib import Path

LOCK = Path(__file__).with_name("models.lock")


def main(target: str) -> None:
    root = Path(target)
    entries = [line.split("  ") for line in LOCK.read_text().splitlines()
               if line.strip() and not line.startswith("#")]  # fmt: skip
    for rel, digest, size, url in entries:
        if ".." in Path(rel).parts or Path(rel).is_absolute():
            raise SystemExit(f"refusing path {rel!r}")
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not url.startswith(("https://huggingface.co/csukuangfj/",
                               "https://github.com/k2-fsa/sherpa-onnx/")):  # fmt: skip
            raise SystemExit(f"unexpected source for {rel}")
        with urllib.request.urlopen(url, timeout=120) as res:  # noqa: S310 - https, pinned
            data = res.read(int(size) + 1)
        if len(data) != int(size) or hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f"checksum mismatch for {rel}")
        dest.write_bytes(data)
    print(f"speech models: {len(entries)} files verified")


if __name__ == "__main__":
    main(sys.argv[1])
