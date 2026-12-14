#!/usr/bin/env bash
# Menjalankan BTC AI Bot di Mac lokal sebagai layanan launchd (pengganti systemd di VPS).
# Pemakaian: scripts/local.sh <perintah>   (lihat `scripts/local.sh help`)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="com.btc-ai-bot"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$ROOT/data/logs"
LOG="$LOG_DIR/bot.log"
PY="$ROOT/.venv/bin/python"
MYSQL="${MYSQL:-$(command -v mysql || echo /usr/local/mysql/bin/mysql)}"
DOMAIN="gui/$(id -u)"

env_get() { grep -E "^$1=" "$ROOT/.env" 2>/dev/null | tail -1 | cut -d= -f2- || true; }

cmd_venv() {
  [ -x "$PY" ] || python3 -m venv "$ROOT/.venv"
  "$PY" -m pip install -q -r "$ROOT/requirements.txt"
  echo "venv siap: $PY"
}

# Buat .env dari .env.example: mirror MEXC + password DB acak. Tidak menimpa .env yang sudah ada.
cmd_env() {
  if [ -f "$ROOT/.env" ]; then echo ".env sudah ada, tidak diubah."; return; fi
  local pw; pw="$(openssl rand -hex 16)"
  sed -e "s#^DATABASE_URL=.*#DATABASE_URL=mysql+pymysql://btc_user:${pw}@127.0.0.1:3306/btc_ai_bot#" \
      -e "s#^MEXC_BASE_URL=.*#MEXC_BASE_URL=https://contract.mexc.fm#" \
      -e "s#^MEXC_WS_URL=.*#MEXC_WS_URL=wss://contract.mexc.fm/edge#" \
      "$ROOT/.env.example" > "$ROOT/.env"
  chmod 600 "$ROOT/.env"
  echo ".env dibuat (chmod 600). Isi NANOGPT_API_KEY, LLM_MODEL, TELEGRAM_* sendiri di file itu."
}

# Buat database + user MySQL sesuai DATABASE_URL di .env. Meminta password root MySQL (diketik di terminal).
cmd_db() {
  local url; url="$(env_get DATABASE_URL)"
  [[ "$url" =~ ^mysql\+pymysql://([^:]+):([^@]+)@([^:/]+):?([0-9]*)/(.+)$ ]] \
    || { echo "DATABASE_URL di .env bukan format mysql+pymysql://user:pass@host:port/db"; exit 1; }
  local user="${BASH_REMATCH[1]}" pass="${BASH_REMATCH[2]}" host="${BASH_REMATCH[3]}" db="${BASH_REMATCH[5]}"
  echo "Membuat database '$db' dan user '$user'@'$host'. Masukkan password root MySQL:"
  "$MYSQL" -u root -p -h 127.0.0.1 <<SQL
CREATE DATABASE IF NOT EXISTS \`$db\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '$user'@'$host' IDENTIFIED BY '$pass';
ALTER USER '$user'@'$host' IDENTIFIED BY '$pass';
GRANT ALL PRIVILEGES ON \`$db\`.* TO '$user'@'$host';
FLUSH PRIVILEGES;
SQL
  echo "Database siap. Menjalankan migrasi..."
  (cd "$ROOT" && "$PY" -m alembic upgrade head)
}

cmd_install() {
  mkdir -p "$LOG_DIR" "$(dirname "$PLIST")"
  cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/caffeinate</string>
    <string>-i</string>
    <string>-s</string>
    <string>$PY</string>
    <string>-m</string>
    <string>bot</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
PLIST
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  launchctl bootstrap "$DOMAIN" "$PLIST"
  echo "Layanan terpasang dan jalan: $PLIST"
  echo "Dashboard: http://127.0.0.1:$(env_get APP_PORT | grep . || echo 8000)"
}

cmd_uninstall() {
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Layanan dihapus."
}

cmd_start()   { launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null || launchctl kickstart "$DOMAIN/$LABEL"; echo "start."; }
cmd_stop()    { launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true; echo "stop (jalan lagi saat login berikutnya atau 'start')."; }
cmd_restart() { launchctl kickstart -k "$DOMAIN/$LABEL"; echo "restart."; }

cmd_status() {
  if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
    launchctl print "$DOMAIN/$LABEL" | grep -E "^[[:space:]]+(state|pid|last exit code) =" || true
  else
    echo "layanan tidak terpasang / tidak jalan"
  fi
  curl -s --max-time 3 "http://127.0.0.1:$(env_get APP_PORT | grep . || echo 8000)/api/health" && echo || echo "health: tidak menjawab"
}

cmd_logs() { tail -n 100 -f "$LOG"; }

# Potong log bila > 50 MB (simpan 1 cadangan). Aman dijalankan kapan saja.
cmd_rotate() {
  [ -f "$LOG" ] || { echo "belum ada log"; return; }
  if [ "$(stat -f%z "$LOG")" -gt 52428800 ]; then cp "$LOG" "$LOG.1"; : > "$LOG"; echo "log diputar"; else echo "log masih kecil"; fi
}

cmd_help() {
  cat <<'H'
scripts/local.sh venv       buat .venv + install requirements
scripts/local.sh env        buat .env (mirror MEXC + password DB acak), tidak menimpa
scripts/local.sh db         buat database+user MySQL (minta password root) lalu migrasi
scripts/local.sh install    pasang layanan launchd (auto-start saat login, auto-restart, caffeinate)
scripts/local.sh uninstall  hapus layanan
scripts/local.sh start|stop|restart|status|logs|rotate
H
}

case "${1:-help}" in
  venv) cmd_venv ;; env) cmd_env ;; db) cmd_db ;;
  install) cmd_install ;; uninstall) cmd_uninstall ;;
  start) cmd_start ;; stop) cmd_stop ;; restart) cmd_restart ;;
  status) cmd_status ;; logs) cmd_logs ;; rotate) cmd_rotate ;;
  *) cmd_help ;;
esac
