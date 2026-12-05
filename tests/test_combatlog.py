"""Journaux de combat : découpage en runs, fusion des enregistrements d'un même run, envoi par le client, pages.

Le journal ci-dessous est écrit à la main d'après le format des journaux de combat (champs de base stables) ; les
détails (montants) sont testés sur de vraies lignes de Forever dans test_combatdetails.py.
"""
import asyncio
import gzip
import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from wowplanner import combatlog
from wowplanner.addon import hash_token
from wowplanner.db import Database

ME = "Player-4701-00000001"
MATE = "Player-4701-00000002"
STRANGER = "Player-4701-00000099"
MOB = "Creature-0-4701-36-1-644-00001"


def hit(t, src, src_name, src_flags, dst=MOB, dst_name="Rhahk'Zor", dst_flags="0xa48"):
    return (f'{t}  SPELL_DAMAGE,{src},"{src_name}",{src_flags},0x0,{dst},"{dst_name}",{dst_flags},0x0,'
            '116,"Éclair de givre, rang 3",0x10,0000000000000000,0000000000000000,100,100,0,0,0,-1,0,0,0,'
            '-152.3,-370.1,1581,1.2,25,64,58,-1,16,0,0,0,nil,nil,nil')


LOG = [
    "12/3 20:58:00.000  COMBAT_LOG_VERSION,9,ADVANCED_LOG_ENABLED,1,BUILD_VERSION,1.60.1,PROJECT_ID,2",
    '12/3 20:58:00.100  ZONE_CHANGE,0,"Marche de l\'Ouest",0',
    hit("12/3 20:59:00.000", ME, "Elwyn-Forever", "0x511", dst_name="Défias"),  # extérieur : ignoré
    '12/3 21:00:00.000  ZONE_CHANGE,36,"Les Mortemines",1',
    hit("12/3 21:01:00.000", ME, "Elwyn-Forever", "0x511"),
    hit("12/3 21:01:01.500", MATE, "Bram-Forever", "0x512"),
    hit("12/3 21:01:02.000", STRANGER, "Passant-Forever", "0x548"),  # pas du groupe : ignoré
    '12/3 21:02:00.000  ENCOUNTER_START,2741,"Rhahk\'Zor",1,5,36',
    hit("12/3 21:02:10.000", ME, "Elwyn-Forever", "0x511"),
    f'12/3 21:02:20.000  SPELL_AURA_APPLIED,{MOB},"Rhahk\'Zor",0xa48,0x0,{ME},"Elwyn-Forever",0x511,0x0,'
    '6304,"Coup de poing de Rhahk\'Zor",0x1,DEBUFF',
    f'12/3 21:02:21.000  SPELL_CAST_SUCCESS,{STRANGER},"Passant-Forever",0x548,0x0,{MOB},"Rhahk\'Zor",0xa48,0x0,'
    '9999,"Sort du passant",0x1',  # ni lancé ni reçu par le groupe : pas relevé
    '12/3 21:03:00.000  ENCOUNTER_END,2741,"Rhahk\'Zor",1,5,1,50000',
    # Mort, retour en fantôme depuis l'entrée : toujours le même run.
    '12/3 21:10:00.000  ZONE_CHANGE,0,"Marche de l\'Ouest",0',
    '12/3 21:14:00.000  ZONE_CHANGE,36,"Les Mortemines",1',
    '12/3 21:20:00.000  ENCOUNTER_START,2742,"Sneed",1,5,36',
    '12/3 21:21:00.000  ENCOUNTER_END,2742,"Sneed",1,5,0,60000',
    hit("12/3 21:25:00.000", ME, "Elwyn-Forever", "0x511"),
    # Autre donjon : nouveau run (nom anglais reconnu, rangé sous son nom français).
    '12/3 22:00:00.000  ZONE_CHANGE,33,"Shadowfang Keep",1',
    hit("12/3 22:00:30.000", ME, "Elwyn-Forever", "0x511", dst_name="Rethilgore"),
    hit("12/3 22:05:00.000", MATE, "Bram-Forever", "0x512"),
    "ligne illisible",
]

# Décembre 2026, PC à l'heure de Paris (UTC+1).
MTIME = datetime(2026, 12, 3, 23, 0, tzinfo=timezone.utc).timestamp()


def test_split_fields_keeps_quoted_commas_and_brackets():
    assert combatlog.split_fields('A,"b, c",[1,(2,3)],d') == ["A", "b, c", "[1,(2,3)]", "d"]


def test_runs_from_log():
    result = combatlog.parse_lines(LOG, combatlog.Clock(60, MTIME))
    assert result.build == "1.60.1" and result.advanced is True and result.unreadable == 1
    first, second = result.runs
    assert (first.zone, first.kind, first.instance_id) == ("Les Mortemines", "donjon", 36)
    assert first.start == datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc).timestamp()  # 21:00 à Paris
    assert first.end == datetime(2026, 12, 3, 20, 25, tzinfo=timezone.utc).timestamp()
    assert first.players == {ME: "Elwyn-Forever", MATE: "Bram-Forever"}
    assert [(e.name, e.success) for e in first.encounters] == [("Rhahk'Zor", True), ("Sneed", False)]
    assert first.encounters[0].end - first.encounters[0].start == 60
    assert first.spells == {116: "Éclair de givre, rang 3", 6304: "Coup de poing de Rhahk'Zor"}
    assert second.zone == "Donjon d'Ombrecroc" and len(second.players) == 2


def test_clock_year_and_reentry_gap():
    # Journal de décembre envoyé en janvier : l'année d'avant. Une année écrite par le jeu prime.
    clock = combatlog.Clock(0, datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp())
    assert datetime.fromtimestamp(clock.parse(combatlog.LINE_RE.match("12/31 23:00:00.000  X")), timezone.utc).year == 2026
    assert datetime.fromtimestamp(clock.parse(combatlog.LINE_RE.match("1/2/2027 10:00:00.0000  X")), timezone.utc).year == 2027
    # Dehors plus de 30 minutes : le run s'arrête, et ce qui suit dehors n'est pas compté.
    lines = LOG[3:6] + ['12/3 21:05:00.000  ZONE_CHANGE,0,"Marche de l\'Ouest",0',
                        hit("12/3 21:50:00.000", ME, "Elwyn-Forever", "0x511")]
    (run,) = combatlog.parse_lines(lines, combatlog.Clock(60, MTIME)).runs
    assert run.end - run.start == 61.5


def test_runs_shorter_than_a_minute_are_dropped():
    lines = ['12/3 21:00:00.000  ZONE_CHANGE,36,"Les Mortemines",1', hit("12/3 21:00:20.000", ME, "Elwyn", "0x511")]
    assert combatlog.parse_lines(lines, combatlog.Clock(0, MTIME)).runs == []


def test_runs_without_combat_are_dropped():
    """Entrée dans l'instance puis sortie sans combat (seulement des buffs) : pas un run. Un boss suffit."""
    buff = (f'SPELL_AURA_APPLIED,{ME},"Elwyn-Forever",0x511,0x0,{ME},"Elwyn-Forever",0x511,0x0,'
            '10157,"Intelligence des arcanes",0x40,BUFF')
    lines = ['12/3 21:00:00.000  ZONE_CHANGE,36,"Les Mortemines",1', f"12/3 21:00:10.000  {buff}",
             f"12/3 21:02:00.000  {buff}", '12/3 21:02:30.000  ZONE_CHANGE,0,"Marche de l\'Ouest",0']
    assert combatlog.parse_lines(lines, combatlog.Clock(0, MTIME)).runs == []
    boss = lines[:2] + ['12/3 21:01:00.000  ENCOUNTER_START,2741,"Rhahk\'Zor",1,5,36',
                        '12/3 21:01:30.000  ENCOUNTER_END,2741,"Rhahk\'Zor",1,5,0,30000'] + lines[2:]
    assert len(combatlog.parse_lines(boss, combatlog.Clock(0, MTIME)).runs) == 1


def cast(t, x, y, src=ME, name="Elwyn-Forever", flags="0x511"):
    """Lancer du joueur avec son bloc avancé : sa position (x, y)."""
    return (f'{t}  SPELL_DAMAGE,{src},"{name}",{flags},0x0,{MOB},"Moine écarlate",0xa48,0x0,'
            f'116,"Éclair de givre, rang 3",0x10,{src},0000000000000000,100,100,0,0,0,-1,0,0,0,'
            f'{x},{y},0,1.2,40,64,58,-1,16,0,0,0,nil,nil,nil')


def test_wings_of_the_same_instance_are_split():
    """Monastère écarlate : toutes les ailes ont l'instance 189. Revenir par l'entrée d'une autre aile (même 17 s
    après) fait un nouveau run, nommé d'après ses boss ; revenir par la même entrée (mort) reste le même run."""
    sm = '12/5 {}  ZONE_CHANGE,189,"Monastère écarlate",1'
    out = '12/5 {}  ZONE_CHANGE,0,"Clairières de Tirisfal",0'
    lines = [
        sm.format("21:00:00.000"), cast("12/5 21:00:05.000", 851.8, 1322.3),
        '12/5 21:10:00.000  ENCOUNTER_START,449,"Grand inquisiteur Fairbanks",1,5,189',
        '12/5 21:11:00.000  ENCOUNTER_END,449,"Grand inquisiteur Fairbanks",1,5,1,60000',
        cast("12/5 21:12:00.000", 900.0, 1400.0),
        out.format("21:15:00.000"), sm.format("21:18:00.000"),  # mort, retour par la même entrée
        cast("12/5 21:18:02.000", 852.0, 1321.0), cast("12/5 21:20:00.000", 880.0, 1390.0),
        out.format("21:22:00.000"), sm.format("21:22:17.000"),  # entrée de l'Armurerie
        hit("12/5 21:22:18.000", MATE, "Bram-Forever", "0x512"),  # avant la position : va bien dans le nouveau run
        cast("12/5 21:22:19.000", 1623.3, -321.6),
        '12/5 21:30:00.000  ENCOUNTER_START,448,"Hérode",1,5,189',
        '12/5 21:31:00.000  ENCOUNTER_END,448,"Hérode",1,5,1,60000',
        out.format("21:35:00.000"),
    ]
    cathedral, armory = combatlog.parse_lines(lines, combatlog.Clock(0, MTIME)).runs
    assert cathedral.zone == "Monastère écarlate : Cathédrale" and armory.zone == "Monastère écarlate : Armurerie"
    assert cathedral.end == datetime(2026, 12, 5, 21, 20, tzinfo=timezone.utc).timestamp()
    assert armory.start == datetime(2026, 12, 5, 21, 22, 17, tzinfo=timezone.utc).timestamp()
    assert MATE in armory.players and MATE not in cathedral.players


def _analysis(lines):
    return combatlog.parse_lines(lines, combatlog.Clock(60, MTIME)).as_dict()


def test_merge_runs_of_the_same_group(tmp_path):
    db = Database(tmp_path / "t.db")
    now = int(time.time())
    a = db.add_combat_upload(1, "a" * 64, "WoWCombatLog-1.txt", 100, 10, "x", 60, 0, now)
    b = db.add_combat_upload(2, "b" * 64, "WoWCombatLog-2.txt", 100, 10, "y", 60, 0, now)
    c = db.add_combat_upload(3, "c" * 64, "WoWCombatLog-3.txt", 100, 10, "z", 60, 0, now)
    db.store_combat_analysis(a, _analysis(LOG), now)
    # Le coéquipier a lancé son journal plus tard : son run recoupe celui d'Elwyn (même instance, Bram en commun).
    mate_log = ['12/3 21:01:30.000  ZONE_CHANGE,36,"Les Mortemines",1',
                hit("12/3 21:02:00.000", MATE, "Bram-Forever", "0x511"),
                hit("12/3 21:40:00.000", "Player-4701-00000003", "Tia-Forever", "0x512")]
    db.store_combat_analysis(b, _analysis(mate_log), now)
    # Un autre groupe dans les Mortemines au même moment : aucun joueur en commun, run à part.
    other = ['12/3 21:00:00.000  ZONE_CHANGE,36,"Les Mortemines",1',
             hit("12/3 21:30:00.000", "Player-4701-00000050", "Zed-Forever", "0x511")]
    db.store_combat_analysis(c, _analysis(other), now)

    runs = db.combat_runs()
    assert [r["zone"] for r in runs] == ["Donjon d'Ombrecroc", "Les Mortemines", "Les Mortemines"]  # récents d'abord
    deadmines = [r for r in runs if r["zone"] == "Les Mortemines"]
    merged = next(r for r in deadmines if len(r["uploaders"]) == 2)
    assert {p["name"] for p in merged["players"]} == {"Elwyn-Forever", "Bram-Forever", "Tia-Forever"}
    assert merged["end_ts"] == datetime(2026, 12, 3, 20, 40, tzinfo=timezone.utc).timestamp()  # le plus tard des deux
    assert [e["name"] for e in merged["encounters"]] == ["Rhahk'Zor", "Sneed"]
    assert db.combat_runs("raid") == [] and len(db.combat_runs("donjon")) == 3
    assert db.spells_to_read() == [116, 6304]  # sorts du groupe : texte à lire en jeu, icône à demander
    assert db.spell_icons_to_fetch(10) == [(116, "Éclair de givre, rang 3"), (6304, "Coup de poing de Rhahk'Zor")]

    # Envoi retiré : le run reste avec l'autre source ; un run sans source disparaît.
    db.delete_combat_upload(a, now)
    assert len(db.combat_runs()) == 2
    assert db.combat_run(merged["id"])["uploaders"] == [2]


def test_upload_and_pages(tmp_path):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.web import WebSite
    from wowplanner.webcombat import purge_raw

    db = Database(tmp_path / "t.db")
    db.conn.execute("INSERT INTO characters (user_id, name, wow_class, race, preferred_role, created_at) "
                    "VALUES (5, 'Elwyn', 'mage', 'humain', 'dps', 0)")
    db.conn.commit()
    site = WebSite(db, lambda: None)
    site.data_dir = tmp_path
    token = "wp_test"
    db.set_addon_token(5, hash_token(token), int(time.time()))
    raw = ("\n".join(LOG) + "\n").encode("utf-8")
    sha = hashlib.sha256(raw).hexdigest()
    packed = gzip.compress(raw)
    got = {}

    def headers(**extra):
        return {"Authorization": f"Bearer {token}", "X-Sha256": sha, "X-File-Name": "WoWCombatLog-120326_205800.txt",
                "X-Raw-Size": str(len(raw)), "X-File-Mtime": str(int(MTIME)), "X-Tz-Offset": "60", **extra}

    async def scenario():
        await site.start("127.0.0.1", 0)
        site.combat.executor = ThreadPoolExecutor(1)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        async with aiohttp.ClientSession() as s:
            async with s.post(base + "/api/addon/journaux", data=packed, headers={"X-Sha256": sha}) as r:
                got["anon"] = r.status
            async with s.post(base + "/api/addon/journaux", data=raw, headers=headers()) as r:
                got["not_gzip"] = r.status
            async with s.post(base + "/api/addon/journaux", data=packed, headers=headers(**{"X-File-Name": "../x.lua"})) as r:
                got["bad_name"] = r.status
            async with s.get(base + f"/api/addon/journaux/etat?sha256={sha}", headers=headers()) as r:
                got["before"] = await r.json()
            async with s.post(base + "/api/addon/journaux", data=packed, headers=headers()) as r:
                got["upload"] = (r.status, await r.json())
            for _ in range(100):
                await asyncio.sleep(0.05)
                if db.combat_upload(got["upload"][1]["id"])["status"] != "pending":
                    break
            async with s.post(base + "/api/addon/journaux", data=packed, headers=headers()) as r:
                got["again"] = await r.json()
            async with s.get(base + "/journaux") as r:
                got["list"] = (r.status, await r.text())
            run_id = db.combat_runs()[-1]["id"]
            async with s.get(base + f"/journaux/{run_id}") as r:
                got["run"] = (r.status, await r.text())
            async with s.get(base + "/journaux/99999") as r:
                got["missing"] = r.status
        await site.stop()

    asyncio.run(scenario())
    assert got["anon"] == 401 and got["not_gzip"] == 400 and got["bad_name"] == 400
    assert got["before"] == {"known": False, "status": None}
    assert got["upload"][0] == 200 and got["again"] == {"duplicate": True}
    row = db.combat_upload(got["upload"][1]["id"])
    assert row["status"] == "done" and row["runs"] == 2 and row["build"] == "1.60.1"
    stored = tmp_path / row["path"]
    assert gzip.decompress(stored.read_bytes()) == raw
    status, text = got["list"]
    assert status == 200 and "Les Mortemines" in text and "Donjon d&#x27;Ombrecroc" in text
    assert "Bram</span> <small class=muted>(hors guilde)" in text and "Elwyn</span></li>" in text
    assert "Passant" not in text  # joueur croisé, pas du groupe : exclu
    status, text = got["run"]
    assert status == 200 and "Rhahk&#x27;Zor" in text and "vaincu" in text and "échec" in text
    assert got["missing"] == 404

    # Rétention : après 90 jours, le fichier brut part, le run reste.
    assert purge_raw(db, tmp_path, now=int(time.time()) + 91 * 86400)[0] == 1
    assert not stored.exists() and len(db.combat_runs()) == 2


def test_client_sends_and_archives_logs(tmp_path, monkeypatch):
    """Le client envoie les journaux que le jeu a fini d'écrire (pas celui en cours, sauf « Envoyer maintenant »),
    ne renvoie pas un fichier déjà reçu, puis range les journaux envoyés dans Logs/Archives si on l'a choisi."""
    pytest.importorskip("aiohttp")
    import os
    import sys
    import zipfile
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))
    import wowplanner_client as client
    from wowplanner.web import WebSite

    monkeypatch.setattr(client, "config_dir", lambda: tmp_path / "cfg")
    db = Database(tmp_path / "t.db")
    site = WebSite(db, lambda: None)
    site.data_dir = tmp_path / "data"
    db.set_addon_token(5, hash_token("wp_test"), int(time.time()))
    logs = tmp_path / "jeu" / "Logs"
    logs.mkdir(parents=True)
    done = logs / "WoWCombatLog-120326_205800.txt"
    done.write_text("\n".join(LOG) + "\n", encoding="utf-8")
    two_hours_ago = time.time() - 7200
    os.utime(done, (two_hours_ago, two_hours_ago))
    writing = logs / "WoWCombatLog-120326_230000.txt"
    writing.write_text("\n".join(LOG[:6]) + "\n", encoding="utf-8")
    (logs / "autre.txt").write_text("pas un journal")
    messages = []
    settings = client.Settings(send_logs=True)

    async def scenario():
        await site.start("127.0.0.1", 0)
        site.combat.executor = ThreadPoolExecutor(1)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        api = client.Api(f"http://127.0.0.1:{port}", "wp_test")
        sync = client.Sync(settings, messages.append)
        await asyncio.to_thread(sync.combat_logs, api, tmp_path / "jeu")
        sent_once = len(db.conn.execute("SELECT * FROM combat_uploads").fetchall())
        await asyncio.to_thread(sync.combat_logs, api, tmp_path / "jeu")  # rien de nouveau
        settings.archive_logs = True
        await asyncio.to_thread(sync.combat_logs, api, tmp_path / "jeu", True)  # « Envoyer maintenant »
        for _ in range(100):
            await asyncio.sleep(0.05)
            if not db.combat_pending_uploads():
                break
        await site.stop()
        return sent_once

    assert asyncio.run(scenario()) == 1
    rows = db.conn.execute("SELECT file_name, status FROM combat_uploads ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("WoWCombatLog-120326_205800.txt", "done"),
                                        ("WoWCombatLog-120326_230000.txt", "done")]
    # Envoyé et plus écrit depuis plus d'une heure : rangé ; celui en cours d'écriture reste.
    day = time.strftime("%Y-%m-%d", time.localtime(two_hours_ago))
    with zipfile.ZipFile(logs / "Archives" / f"{day}.zip") as zf:
        assert zf.read(done.name).decode("utf-8").startswith("12/3 20:58:00.000  COMBAT_LOG_VERSION")
    assert not done.exists() and writing.exists() and (logs / "autre.txt").exists()
    assert list(settings.logs_sent) == [str(writing)]
    assert any("rangé dans Archives" in m for m in messages)


def test_details_and_player_pages(tmp_path):
    """Page d'un run avec dégâts et soins (données de la démo) : sections, timeline, fiche d'un joueur ; les cartes
    de la liste ne contiennent aucun lien (un lien dans le lien de la carte casse la page)."""
    aiohttp = pytest.importorskip("aiohttp")
    import re
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    import combat_demo
    from wowplanner.web import WebSite

    db = Database(tmp_path / "t.db")
    now = int(time.time())
    db.conn.execute("INSERT INTO characters (user_id, name, wow_class, race, preferred_role, created_at) "
                    "VALUES (5, 'Grom', 'guerrier', 'orc', 'tank', 0)")
    db.conn.commit()
    run, details = combat_demo.build_run(*combat_demo.RUNS[1])
    upload = db.add_combat_upload(1, "d" * 64, "WoWCombatLog-x.txt", 1, 1, "-", 60, 0, now)
    (run_id,) = db.store_combat_analysis(upload, {"runs": [run]}, now)
    db.set_combat_run_details(run_id, details)
    db.set_spell_icon(11567, None, now, "Frappe l'ennemi </script> fort.")  # Frappe héroïque
    brd, brd_details = combat_demo.build_run(*combat_demo.RUNS[0])  # Thaurissan : tout le groupe y passe une fois
    upload2 = db.add_combat_upload(1, "e" * 64, "WoWCombatLog-y.txt", 1, 1, "-", 60, 0, now)
    (wipe_id,) = db.store_combat_analysis(upload2, {"runs": [brd]}, now)
    db.set_combat_run_details(wipe_id, brd_details)
    site = WebSite(db, lambda: None)
    grom = combat_demo.guid("Grom")
    got = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        async with aiohttp.ClientSession() as s:
            for key, path in [("list", "/journaux"), ("run", f"/journaux/{run_id}"), ("wipe", f"/journaux/{wipe_id}"),
                              ("boss", f"/journaux/{run_id}?section=boss"), ("seg", f"/journaux/{run_id}?section=s2"),
                              ("player", f"/journaux/{run_id}/joueur/{grom}?section=trash"),
                              ("nobody", f"/journaux/{run_id}/joueur/Player-0-0")]:
                async with s.get(base + path) as r:
                    got[key] = (r.status, await r.text())
        await site.stop()

    asyncio.run(scenario())
    cards = re.findall(r'<a class="card run-card.*?</a>', got["list"][1], re.S)
    cards = [c for c in cards if "Mortemines" in c]
    assert len(cards) == 1 and "<a " not in cards[0][2:] and "Rhahk" not in cards[0]
    assert "Grom" in cards[0] and "(hors guilde)" in cards[0]
    status, text = got["run"]
    assert status == 200 and 'class="tl"' in text and "Edwin VanCleef" in text and f"/joueur/{grom}" in text
    assert 'class="wipe"' not in text and "Wipe</b>" not in text
    status, text = got["wipe"]
    assert status == 200 and '<g class="wipe">' in text and "Wipe</b>" in text and "dont 1 wipe(s)" in text
    assert got["boss"][0] == got["seg"][0] == 200 and 'class="active">Boss' in got["boss"][1]
    status, text = got["player"]
    assert status == 200 and "Dégâts subis" in text and "Buffs et procs" in text and "Sorts lancés" in text
    assert "Timeline des sorts" in text and 'class="ctl"' in text and "class=\"m inst\"" in text and "m aura" in text
    assert 'id="spell-tips"' in text and 'data-spell="11567"' in text and r"Frappe l'ennemi \u003c/script> fort" in text
    assert "Instantané" in text
    assert "Sorts offensifs" in text and "Revanche" in text and "fiche du perso" in text
    assert got["nobody"][0] == 404


# Réponses réelles de l'armurerie de Forever (décembre 2026), réduites : pas de niveau d'objet dans l'équipement, et
# seuls les arbres où il y a des points, sous leur nom complet.
PROFILE = {"name": "Hollie", "surname": "Tétine", "level": 41, "character_class": {"id": 5}}
SPECS = {"specialization_groups": [{"is_active": True, "specializations": [
    {"specialization_name": "Magie de l'ombre", "spent_points": 32, "talents": []}]}]}
EQUIPMENT = {"equipped_items": [
    {"slot": {"type": "HEAD"}, "item": {"id": 10289}, "inventory_type": {"type": "HEAD"}},
    {"slot": {"type": "SHIRT"}, "item": {"id": 45}, "inventory_type": {"type": "BODY"}},
    {"slot": {"type": "MAIN_HAND"}, "item": {"id": 2000}, "inventory_type": {"type": "TWOHWEAPON"}},
]}


def test_combat_players_from_the_armory(tmp_path):
    """Joueurs des runs : classe, spé, points par arbre et niveau d'objet lus dans l'armurerie, sur les pages."""
    from wowplanner.armory import ArmoryError, ArmorySheet

    sheet = ArmorySheet(PROFILE, equipment=EQUIPMENT, specializations=SPECS)
    assert sheet.worn_item_ids() == [10289, 2000]  # sans la chemise
    # Arme à deux mains, main gauche vide : comptée deux fois, (30 + 40 + 40) / 3.
    assert sheet.combat_info({10289: 30, 2000: 40}) == {
        "class": "pretre", "ilvl": 37, "level": 41, "spec": "Magie de l'ombre", "points": [0, 0, 32]}

    db = Database(tmp_path / "t.db")
    db.COMBAT_LEVEL_WINDOW = 10 ** 10  # les runs du journal datent de décembre 2026 : « récents » quel que soit le jour
    now = int(time.time())
    up = db.add_combat_upload(1, "a" * 64, "WoWCombatLog-1.txt", 100, 10, "x", 60, 0, now)
    db.store_combat_analysis(up, _analysis(LOG), now)
    assert sorted(db.combat_players_to_fetch(now, 10)) == sorted([(ME, "Elwyn-Forever"), (MATE, "Bram-Forever")])

    class FakeClient:
        async def character(self, name, endpoint=""):
            if name == "Bram":
                raise ArmoryError(404, "x", "introuvable")
            return {"": PROFILE, "/specializations": SPECS, "/equipment": EQUIPMENT}[endpoint]

    from wowplanner.cogs import armory as armory_cog
    db.conn.execute("INSERT INTO ah_items (id, name, search, level) VALUES (10289, 'Casque', 'x', 30), "
                    "(2000, 'Bâton', 'x', 40)")
    cog = object.__new__(armory_cog.ArmoryCog)
    cog.db, cog.client, cog._combat_players_busy = db, FakeClient(), False
    armory_cog.COMBAT_PLAYERS_PAUSE = 0
    assert asyncio.run(cog.fetch_combat_players()) == (1, 1, 0)
    assert db.combat_players_to_fetch(int(time.time()), 10) == []  # rien à relire tout de suite
    run = next(r for r in db.combat_runs() if r["zone"] == "Les Mortemines")
    info = run["details"]["players"]
    assert info[ME] == {"class": "pretre", "ilvl": 37, "level": 41, "spec": "Magie de l'ombre", "points": [0, 0, 32]}
    assert MATE not in info  # introuvable : rien d'inventé
    # Le niveau est celui du moment du run : le perso qui monte ensuite ne change pas les runs déjà relevés…
    later = dict(info[ME], level=45)
    db.store_combat_player(ME, "Elwyn-Forever", later, int(time.time()))
    assert all(r["details"]["players"][ME]["level"] == 41 for r in db.combat_runs() if r["details"])
    # … et un run trop ancien n'en a pas (le niveau actuel n'est pas celui du run).
    db.COMBAT_LEVEL_WINDOW = 0
    db.conn.execute("DELETE FROM combat_run_levels")
    db.store_combat_player(ME, "Elwyn-Forever", later, int(time.time()))
    assert all("level" not in r["details"]["players"][ME] for r in db.combat_runs() if r["details"])
    db.close()


def test_trash_zones_between_bosses():
    """Les paquets de trash sont réunis par tronçon, entre deux boss, nommés d'après le boss qui suit."""
    from wowplanner.webcombat import Selection, trash_zones

    def seg(key, kind, name, start, success=None):
        return {"key": key, "kind": kind, "name": name, "start": start, "end": start + 30, "success": success}

    segments = [seg("s1", "trash", "Trash 1", 0), seg("s2", "trash", "Trash 2", 100), seg("s3", "boss", "Roccor", 200, True),
                seg("s4", "trash", "Trash 3", 300), seg("s5", "boss", "Thaurissan", 400, False),
                seg("s6", "boss", "Thaurissan", 500, True), seg("s7", "trash", "Trash 4", 600)]
    zones = trash_zones(segments)
    assert [(z["key"], [s["key"] for s in z["segments"]]) for z in zones] == [
        ("z1", ["s1", "s2"]), ("z2", ["s4"]), ("z3", ["s7"])]
    assert zones[0]["label"].startswith("Trash → Roccor") and zones[2]["label"].startswith("Trash après Thaurissan")
    run = {"id": 1, "players": [], "details": {"segments": segments}}
    sel = Selection(run, "z1")
    assert sel.keys == {"s1", "s2"} and sel.wanted == "z1"
    chips = sel.chips(run)
    order = [chips.index(x) for x in ("section=z1", "section=s3", "section=z2", "section=s5", "section=s6", "section=z3")]
    assert order == sorted(order) and 'data-kind="trash"' in chips
