"""Sauvegarde de la base : copie cohérente et compressée, une par jour, rotation."""
import gzip
import sqlite3
import time

from wowplanner import backup
from wowplanner.db import Database


def test_snapshot_is_a_readable_copy(tmp_path):
    db_path = tmp_path / "wowplanner.db"
    db = Database(db_path)
    db.conn.execute("CREATE TABLE essai (x INTEGER)")
    db.conn.execute("INSERT INTO essai VALUES (42)")
    db.conn.commit()

    out = backup.snapshot(db_path, tmp_path / "backups", now=time.mktime((2026, 12, 3, 4, 0, 0, 0, 0, -1)))
    assert out.name == "wowplanner-2026-12-03.db.gz"
    restored = tmp_path / "restaure.db"
    restored.write_bytes(gzip.decompress(out.read_bytes()))
    assert sqlite3.connect(restored).execute("SELECT x FROM essai").fetchall() == [(42,)]
    assert [p.name for p in (tmp_path / "backups").iterdir()] == [out.name]  # pas de fichier temporaire oublié

    # Le même jour, la sauvegarde est remplacée (base ouverte et modifiée entre-temps).
    db.conn.execute("INSERT INTO essai VALUES (43)")
    db.conn.commit()
    out = backup.snapshot(db_path, tmp_path / "backups", now=time.mktime((2026, 12, 3, 22, 0, 0, 0, 0, -1)))
    restored.write_bytes(gzip.decompress(out.read_bytes()))
    assert sqlite3.connect(restored).execute("SELECT count(*) FROM essai").fetchone() == (2,)


def test_prune_keeps_the_most_recent(tmp_path):
    for day in range(1, 21):
        (tmp_path / f"wowplanner-2026-11-{day:02d}.db.gz").write_bytes(b"x")
    (tmp_path / "autre-chose.txt").write_text("gardé")
    removed = backup.prune(tmp_path, keep=14)
    assert len(removed) == 6
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left[0] == "autre-chose.txt" and left[1] == "wowplanner-2026-11-07.db.gz" and len(left) == 15
