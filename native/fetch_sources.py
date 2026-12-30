"""Downloads the third-party sources into `native/deps`.

This is not left to zig's package manager because zig 0.17 on Windows drops
executable bits from its cached archives, which then no longer match their own
hash and break every build after the first. The sdist includes the result.
"""

from __future__ import annotations

import hashlib
import io
import re
import shutil
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

DEPS_DIR = Path(__file__).parent / "deps"


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    sha256: str
    # Files or directories to extract, relative to the root of the archive.
    keep: tuple[str, ...]


SOURCES = (
    Source(
        "libass",
        "https://github.com/libass/libass/releases/download/0.17.5/libass-0.17.5.tar.xz",
        "2dca25c0e0c837ddf00b52011b3f82cac1e4ddd3ad018227806b0c2288864acc",
        ("libass", "COPYING"),
    ),
    Source(
        "freetype",
        "https://github.com/freetype/freetype/archive/refs/tags/VER-2-14-3.tar.gz",
        "dc49de6b01a266eef4876a4dd34d9842c475d3e28ff2eff63bd2fb760ab56261",
        ("include", "src", "builds/windows", "LICENSE.TXT", "docs/FTL.TXT"),
    ),
    Source(
        "harfbuzz",
        "https://github.com/harfbuzz/harfbuzz/releases/download/15.2.0/harfbuzz-15.2.0.tar.xz",
        "e2ec49090744383cdbe7df808c1cedaafba06a97be8dc4211fe546ba585f12cb",
        ("src", "COPYING"),
    ),
    Source(
        "fribidi",
        "https://github.com/fribidi/fribidi/releases/download/v1.0.18/fribidi-1.0.18.tar.xz",
        "1de5e8073d035388b71d0b2d452b1da1f8caeea8a7702997b401fe1b6250727f",
        ("lib", "COPYING"),
    ),
    Source(
        "libunibreak",
        "https://github.com/adah1972/libunibreak/releases/download/libunibreak_8_0_1/libunibreak-8.0.1.tar.gz",
        "ac0dcc96c395bc86ff7f86f6b91d8b45bc8c39db775f3f1e73f947a11520737b",
        ("src", "LICENCE"),
    ),
    # Only headers from here on.
    Source(
        "cpython",
        "https://github.com/python/cpython/archive/refs/tags/v3.12.16.tar.gz",
        "e0fac3812252d674de7d82d206d2205297f6da97702a3db5715d1f91f1217264",
        ("Include", "PC/pyconfig.h", "PC/python3dll.c", "LICENSE"),
    ),
    Source(
        "fontconfig",
        # Not /-/archive/: GitLab generates those on demand and their checksums change.
        "https://gitlab.freedesktop.org/api/v4/projects/890/packages/generic/fontconfig/2.19.0/fontconfig-2.19.0.tar.xz",
        "726aa8ef573c08ae3a721ed537dea45070bd23f531b369a5b65034f4e3553227",
        ("fontconfig", "COPYING"),
    ),
)


def fetch(source: Source) -> None:
    target = DEPS_DIR / source.name
    # Written last, so an interrupted extraction is not mistaken for a finished one.
    stamp = target / ".source"
    if stamp.is_file() and stamp.read_text(encoding="utf-8") == repr(source):
        return

    print(f"fetching {source.url}", flush=True)
    with urllib.request.urlopen(source.url, timeout=60) as response:
        data = response.read()
    actual = hashlib.sha256(data).hexdigest()
    if actual != source.sha256:
        raise RuntimeError(f"checksum mismatch for {source.url}: expected {source.sha256}, got {actual}")

    if target.exists():
        shutil.rmtree(target)
    keep = [PurePosixPath(path) for path in source.keep]
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive:
            path = PurePosixPath(*PurePosixPath(member.name).parts[1:])
            if not member.isfile() or not any(path.is_relative_to(kept) for kept in keep):
                continue
            member.name = str(path)
            archive.extract(member, target, filter="data")

    if source.name == "fontconfig":
        # Only the cache versions are left to fill in, which libass doesn't use.
        template = target / "fontconfig" / "fontconfig.h.in"
        template.with_suffix("").write_text(re.sub(r"@\w+@", "0", template.read_text(encoding="utf-8")), encoding="utf-8")
    elif source.name == "cpython":
        # For the import library of python3.dll, which zig needs to link on Windows.
        exports = re.findall(r"^EXPORT_(FUNC|DATA)\((\w+)\)", (target / "PC" / "python3dll.c").read_text(encoding="utf-8"), re.MULTILINE)
        lines = [f"    {name} DATA" if kind == "DATA" else f"    {name}" for kind, name in exports]
        (target / "PC" / "python3.def").write_text("\n".join(["LIBRARY python3.dll", "EXPORTS", *lines, ""]), encoding="utf-8")
    stamp.write_text(repr(source), encoding="utf-8")


def fetch_all() -> None:
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        # Consuming the results re-raises errors from the workers.
        list(pool.map(fetch, SOURCES))


if __name__ == "__main__":
    fetch_all()
