"""Write archives within the unsigned 32-bit limits of the native reader."""

from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from typing import Iterator
import zipfile

_writer_lock = Lock()


@contextmanager
def open_zip32(path: Path) -> Iterator[zipfile.ZipFile]:
    # Python normally switches to ZIP64 at 2 GiB. libddnx rejects both
    # ZIP64 directories and individual entries with ZIP64 offsets.
    with _writer_lock:
        previous = zipfile.ZIP64_LIMIT
        try:
            zipfile.ZIP64_LIMIT = 0xFFFFFFFE
            with zipfile.ZipFile(path, "w", allowZip64=False) as archive:
                yield archive
        except zipfile.LargeZipFile as exc:
            raise ValueError("Archive exceeds ZIP32 limits. Use DDS textures and keep the package below 4 GiB.") from exc
        finally:
            zipfile.ZIP64_LIMIT = previous
