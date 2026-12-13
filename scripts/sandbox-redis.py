"""Install only the verified Redis executable from Redis' official Jammy package."""
import hashlib
import io
import os
import platform
import tarfile
import urllib.request
from pathlib import Path

import zstandard

VERSION = "8.12.2"
SHA = "8ea31c76de72a49006ea996637427f975b04e81fe1b0b83519270505aed21525"
URL = f"https://packages.redis.io/deb/pool/jammy/r/re/redis-server_{VERSION}-1rl1~jammy1_amd64.deb"


def install():
    if platform.machine() != "x86_64":
        raise RuntimeError("Set REDIS_URL on this architecture")
    with urllib.request.urlopen(URL, timeout=8) as stream:
        package = stream.read(12_000_000)
    if hashlib.sha256(package).hexdigest() != SHA:
        raise RuntimeError("Redis archive digest mismatch")
    offset = 8
    while offset < len(package):
        header = package[offset:offset + 60]
        length = int(header[48:58])
        offset += 60
        if header.startswith(b"data.tar.zst"):
            data = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(package[offset:offset + length]))
            with tarfile.open(fileobj=data, mode="r|") as archive:
                for entry in archive:
                    if entry.isfile() and entry.name.lstrip("./") == "usr/bin/redis-server":
                        path = Path(os.environ["CACHE_BINARY"])
                        temp = path.with_suffix(".tmp")
                        temp.write_bytes(archive.extractfile(entry).read())
                        temp.chmod(0o700)
                        temp.replace(path)
                        return
        offset += length + length % 2
    raise RuntimeError("Redis executable missing")


if __name__ == "__main__":
    install()
