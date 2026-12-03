"""Sauvegarde de la base SQLite : une copie cohérente, compressée et datée, dans DATA_DIR/backups.

- Faite chaque nuit par la synchro (dernière étape), on garde les KEEP_DAYS dernières.
- `python -m wowplanner.backup` en fait une tout de suite et affiche son chemin : c'est ce qu'appelle le script
  deploy/backup-nas.sh avant d'envoyer le fichier sur un NAS (SFTP ou FTP).

La copie passe par l'API de sauvegarde de SQLite : sûre même pendant que le bot écrit (mode WAL), contrairement à
une simple copie du fichier. Restaurer : arrêter le bot, `gunzip -c wowplanner-AAAA-MM-JJ.db.gz > data/wowplanner.db`
(et supprimer wowplanner.db-wal / -shm s'ils traînent), relancer.

Les journaux de combat bruts (gardés 90 jours, volumineux) ne sont pas dans la base, donc pas dans la sauvegarde.
"""
from __future__ import annotations

import gzip
import os
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

KEEP_DAYS = 14
PREFIX = "wowplanner-"
NAME_RE = re.compile(rf"^{PREFIX}(\d{{4}}-\d{{2}}-\d{{2}})\.db\.gz$")


def snapshot(db_path: Path, out_dir: Path, keep: int = KEEP_DAYS, now: float | None = None) -> Path:
    """Copie cohérente de la base, compressée en out_dir/wowplanner-AAAA-MM-JJ.db.gz (remplace celle du jour), puis
    ne garde que les `keep` plus récentes. Renvoie le chemin du fichier."""
    out_dir.mkdir(parents=True, exist_ok=True)
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    target = out_dir / f"{PREFIX}{day}.db.gz"
    raw = out_dir / f".{PREFIX}{day}.db.tmp"
    packed = out_dir / f".{PREFIX}{day}.db.gz.tmp"
    try:
        source = sqlite3.connect(db_path)
        try:
            copy = sqlite3.connect(raw)
            try:
                source.backup(copy)
            finally:
                copy.close()
        finally:
            source.close()
        with open(raw, "rb") as src, gzip.open(packed, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        os.replace(packed, target)  # jamais de fichier à moitié écrit sous le vrai nom
    finally:
        for tmp in (raw, packed):
            tmp.unlink(missing_ok=True)
    prune(out_dir, keep)
    return target


def prune(out_dir: Path, keep: int = KEEP_DAYS) -> list[Path]:
    """Supprime les sauvegardes au-delà des `keep` plus récentes (d'après la date du nom). Renvoie celles retirées."""
    dated = sorted((m.group(1), p) for p in out_dir.iterdir() if (m := NAME_RE.match(p.name)))
    doomed = [p for _, p in dated[:-keep]] if keep > 0 else [p for _, p in dated]
    for p in doomed:
        p.unlink(missing_ok=True)
    return doomed


def main() -> int:
    data_dir = Path(os.getenv("DATA_DIR", "data"))
    db_path = data_dir / "wowplanner.db"
    if not db_path.exists():
        print(f"Base introuvable : {db_path}", file=sys.stderr)
        return 1
    keep = int(os.getenv("BACKUP_KEEP_DAYS", KEEP_DAYS))
    print(snapshot(db_path, data_dir / "backups", keep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
