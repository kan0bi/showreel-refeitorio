#!/usr/bin/env bash
# =============================================================================
#  SHOWREEL REFEITORIO — instalador num único comando
#
#  No SHELL DO PROXMOX (nó → Shell), como root:
#
#    bash -c "$(wget -qLO - https://github.com/kan0bi/showreel-refeitorio/raw/main/instalar-proxmox.sh)"
#
#  O que faz, conforme onde é executado:
#    • no Proxmox  → cria um contentor LXC Debian 12 e instala a aplicação lá dentro
#                    (ou atualiza um contentor que já a tenha);
#    • numa VM/contentor Debian ou Ubuntu → instala ou atualiza a aplicação nessa máquina.
#
#  De onde vem a aplicação (por ordem):
#    1. variável SOURCE: link .tar.gz, "utilizador/repositório" do GitHub ou ficheiro local
#       ex.:  SOURCE=/root/showreel-refeitorio.tar.gz bash instalar-proxmox.sh
#    2. ficheiro showreel-refeitorio.tar.gz na pasta atual
#    3. o repositório GitHub definido em GITHUB_REPO (linha abaixo)
# =============================================================================
GITHUB_REPO="${GITHUB_REPO:-kan0bi/showreel-refeitorio}"   # repositório de onde a aplicação é descarregada
BRANCH="${BRANCH:-main}"

set -Eeuo pipefail
INSTALL_DIR="/opt/showreel-refeitorio"
SOURCE="${SOURCE:-}"
MODE="${MODE:-}"

C_Y=$'\e[1;33m'; C_G=$'\e[1;32m'; C_R=$'\e[1;31m'; C_B=$'\e[1;36m'; C_D=$'\e[2m'; C_0=$'\e[0m'
step() { echo; echo "${C_B}==> $*${C_0}"; }
ok()   { echo "${C_G}  ✔ $*${C_0}"; }
warn() { echo "${C_Y}  ! $*${C_0}"; }
die()  { echo "${C_R}  ✘ $*${C_0}" >&2; exit 1; }
trap 'die "Falhou na linha $LINENO. Veja a mensagem acima."' ERR
ask() {  # ask VAR "Pergunta" "predefinição"
  local __var="$1" __q="$2" __def="${3:-}" __ans
  read -r -p "  $__q${__def:+ [$__def]}: " __ans </dev/tty || true
  printf -v "$__var" '%s' "${__ans:-$__def}"
}
ask_secret() {
  local __var="$1" __q="$2" __def="${3:-}" __ans
  read -r -s -p "  $__q${__def:+ [Enter = $__def]}: " __ans </dev/tty || true; echo
  printf -v "$__var" '%s' "${__ans:-$__def}"
}
randpw() { tr -dc 'A-Za-z0-9' </dev/urandom | head -c "${1:-16}" || true; }
TMP="$(mktemp -d /tmp/refeitorio.XXXXXX)"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

header() {
  clear 2>/dev/null || true
  echo "${C_Y}"
  cat <<'ART'
   ____  _   _  _____        ______  _____ _____ _
  / ___|| | | |/ _ \ \      / /  _ \| ____| ____| |
  \___ \| |_| | | | \ \ /\ / /| |_) |  _| |  _| | |
   ___) |  _  | |_| |\ V  V / |  _ <| |___| |___| |___
  |____/|_| |_|\___/  \_/\_/  |_| \_\_____|_____|_____|
                    R E F E I T O R I O
ART
  echo "${C_0}"
}

# ------------------------------------------------------------------ obter a aplicação
# Resultado: $TMP/app.tar.gz validado e $STRIP (componentes a retirar ao extrair)
fetch_app() {
  step "A obter a aplicação"
  if [[ -z "$SOURCE" && -f "./showreel-refeitorio.tar.gz" ]]; then SOURCE="$PWD/showreel-refeitorio.tar.gz"; fi
  if [[ -z "$SOURCE" && -f "$INSTALL_DIR/.origem" ]]; then SOURCE="$(cat "$INSTALL_DIR/.origem")"; fi
  if [[ -z "$SOURCE" ]]; then
    if [[ "$GITHUB_REPO" == O-SEU-UTILIZADOR/* ]]; then
      echo "  Indique de onde descarregar a aplicação:"
      echo "   - utilizador/repositório do GitHub (ex.: empresa/showreel-refeitorio)"
      echo "   - ou um link para o ficheiro .tar.gz, ou o caminho de um ficheiro neste servidor"
      ask SOURCE "Origem" ""
      [[ -n "$SOURCE" ]] || die "Sem origem não é possível instalar."
    else
      SOURCE="$GITHUB_REPO"
    fi
  fi
  if [[ "$SOURCE" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ && ! -e "$SOURCE" ]]; then
    SOURCE="https://github.com/$SOURCE/archive/refs/heads/$BRANCH.tar.gz"
  fi
  if [[ -f "$SOURCE" ]]; then
    cp "$SOURCE" "$TMP/app.tar.gz"
  else
    command -v curl >/dev/null 2>&1 || { apt-get update -qq && apt-get install -y -qq curl ca-certificates >/dev/null; }
    curl -fsSL "$SOURCE" -o "$TMP/app.tar.gz" || die "Não consegui descarregar $SOURCE (o repositório é público? o link está certo?)"
  fi
  local main
  tar -tzf "$TMP/app.tar.gz" >"$TMP/lista" 2>/dev/null || die "O ficheiro obtido não é um pacote .tar.gz válido."
  main="$(grep -E '(^|/)main\.py$' "$TMP/lista" | awk -F/ '{print NF-1, $0}' | sort -n | awk 'NR==1 {print $2}' || true)"
  [[ -n "$main" ]] || die "O ficheiro descarregado não contém a aplicação (main.py não encontrado)."
  STRIP="$(awk -F/ '{print NF-1}' <<<"$main")"
  grep -qE '(^|/)deploy/instalar\.sh$' "$TMP/lista" || die "O pacote não contém deploy/instalar.sh."
  ok "Aplicação obtida de: $SOURCE"
}

# ------------------------------------------------------------------ instalar nesta máquina (VM / contentor)
install_here() {
  [[ $EUID -eq 0 ]] || die "Execute como root."
  fetch_app
  rm -rf /root/refeitorio-src && mkdir -p /root/refeitorio-src
  tar -xzf "$TMP/app.tar.gz" -C /root/refeitorio-src --strip-components="$STRIP"
  MODE="$MODE" bash /root/refeitorio-src/deploy/instalar.sh </dev/tty
  echo "$SOURCE" >"$INSTALL_DIR/.origem"
}

# ------------------------------------------------------------------ Proxmox: atualizar contentor
update_ct() {
  local ctid="$1"
  [[ "$(pct status "$ctid" 2>/dev/null)" == *running* ]] || die "O contentor $ctid não existe ou não está ligado."
  pct exec "$ctid" -- test -f "$INSTALL_DIR/.env" || die "O contentor $ctid não tem o SHOWREEL REFEITORIO instalado."
  if [[ -z "$SOURCE" ]]; then SOURCE="$(pct exec "$ctid" -- cat "$INSTALL_DIR/.origem" 2>/dev/null || true)"; fi
  fetch_app
  step "Cópia de segurança antes de atualizar"
  pct exec "$ctid" -- /usr/local/bin/refeitorio-backup || warn "Cópia de segurança falhou (continua)."
  push_and_install "$ctid"
  ok "Contentor $ctid atualizado"
}

push_and_install() {
  local ctid="$1"
  step "A copiar a aplicação para o contentor $ctid"
  pct push "$ctid" "$TMP/app.tar.gz" /root/refeitorio.tar.gz
  pct exec "$ctid" -- bash -c "rm -rf /root/refeitorio-src && mkdir -p /root/refeitorio-src && \
    tar -xzf /root/refeitorio.tar.gz -C /root/refeitorio-src --strip-components=$STRIP && rm /root/refeitorio.tar.gz"
  ok "Aplicação copiada"
  step "A correr o instalador dentro do contentor"
  pct exec "$ctid" -- env MODE="$MODE" TERM="${TERM:-xterm}" bash /root/refeitorio-src/deploy/instalar.sh </dev/tty
  printf '%s\n' "$SOURCE" | pct exec "$ctid" -- tee "$INSTALL_DIR/.origem" >/dev/null
}

# ------------------------------------------------------------------ Proxmox: novo contentor
create_ct() {
  local NEXT_ID DEF_STORAGE TSTORE TEMPLATE NAME NET DEF_ROOTPW
  NEXT_ID="$(pvesh get /cluster/nextid 2>/dev/null || echo 120)"
  DEF_STORAGE="$(pvesm status -content rootdir 2>/dev/null | awk 'NR>1 && $3=="active" {print $1; exit}')"
  TSTORE="$(pvesm status -content vztmpl 2>/dev/null | awk 'NR>1 && $3=="active" {print $1; exit}')"
  TSTORE="${TSTORE:-local}"
  DEF_ROOTPW="$(randpw 14)"

  CTID="$NEXT_ID"; CT_HOSTNAME="refeitorio"; CORES=2; MEMORY=1024; DISK=8
  STORAGE="${DEF_STORAGE:-local-lvm}"; BRIDGE="vmbr0"; IPMODE="dhcp"; GW=""; VLAN=""; ROOTPW="$DEF_ROOTPW"
  MODE="${MODE:-docker}"

  echo
  echo "  1) Instalação rápida (predefinições)  ${C_D}CT $CTID · 2 vCPU · 1024 MB · 8 GB em $STORAGE · vmbr0 · DHCP · Docker${C_0}"
  echo "  2) Instalação avançada (escolher tudo)"
  ask KIND "Escolha" "1"
  if [[ "$KIND" == "2" ]]; then
    step "Definições do contentor (Enter aceita o valor entre parênteses)"
    ask CTID "Número do contentor (CT ID)" "$CTID"
    ask CT_HOSTNAME "Nome do contentor" "$CT_HOSTNAME"
    ask CORES "Processadores (vCPU)" "$CORES"
    ask MEMORY "Memória RAM em MB" "$MEMORY"
    ask DISK "Disco em GB" "$DISK"
    echo "  Armazenamentos disponíveis:"
    pvesm status -content rootdir 2>/dev/null | awk 'NR>1 {printf "     - %s (%s, livre %.1f GB)\n", $1, $2, $6/1048576}'
    ask STORAGE "Armazenamento do disco" "$STORAGE"
    ask BRIDGE "Placa de rede (bridge)" "$BRIDGE"
    ask IPMODE "IP: 'dhcp' ou fixo no formato 192.168.1.50/24" "dhcp"
    if [[ "$IPMODE" != "dhcp" ]]; then
      [[ "$IPMODE" == */* ]] || die "Indique o IP com a máscara, ex.: 192.168.1.50/24"
      ask GW "Gateway (router)" "$(ip route | awk '/^default/ {print $3; exit}')"
    fi
    ask VLAN "VLAN (vazio se não usa)" ""
    ask_secret ROOTPW "Palavra-passe do root do contentor" "$DEF_ROOTPW"
    echo "  Modo da aplicação: 1) Docker (recomendado)  2) Sem Docker (serviço do sistema)"
    ask CHOICE "Escolha" "1"
    [[ "$CHOICE" == "2" ]] && MODE="nativo" || MODE="docker"
  fi
  pct status "$CTID" >/dev/null 2>&1 && die "Já existe um contentor com o número $CTID."

  echo
  echo "  Resumo: CT $CTID '$CT_HOSTNAME' · ${CORES} vCPU · ${MEMORY} MB · ${DISK} GB em $STORAGE · $BRIDGE ($IPMODE${GW:+, gw $GW}${VLAN:+, VLAN $VLAN}) · $MODE"
  ask GO "Continuar? (s/n)" "s"
  [[ "$GO" =~ ^[sSyY] ]] || die "Cancelado."

  fetch_app   # antes de criar o contentor: se a origem falhar, nada fica criado

  step "A preparar o modelo Debian 12"
  pveam update >/dev/null 2>&1 || warn "Não foi possível atualizar a lista de modelos."
  TEMPLATE="$(pveam list "$TSTORE" 2>/dev/null | awk '/debian-12-standard/ {print $1}' | sort -V | tail -n1)"
  if [[ -z "$TEMPLATE" ]]; then
    NAME="$(pveam available --section system | awk '/debian-12-standard/ {print $2}' | sort -V | tail -n1)"
    [[ -n "$NAME" ]] || die "Não encontrei o modelo debian-12-standard."
    pveam download "$TSTORE" "$NAME" >/dev/null
    TEMPLATE="$TSTORE:vztmpl/$NAME"
  fi
  ok "Modelo: $TEMPLATE"

  step "A criar o contentor $CTID"
  NET="name=eth0,bridge=$BRIDGE,ip=$IPMODE${GW:+,gw=$GW}${VLAN:+,tag=$VLAN}"
  pct create "$CTID" "$TEMPLATE" \
    --hostname "$CT_HOSTNAME" --cores "$CORES" --memory "$MEMORY" --swap 512 \
    --rootfs "$STORAGE:$DISK" --net0 "$NET" \
    --features nesting=1,keyctl=1 --unprivileged 1 --onboot 1 \
    --timezone Europe/Lisbon --tags refeitorio \
    --description "SHOWREEL REFEITORIO — reservas de almoço (instalado em $(date '+%d/%m/%Y'))" \
    --password "$ROOTPW" >/dev/null
  pct start "$CTID"
  ok "Contentor $CTID criado e ligado"

  step "À espera da rede do contentor"
  local i
  for i in $(seq 1 60); do
    if pct exec "$CTID" -- getent hosts deb.debian.org >/dev/null 2>&1; then ok "Rede e internet disponíveis"; break; fi
    sleep 2
    [[ $i -eq 60 ]] && die "O contentor não tem acesso à internet. Verifique a rede ($NET) e o DNS."
  done

  push_and_install "$CTID"

  local IP
  IP="$(pct exec "$CTID" -- hostname -I 2>/dev/null | awk '{print $1}')"
  echo
  echo "${C_G}  ════════════════════════════════════════════════════════════"
  echo "   Pronto! Contentor $CTID ('$CT_HOSTNAME') com o SHOWREEL REFEITORIO"
  echo "  ════════════════════════════════════════════════════════════${C_0}"
  echo "   Abrir no browser:        http://${IP:-IP-DO-CONTENTOR}:$(pct exec "$CTID" -- bash -c "grep -E '^APP_PORT=' $INSTALL_DIR/.env | cut -d= -f2" 2>/dev/null || echo 8080)"
  echo "   Entrar no contentor:     pct enter $CTID"
  echo "   Atualizar no futuro:     volte a correr este mesmo comando e escolha «Atualizar»"
  if [[ "$ROOTPW" == "$DEF_ROOTPW" ]]; then
    echo "   Root do contentor:       $ROOTPW   (gerada — guarde-a num local seguro)"
  fi
  echo
}

# ------------------------------------------------------------------ início
# (para testes automáticos: "source" do ficheiro carrega só as funções)
if [[ "${BASH_SOURCE[0]:-}" != "${0}" && -n "${BASH_SOURCE[0]:-}" ]]; then trap - EXIT; return 0; fi
header
if command -v pct >/dev/null 2>&1; then
  [[ $EUID -eq 0 ]] || die "Execute como root no shell do Proxmox."
  echo "  Proxmox VE $(pveversion 2>/dev/null | awk -F/ '{print $2}') detetado."
  EXISTING=()
  for id in $(pct list 2>/dev/null | awk 'NR>1 {print $1}'); do
    cfg="$(pct config "$id" 2>/dev/null || true)"
    [[ "$cfg" == *refeitorio* ]] && EXISTING+=("$id")
  done
  if (( ${#EXISTING[@]} )); then
    echo "  Contentores com o refeitório: ${EXISTING[*]}"
    echo "  1) Criar um contentor novo"
    echo "  2) Atualizar um contentor existente"
    ask ACTION "Escolha" "2"
    if [[ "$ACTION" == "2" ]]; then
      ask UCT "Número do contentor a atualizar" "${EXISTING[0]}"
      update_ct "$UCT"
      exit 0
    fi
  fi
  create_ct
else
  . /etc/os-release 2>/dev/null || true
  [[ "${ID:-}" == "debian" || "${ID:-}" == "ubuntu" || "${ID_LIKE:-}" == *debian* ]] \
    || die "Corra este comando no shell do Proxmox, ou numa máquina Debian/Ubuntu."
  if [[ -f "$INSTALL_DIR/.env" ]]; then
    echo "  SHOWREEL REFEITORIO já instalado nesta máquina — vai ser atualizado (dados e configuração mantidos)."
    [[ -x /usr/local/bin/refeitorio-backup ]] && /usr/local/bin/refeitorio-backup || true
  else
    echo "  Instalação nesta máquina (${PRETTY_NAME:-Linux})."
  fi
  install_here
fi
