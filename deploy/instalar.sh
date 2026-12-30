#!/usr/bin/env bash
# =============================================================================
#  SHOWREEL REFEITORIO — instalador para Debian 12 / Ubuntu 22.04+ (LXC ou VM)
#
#  Uso (como root, dentro do contentor/VM, na pasta da aplicação):
#      bash deploy/instalar.sh                 instala ou atualiza
#      bash deploy/instalar.sh --reconfigurar  volta a fazer as perguntas do .env
#      MODE=nativo bash deploy/instalar.sh     instala sem Docker (serviço systemd)
#
#  Voltar a correr o script atualiza a aplicação e mantém os dados e o .env.
#  Os dados (base de dados, PDFs, fotografias de perfil) ficam em $INSTALL_DIR/data e NUNCA são
#  substituídos: antes de atualizar é feita uma cópia de segurança e, no fim, confirma-se que nada se perdeu.
# =============================================================================
set -Eeuo pipefail

APP="showreel-refeitorio"
INSTALL_DIR="${INSTALL_DIR:-/opt/showreel-refeitorio}"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/refeitorio}"
MODE="${MODE:-}"
RECONFIG=0
[[ "${1:-}" == "--reconfigurar" ]] && RECONFIG=1

# ------------------------------------------------------------------ mensagens
C_Y=$'\e[1;33m'; C_G=$'\e[1;32m'; C_R=$'\e[1;31m'; C_B=$'\e[1;36m'; C_0=$'\e[0m'
step() { echo; echo "${C_B}==> $*${C_0}"; }
ok()   { echo "${C_G}  ✔ $*${C_0}"; }
warn() { echo "${C_Y}  ! $*${C_0}"; }
die()  { echo "${C_R}  ✘ $*${C_0}" >&2; exit 1; }
trap 'die "Falhou na linha $LINENO. Veja a mensagem acima."' ERR

ask() {  # ask VAR "Pergunta" "predefinição"
  local __var="$1" __q="$2" __def="${3:-}" __ans
  read -r -p "  $__q${__def:+ [$__def]}: " __ans || true
  printf -v "$__var" '%s' "${__ans:-$__def}"
}
ask_secret() {  # ask_secret VAR "Pergunta" "predefinição"
  local __var="$1" __q="$2" __def="${3:-}" __ans
  read -r -s -p "  $__q${__def:+ [Enter = $__def]}: " __ans || true; echo
  printf -v "$__var" '%s' "${__ans:-$__def}"
}
no_quote() {  # valores do .env vão entre plicas: não podem conter '
  [[ "$2" != *"'"* ]] || die "O valor de $1 não pode conter o carácter '"
}
randpw() { tr -dc 'A-Za-z0-9' </dev/urandom | head -c "${1:-16}" || true; }

# ------------------------------------------------------------------ verificações
[[ $EUID -eq 0 ]] || die "Execute como root (ex.: sudo bash deploy/instalar.sh)."
[[ -f "$SRC_DIR/main.py" && -f "$SRC_DIR/docker-compose.yml" ]] || die "Não encontrei a aplicação em $SRC_DIR."
. /etc/os-release
[[ "${ID:-}" == "debian" || "${ID:-}" == "ubuntu" || "${ID_LIKE:-}" == *debian* ]] || die "Sistema não suportado ($PRETTY_NAME). Use Debian 12 ou Ubuntu."

echo "${C_Y}"
echo "  ╔══════════════════════════════════════════════╗"
echo "  ║        SHOWREEL REFEITORIO — instalação       ║"
echo "  ╚══════════════════════════════════════════════╝${C_0}"
echo "  Sistema: $PRETTY_NAME   ·   Destino: $INSTALL_DIR"

if [[ -z "$MODE" ]]; then
  if [[ -f "$INSTALL_DIR/.modo" ]]; then
    MODE="$(cat "$INSTALL_DIR/.modo")"
  else
    echo
    echo "  Como quer executar a aplicação?"
    echo "    1) Docker (recomendado)"
    echo "    2) Sem Docker — serviço do sistema (útil se o Docker não funcionar no contentor)"
    ask CHOICE "Escolha 1 ou 2" "1"
    [[ "$CHOICE" == "2" ]] && MODE="nativo" || MODE="docker"
  fi
fi
[[ "$MODE" == "docker" || "$MODE" == "nativo" ]] || die "MODE tem de ser 'docker' ou 'nativo'."
ok "Modo: $MODE"

# ------------------------------------------------------------------ pacotes base
step "A instalar pacotes base"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq curl ca-certificates tar sqlite3 openssl cron tzdata >/dev/null
timedatectl set-timezone Europe/Lisbon 2>/dev/null || ln -sf /usr/share/zoneinfo/Europe/Lisbon /etc/localtime
systemctl enable --now cron >/dev/null 2>&1 || true
ok "Pacotes base instalados (fuso horário: Europe/Lisbon)"

# ------------------------------------------------------------------ proteção dos dados (atualizações)
DB_FILE="$INSTALL_DIR/data/refeitorio.db"
db_counts() {  # "contas pedidos ementas" — usado para confirmar que a atualização não perdeu nada
  sqlite3 -readonly "$DB_FILE" "SELECT (SELECT COUNT(*) FROM users)||' '||(SELECT COUNT(*) FROM orders)||' '||(SELECT COUNT(*) FROM menus);" 2>/dev/null || echo ""
}
BEFORE_COUNTS=""
if [[ -s "$DB_FILE" ]]; then
  step "Cópia de segurança dos dados antes de atualizar"
  mkdir -p "$BACKUP_DIR"
  PRE="$BACKUP_DIR/antes-da-atualizacao-$(date +%Y-%m-%d_%H%M%S)"
  sqlite3 "$DB_FILE" ".backup '$PRE.db'" || die "Não foi possível copiar a base de dados — a atualização foi cancelada para não arriscar os dados."
  tar -czf "$PRE-ficheiros.tgz" -C "$INSTALL_DIR" .env data/pdfs data/secret.key 2>/dev/null || true
  BEFORE_COUNTS="$(db_counts)"
  ok "Dados copiados para $PRE.db (contas/pedidos/ementas: ${BEFORE_COUNTS:-?})"
fi

# ------------------------------------------------------------------ ficheiros
step "A copiar a aplicação para $INSTALL_DIR"
mkdir -p "$INSTALL_DIR/data"
if [[ "$SRC_DIR" != "$INSTALL_DIR" ]]; then
  tar -C "$SRC_DIR" \
      --exclude=./.venv --exclude=./data --exclude=./data-demo --exclude=./shots --exclude=./dist \
      --exclude=./.env --exclude='*/__pycache__' --exclude='*.bat' \
      -cf - . | tar -C "$INSTALL_DIR" -xf -
fi
ok "Ficheiros copiados (dados e .env existentes foram mantidos)"

# ------------------------------------------------------------------ configuração (.env)
ENV_FILE="$INSTALL_DIR/.env"
if [[ ! -f "$ENV_FILE" || $RECONFIG -eq 1 ]]; then
  step "Configuração (Enter aceita o valor entre parênteses)"
  echo "  — Acesso e rede —"
  ask APP_PORT "Porta da aplicação" "8080"
  ask ADMIN_USER "Utilizador da cozinha" "cozinha"
  DEF_PASS="$(randpw 14)"
  ask_secret ADMIN_PASS "Palavra-passe da cozinha" "$DEF_PASS"
  no_quote ADMIN_PASS "$ADMIN_PASS"
  ask APP_URL "Endereço público com https (vazio se ainda não tiver)" ""
  echo
  echo "  — Email (SMTP) — necessário para os PDFs e para confirmar as contas de Administração —"
  echo "    Microsoft 365: smtp.office365.com porta 587 · Gmail: smtp.gmail.com porta 465"
  ask SMTP_HOST "Servidor SMTP (vazio para configurar depois)" ""
  SMTP_PORT=587; SMTP_USER=""; SMTP_PASS=""; SMTP_FROM=""; KITCHEN_EMAIL=""
  if [[ -n "$SMTP_HOST" ]]; then
    ask SMTP_PORT "Porta SMTP" "587"
    ask SMTP_USER "Utilizador SMTP (normalmente o email)" ""
    ask_secret SMTP_PASS "Palavra-passe SMTP" ""
    no_quote SMTP_PASS "$SMTP_PASS"
    ask SMTP_FROM "Remetente" "$SMTP_USER"
  fi
  ask KITCHEN_EMAIL "Email da cozinha (recebe os PDFs)" ""
  SMTP_SECURE=false; [[ "$SMTP_PORT" == "465" ]] && SMTP_SECURE=true
  COOKIE_SECURE=false; [[ "$APP_URL" == https://* ]] && COOKIE_SECURE=true
  SECRET_KEY="$(openssl rand -hex 32)"
  [[ -f "$ENV_FILE" ]] && cp "$ENV_FILE" "$ENV_FILE.anterior-$(date +%Y%m%d-%H%M%S)"

  cat >"$ENV_FILE" <<EOF
# SHOWREEL REFEITORIO — gerado pelo instalador em $(date '+%d/%m/%Y %H:%M')
# Para alterar: edite este ficheiro e volte a correr  bash $INSTALL_DIR/deploy/instalar.sh
ADMIN_USER='$ADMIN_USER'
ADMIN_PASS='$ADMIN_PASS'

# Administração: o servidor gera credenciais iniciais (mostradas no fim da instalação e em
# data/credenciais-iniciais.txt). Servem só para criar a conta de Administração, confirmada por email.
SYSADMIN_USER=administrador
SYSADMIN_PASS=
APP_URL='$APP_URL'

SMTP_HOST='$SMTP_HOST'
SMTP_PORT=$SMTP_PORT
SMTP_USER='$SMTP_USER'
SMTP_PASS='$SMTP_PASS'
SMTP_SECURE=$SMTP_SECURE
SMTP_STARTTLS=true
SMTP_FROM='$SMTP_FROM'
KITCHEN_EMAIL='$KITCHEN_EMAIL'

APP_PORT=$APP_PORT
ORDER_DEADLINE_TIME=16:00
AUTO_PRINT_TIME=17:00
DEADLINE_WEEKDAYS_ONLY=true
AUTO_ORDERS_LIST=true
APP_TIMEZONE=Europe/Lisbon
SECRET_KEY=$SECRET_KEY
SESSION_DAYS=30
COOKIE_SECURE=$COOKIE_SECURE
APP_DOMAIN=refeitorio.local
EOF
  chmod 600 "$ENV_FILE"
  SHOW_ADMIN_PASS="$ADMIN_PASS"
  ok "Configuração guardada em $ENV_FILE"
else
  ok "Configuração existente mantida ($ENV_FILE). Use --reconfigurar para a refazer."
  # O prazo dos pedidos é às 16h00 e a impressão automática da lista às 17h00 (AUTO_PRINT_TIME).
  # Só muda se ainda estiver num dos valores usados por versões anteriores (outros valores são mantidos).
  if grep -qE "^ORDER_DEADLINE_TIME=['\"]?(14:30|15:00|15:30)['\"]?\s*$" "$ENV_FILE"; then
    OLD_DL="$(grep -E '^ORDER_DEADLINE_TIME=' "$ENV_FILE" | head -1 | cut -d= -f2 | tr -d "'\" ")"
    sed -i -E "s/^ORDER_DEADLINE_TIME=.*/ORDER_DEADLINE_TIME=16:00/" "$ENV_FILE"
    ok "Prazo dos pedidos atualizado: ${OLD_DL} → 16:00"
  fi
  if grep -qE "^AUTO_PRINT_TIME=['\"]?(15:00|15:30)['\"]?\s*$" "$ENV_FILE"; then
    OLD_PR="$(grep -E '^AUTO_PRINT_TIME=' "$ENV_FILE" | head -1 | cut -d= -f2 | tr -d "'\" ")"
    sed -i -E "s/^AUTO_PRINT_TIME=.*/AUTO_PRINT_TIME=17:00/" "$ENV_FILE"
    ok "Impressão automática da lista atualizada: ${OLD_PR} → 17:00"
  fi
  # convites no próprio dia (almoço sem escolha) e jantares de convidados: até às 16h00
  for VAR in SAME_DAY_GUESTS_TIME DINNER_GUESTS_TIME; do
    if grep -qE "^${VAR}=['\"]?14:30['\"]?\s*$" "$ENV_FILE"; then
      sed -i -E "s/^${VAR}=.*/${VAR}=16:00/" "$ENV_FILE"
      ok "${VAR}: convites até às 16:00"
    fi
  done
fi
APP_PORT="$(grep -E '^APP_PORT=' "$ENV_FILE" | cut -d= -f2 | tr -d "'\"" || true)"
APP_PORT="${APP_PORT:-8080}"

# ------------------------------------------------------------------ instalação
# Se o Docker não conseguir correr contentores nesta máquina, muda sozinho para o modo sem Docker.
docker_fallback() {
  warn "$1"
  [[ -n "${2:-}" ]] && printf '%s\n' "$2" | tail -n 3 | sed 's/^/      /'
  if grep -qiE 'ip_unprivileged_port_start|reopen fd|apparmor|permission denied' <<<"${2:-}"; then
    warn "É um problema conhecido do Docker dentro de contentores LXC do Proxmox (versões recentes do runc/containerd)."
  fi
  warn "A mudar automaticamente para o modo SEM Docker — a aplicação funciona exatamente igual."
  (cd "$INSTALL_DIR" 2>/dev/null && docker compose down --remove-orphans >/dev/null 2>&1) || true
  systemctl disable --now docker.socket docker containerd >/dev/null 2>&1 || true
  MODE="nativo"
}

if [[ "$MODE" == "docker" ]]; then
  step "A instalar o Docker"
  if ! command -v docker >/dev/null 2>&1; then
    curl -fsSL https://get.docker.com | sh >/dev/null 2>&1 || true
  fi
  systemctl enable --now docker >/dev/null 2>&1 || true
  if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
    docker_fallback "Não foi possível instalar o Docker / docker compose."
  elif ! docker info >/dev/null 2>&1; then
    docker_fallback "O serviço Docker não arranca nesta máquina."
  else
    ok "Docker $(docker --version | awk '{print $3}' | tr -d ,) instalado"
    step "A testar se o Docker consegue correr contentores aqui"
    if PROBE="$(docker run --rm hello-world 2>&1)"; then
      ok "O Docker corre contentores normalmente"
    else
      docker_fallback "O Docker está instalado mas não consegue correr contentores neste sistema:" "$PROBE"
    fi
  fi
fi

if [[ "$MODE" == "docker" ]]; then
  step "A construir e arrancar a aplicação (pode demorar alguns minutos na primeira vez)"
  systemctl disable --now refeitorio >/dev/null 2>&1 || true
  cd "$INSTALL_DIR"
  if OUT="$(docker compose up -d --build --remove-orphans 2>&1)"; then
    ok "Contentor a correr"
  else
    docker_fallback "O contentor da aplicação não arrancou:" "$OUT"
  fi
  cd /
fi

if [[ "$MODE" == "nativo" ]]; then
  step "A instalar o Python e as bibliotecas"
  apt-get install -y -qq python3 python3-venv python3-pip >/dev/null
  id refeitorio >/dev/null 2>&1 || useradd --system --home "$INSTALL_DIR" --shell /usr/sbin/nologin refeitorio
  python3 -m venv "$INSTALL_DIR/.venv"
  "$INSTALL_DIR/.venv/bin/pip" install -q --upgrade pip
  "$INSTALL_DIR/.venv/bin/pip" install -q -r "$INSTALL_DIR/requirements.txt"
  chown -R refeitorio:refeitorio "$INSTALL_DIR/data"
  chown root:refeitorio "$ENV_FILE"; chmod 640 "$ENV_FILE"
  ok "Python $(python3 --version | awk '{print $2}') e bibliotecas instalados"

  step "A criar o serviço do sistema"
  if command -v docker >/dev/null 2>&1 && [[ -f "$INSTALL_DIR/docker-compose.yml" ]]; then
    (cd "$INSTALL_DIR" && docker compose down >/dev/null 2>&1) || true
  fi
  cat >/etc/systemd/system/refeitorio.service <<EOF
[Unit]
Description=SHOWREEL REFEITORIO
After=network-online.target
Wants=network-online.target

[Service]
User=refeitorio
Group=refeitorio
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=$ENV_FILE
Environment=DATA_DIR=$INSTALL_DIR/data
Environment=TZ=Europe/Lisbon
ExecStart=$INSTALL_DIR/.venv/bin/python $INSTALL_DIR/main.py --host 0.0.0.0 --port \${APP_PORT}
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=full
ReadWritePaths=$INSTALL_DIR/data

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable refeitorio >/dev/null 2>&1
  systemctl restart refeitorio
  ok "Serviço 'refeitorio' ativo (arranca sozinho quando o servidor liga)"
fi
echo "$MODE" >"$INSTALL_DIR/.modo"

# ------------------------------------------------------------------ verificar
step "A verificar se a aplicação responde"
for i in $(seq 1 90); do
  if curl -fsS "http://127.0.0.1:$APP_PORT/healthz" >/dev/null 2>&1; then ok "A aplicação responde na porta $APP_PORT"; break; fi
  sleep 2
  if [[ $i -eq 90 ]]; then
    if [[ "$MODE" == "docker" ]]; then docker compose -f "$INSTALL_DIR/docker-compose.yml" logs --tail 40 || true
    else journalctl -u refeitorio -n 40 --no-pager || true; fi
    die "A aplicação não respondeu. Veja os registos acima."
  fi
done

# ------------------------------------------------------------------ confirmar que os dados se mantiveram
if [[ -n "$BEFORE_COUNTS" ]]; then
  sleep 2
  AFTER_COUNTS="$(db_counts)"
  read -r B_U B_O B_M <<<"$BEFORE_COUNTS"
  read -r A_U A_O A_M <<<"${AFTER_COUNTS:-? ? ?}"
  if [[ -z "$AFTER_COUNTS" ]]; then
    warn "Não consegui contar os registos depois da atualização (a cópia de antes está em $PRE.db)."
  elif (( A_U >= B_U && A_O >= B_O && A_M >= B_M )); then
    ok "Dados mantidos: $A_U contas, $A_O pedidos, $A_M ementas"
  else
    warn "ATENÇÃO: há menos registos do que antes da atualização (antes: $BEFORE_COUNTS · agora: $AFTER_COUNTS)."
    warn "A cópia feita antes da atualização está em $PRE.db — fale com o suporte antes de continuar a usar a app."
  fi
fi

# ------------------------------------------------------------------ cópias de segurança
step "A configurar cópias de segurança diárias"
cat >/usr/local/bin/refeitorio-backup <<EOF
#!/usr/bin/env bash
# Cópia de segurança diária do SHOWREEL REFEITORIO (guarda 30 dias)
set -e
DEST="$BACKUP_DIR"
mkdir -p "\$DEST"
STAMP="\$(date +%Y-%m-%d_%H%M)"
sqlite3 "$INSTALL_DIR/data/refeitorio.db" ".backup '\$DEST/refeitorio-\$STAMP.db'"
tar -czf "\$DEST/ficheiros-\$STAMP.tgz" -C "$INSTALL_DIR" .env data/pdfs data/secret.key 2>/dev/null || true
find "\$DEST" -type f -mtime +30 -delete
echo "Cópia guardada em \$DEST (\$STAMP)"
EOF
chmod 750 /usr/local/bin/refeitorio-backup
echo "30 2 * * * root /usr/local/bin/refeitorio-backup >/dev/null 2>&1" >/etc/cron.d/refeitorio-backup
/usr/local/bin/refeitorio-backup >/dev/null 2>&1 && ok "Primeira cópia feita em $BACKUP_DIR (todos os dias às 02h30)" \
  || warn "A primeira cópia falhou (será tentada de novo às 02h30)"

# ------------------------------------------------------------------ resumo
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "${C_G}  ════════════════════════════════════════════════════════════"
APP_VERSION="$(sed -nE 's/^__version__ = "([^"]+)".*/\1/p' "$INSTALL_DIR/server/version.py" 2>/dev/null)"
echo "   Grupo Nova Imagem Refeitório instalado com sucesso!"
echo "  ════════════════════════════════════════════════════════════${C_0}"
echo "   Versão instalada:     v${APP_VERSION:-?}"
echo "   Abrir no browser:     http://${IP:-IP-DO-SERVIDOR}:$APP_PORT"
echo "   Cozinha:              $(grep -E '^ADMIN_USER=' "$ENV_FILE" | cut -d= -f2 | tr -d "'")${SHOW_ADMIN_PASS:+  /  $SHOW_ADMIN_PASS}"
INITIAL_FILE="$INSTALL_DIR/data/credenciais-iniciais.txt"
for _ in 1 2 3 4 5 6 7 8 9 10; do [[ -f "$INITIAL_FILE" ]] && break; sleep 1; done
if [[ -f "$INITIAL_FILE" ]]; then
  echo "${C_Y}   Administração — CREDENCIAIS INICIAIS (guarde-as):${C_0}"
  echo "                         utilizador:    $(awk -F': +' '/^Utilizador/ {print $2}' "$INITIAL_FILE")"
  echo "                         palavra-passe: $(awk -F': +' '/^Palavra-passe/ {print $2}' "$INITIAL_FILE")"
  echo "                         Entre em «Administração» e crie a sua conta (confirmada por email);"
  echo "                         depois disso estas credenciais deixam de funcionar."
else
  echo "   Administração:        entre com a sua conta de Administração (confirmada por email)."
  if [[ "$MODE" == "docker" ]]; then
    echo "                         Perdeu o acesso?  cd $INSTALL_DIR && docker compose exec refeitorio python main.py --repor-admin"
  else
    echo "                         Perdeu o acesso?  cd $INSTALL_DIR && runuser -u refeitorio -- .venv/bin/python main.py --repor-admin"
  fi
fi
echo "   Configuração:         $ENV_FILE"
echo "   Dados:                $INSTALL_DIR/data   ·   Cópias: $BACKUP_DIR"
echo "   Atualizar:            volte a correr o comando de instalação no Proxmox e escolha «Atualizar»"
if [[ "$MODE" == "docker" ]]; then
  echo "   Registos:             cd $INSTALL_DIR && docker compose logs -f"
else
  echo "   Registos:             journalctl -u refeitorio -f"
fi
if ! grep -qE "^SMTP_HOST='?[^'\" ]" "$ENV_FILE"; then
  echo "${C_Y}   ! O email ainda não está configurado: edite $ENV_FILE e volte a correr o instalador.${C_0}"
fi
echo "${C_Y}   ! Para instalar no telemóvel é preciso HTTPS (ver README, secção 3.5).${C_0}"
echo
