"""Docker, first run: copy chats saved by the non-Docker version into the Docker volume.

Databases already in the volume are never overwritten, and the originals are not changed.
"""

import shutil
import sqlite3
import sys
from pathlib import Path

from app.config import ROOT

NAMES = ("jewellery-demo", "simulator-demo", "jewellery-rehearsal")


def copy(source: Path, target: Path) -> bool:
    if target.exists() or not source.is_file():
        return False
    part = target.with_name(target.name + ".part")
    wal = Path(str(part) + "-wal")
    for old in (part, wal, Path(str(part) + "-shm")):
        old.unlink(missing_ok=True)
    shutil.copyfile(source, part)
    # Recent changes may still be in the write-ahead file.
    if Path(str(source) + "-wal").is_file():
        shutil.copyfile(str(source) + "-wal", wal)
    con = sqlite3.connect(part)
    try:
        con.execute("PRAGMA journal_mode=DELETE")  # merges the write-ahead file
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit(f"{source.name} is damaged; it was not copied.")
    finally:
        con.close()
    part.rename(target)
    return True


if __name__ == "__main__":
    for name in NAMES:
        file = name + ".sqlite3"
        if copy(Path(sys.argv[1]) / file, ROOT / "data" / file):
            print("Copied existing chats: " + file)
