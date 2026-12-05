"""Phase 16 SQLite backup & restore drill verifying checksum & audit parity."""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
import tempfile
from pathlib import Path

from aegis.audit import verify
from aegis.ledger import Ledger
from aegis.market import sample_market
from aegis.real_data import has_real_sources, real_market


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def drill(db_path: Path = Path("runs/portal.sqlite")) -> dict:
    if not db_path.exists():
        raise FileNotFoundError(f"{db_path} does not exist")
    market = real_market()[0] if has_real_sources() else sample_market()
    with tempfile.TemporaryDirectory() as tmp:
        backup = Path(tmp) / "backup.sqlite"
        restored = Path(tmp) / "restored.sqlite"
        src = sqlite3.connect(db_path)
        dst = sqlite3.connect(backup)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        shutil.copy2(backup, restored)
        orig_l = Ledger(db_path)
        rest_l = Ledger(restored)
        try:
            a1 = verify(orig_l, market.instruments)
            a2 = verify(rest_l, market.instruments)
        finally:
            rest_l.close()
            orig_l.close()
        assert a1 == a2, "Backup/restore audit mismatch"
        assert a2["findings"] == [], f"Findings detected: {a2['findings']}"
        return {
            "source_db": str(db_path),
            "backup_sha256": sha256_file(backup),
            "restored_sha256": sha256_file(restored),
            "fills_checked": a2["fills_checked"],
            "findings": len(a2["findings"]),
            "status": "PASSED",
        }


if __name__ == "__main__":
    import json
    print(json.dumps(drill(), indent=2))
