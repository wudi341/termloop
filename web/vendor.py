"""Extract pinned browser distributions from npm without executing package scripts."""

import base64
import hashlib
import io
import tarfile
from pathlib import Path
from urllib.request import urlopen

WEB = Path(__file__).resolve().parent


def fetch(name, version, integrity, files):
    url = f"https://registry.npmjs.org/@xterm/{name}/-/{name}-{version}.tgz"
    with urlopen(url, timeout=30) as response:
        data = response.read()
    if hashlib.sha512(data).digest() != base64.b64decode(integrity):
        raise ValueError(f"SHA-512 mismatch for {url}")

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as package:
        for source, target in files.items():
            with package.extractfile(f"package/{source}") as member:
                (WEB / target).write_bytes(member.read())


if __name__ == "__main__":
    fetch(
        "xterm",
        "6.0.0",
        "TQwDdQGtwwDt+2cgKDLn0IRaSxYu1tSUjgKarSDkUM0ZNiSRXFpjxEsvc/Zgc5kq5omJ+V0a8/kIM2WD3sMOYg==",
        {"lib/xterm.js": "xterm.js", "css/xterm.css": "xterm.css", "LICENSE": "LICENSE.xterm"},
    )
    fetch(
        "addon-fit",
        "0.11.0",
        "jYcgT6xtVYhnhgxh3QgYDnnNMYTcf8ElbxxFzX0IZo+vabQqSPAjC3c1wJrKB5E19VwQei89QCiZZP86DCPF7g==",
        {"lib/addon-fit.js": "fit.js", "LICENSE": "LICENSE.fit"},
    )
