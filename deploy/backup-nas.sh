#!/usr/bin/env bash
# Envoie la sauvegarde de la base WoW Planner sur un NAS, en SFTP (recommandé) ou en FTP / FTPS.
#
# 1. Fait une sauvegarde fraîche (python -m wowplanner.backup, dans le conteneur ou le venv).
# 2. L'envoie sur le NAS sous un nom temporaire, puis la renomme : jamais de fichier à moitié copié côté NAS.
# 3. Ne garde sur le NAS que les NAS_KEEP plus récentes.
#
# Installation (sur le serveur) :
#   cp deploy/backup-nas.conf.example deploy/backup-nas.conf && chmod 600 deploy/backup-nas.conf
#   (le remplir), tester : deploy/backup-nas.sh
#   puis crontab -e : 30 5 * * * /chemin/vers/wowplanner/deploy/backup-nas.sh >> /var/log/wowplanner-backup.log 2>&1
#
# SFTP : authentification par clé SSH (ssh-keygen, puis ssh-copy-id sur le NAS), sans mot de passe.
# FTP : avec curl ; le mot de passe est dans backup-nas.conf (chmod 600). Préférer FTPS (ftps://) : en FTP simple, le
# mot de passe et la base passent en clair sur le réseau.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONF="${BACKUP_CONF:-$HERE/backup-nas.conf}"
[[ -f "$CONF" ]] || { echo "Configuration absente : $CONF (copie backup-nas.conf.example)" >&2; exit 1; }
# shellcheck source=/dev/null
source "$CONF"

: "${NAS_URL:?renseigne NAS_URL dans $CONF}"
DATA_DIR_HOST="${DATA_DIR_HOST:-$HERE/../data}"
CONTAINER="${CONTAINER-wowplanner}"
NAS_KEEP="${NAS_KEEP:-30}"
SSH_KEY="${SSH_KEY:-}"
NAS_PASSWORD="${NAS_PASSWORD:-}"

say() { echo "$(date '+%F %T') $*"; }

# ------------------------------------------------------------------ 1. sauvegarde fraîche
if [[ -n "$CONTAINER" ]]; then
  inside="$(docker exec "$CONTAINER" python -m wowplanner.backup)"
  file="$DATA_DIR_HOST/backups/$(basename "$inside")"
else
  # Sans Docker (service systemd) : le venv du projet.
  file="$(cd "$HERE/.." && DATA_DIR="$DATA_DIR_HOST" "${PYTHON:-.venv/bin/python}" -m wowplanner.backup)"
fi
[[ -s "$file" ]] || { say "ÉCHEC : sauvegarde introuvable ($file)"; exit 1; }
name="$(basename "$file")"
say "Sauvegarde prête : $name ($(du -h "$file" | cut -f1))"

# ------------------------------------------------------------------ 2 et 3. envoi et rotation sur le NAS
scheme="${NAS_URL%%://*}"
rest="${NAS_URL#*://}"
hostpart="${rest%%/*}"
remote_dir="/${rest#*/}"
[[ "$rest" == */* ]] || remote_dir="/"
remote_dir="${remote_dir%/}"

old_ones() {  # lit une liste de noms sur l'entrée, écrit ceux à supprimer (au-delà des NAS_KEEP plus récents)
  grep -E '^wowplanner-[0-9]{4}-[0-9]{2}-[0-9]{2}\.db\.gz$' | sort | head -n "-$NAS_KEEP" || true
}

case "$scheme" in
  sftp)
    port=22
    if [[ "$hostpart" == *:* ]]; then port="${hostpart##*:}"; hostpart="${hostpart%:*}"; fi
    opts=(-q -P "$port" -o BatchMode=yes)
    [[ -n "$SSH_KEY" ]] && opts+=(-i "$SSH_KEY")
    sftp "${opts[@]}" -b - "$hostpart" <<EOF
-mkdir ${remote_dir:-/}
cd ${remote_dir:-/}
put "$file" "$name.part"
-rm "$name"
rename "$name.part" "$name"
EOF
    listing="$(echo "ls -1 ${remote_dir:-/}" | sftp "${opts[@]}" -b - "$hostpart" | sed 's#.*/##')"
    doomed="$(printf '%s\n' "$listing" | old_ones)"
    if [[ -n "$doomed" ]]; then
      printf '%s\n' "$doomed" | sed "s#.*#rm \"${remote_dir}/&\"#" | sftp "${opts[@]}" -b - "$hostpart"
    fi
    ;;
  ftp|ftps)
    # Chemins relatifs au dossier de connexion FTP (la racine du partage sur la plupart des NAS).
    rel="${remote_dir#/}"
    url="ftp://$hostpart/${rel:+$rel/}"
    curl_opts=(--silent --show-error --fail --ftp-create-dirs)
    [[ "$scheme" == ftps ]] && curl_opts+=(--ssl-reqd)
    [[ -n "$NAS_PASSWORD" ]] && curl_opts+=(--user "${NAS_USER:?renseigne NAS_USER}:$NAS_PASSWORD")
    curl "${curl_opts[@]}" -T "$file" "$url$name.part" \
      -Q "-RNFR $name.part" -Q "-RNTO $name"  # après l'envoi, curl est déjà dans le dossier
    doomed="$(curl "${curl_opts[@]}" --list-only "$url" | tr -d '\r' | old_ones)"
    for old in $doomed; do
      curl "${curl_opts[@]}" -o /dev/null -Q "DELE ${rel:+$rel/}$old" "$url"
    done
    ;;
  *)
    say "ÉCHEC : NAS_URL doit commencer par sftp://, ftps:// ou ftp:// ($NAS_URL)"; exit 1 ;;
esac

say "Envoyée sur le NAS ($scheme://$hostpart$remote_dir/$name)${doomed:+, retirée(s) : $(echo $doomed)}"
