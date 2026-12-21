#!/usr/bin/env bash
# 배포 — 준비 · 설치 · 갱신 · 초기화 · 상태.
#
#   sudo ./deploy.sh prepare   최초 1회: apt 패키지, apptainer(공식 PPA), postgres, DB 역할·DB 생성
#   sudo ./deploy.sh install   SIF 배치 + .env 생성 + systemd + 마이그레이션 + 시드 + 기동
#   sudo ./deploy.sh update    SIF 교체 + 마이그레이션 + 재시작 (자료 그대로)
#   sudo ./deploy.sh reset     DB 통째로 초기화 (파괴적)
#   sudo ./deploy.sh status    서비스 상태 + /api/health
#   sudo ./deploy.sh           자동: 설치된 흔적이 없으면 install, 있으면 update
#   sudo ./deploy.sh remove    이 인스턴스를 서버에서 지운다 — 유닛 · DB · 설치 폴더 (공용 폴더는 남긴다)
#   sudo ./deploy.sh setup     **물어보고 알아서** — 이름 · 역할 · 상대 서버를 답하면 prepare → (DB 주/대기)
#                              → install 을 순서대로. 서버 두 대 첫 설치는 이것 하나면 된다.
#   sudo SETUP_ROLE=1 APP_SLUG=… ./deploy.sh setup --yes   같은 순서를 묻지 않고 — 원격 자동 설치(TTY 없이)
#
# 서버 두 대 이중화(ha.sh · pg-ha.sh — 자세한 것은 README 「이중화」):
#   sudo ./deploy.sh db-primary | db-standby --from <IP> | db-promote | db-demote | db-status
#   sudo ./deploy.sh lb        메인 서버용 nginx 조각 · keepalived(DB VIP)를 env 에서 다시 만들고 반영
#
# **번들 하나로 여러 플랫폼(인스턴스)을 설치한다.** 어느 플랫폼인지는 `APP_SLUG` 가 정한다 —
# 처음 한 번 env 로 주면(`APP_SLUG=plmhub APP_NAME="PLM 기준정보" APP_PORT=8070 EXTENSIONS=sample`)
# /etc/platform-instances/<slug>.conf 에 남아 다음부터는 `sudo APP_SLUG=plmhub ./deploy.sh update` 로
# 충분하고, 이 서버에 인스턴스가 하나뿐이면 그것마저 생략된다. 안 주면 번들의 기본값
# (BUILD_INFO — 틀의 이름)으로 뜬다. slug 하나에서 DB · 유닛 · 경로 · 주소가 전부 나온다.
#
# 어디서 실행해도 된다. 짝이 되는 파일(app.sif · .env.example · 유닛 템플릿)을
# 자기 디렉터리에서 찾는다.

set -euo pipefail

err()  { echo "오류: $*" >&2; exit 1; }
info() { echo "==> $*"; }
warn() { echo "경고: $*" >&2; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ───────────────────────── 번들이 알려 주는 것 ─────────────────────────
[[ -f "$HERE/BUILD_INFO" ]] || err "BUILD_INFO 가 없습니다 ($HERE). 릴리스 번들 안에서 실행하세요."
bundle() { sed -n "s|^$1=||p" "$HERE/BUILD_INFO" | tail -n1; }

APP_NAME_DEFAULT="$(bundle app_name)"
APP_SLUG_DEFAULT="$(bundle app_slug)"
APP_PORT_DEFAULT="$(bundle port)"
VERSION="$(bundle version)"
[[ -n "$APP_SLUG_DEFAULT" && -n "$APP_NAME_DEFAULT" ]] || err "BUILD_INFO 에 app_name/app_slug 가 없습니다."

# ───────────────────────── 사전 확인 ─────────────────────────
# 'render' 는 아무것도 바꾸지 않는다 — root 없이 유닛 · nginx · keepalived 설정을 보여 준다.
RENDER_ONLY=0; [[ "${1:-}" =~ ^(render|-h|--help|help)$ ]] && RENDER_ONLY=1
[[ "${1:-}" == "setup" && " ${*:2} " == *" --plan "* ]] && RENDER_ONLY=1
# 'hwax-request' 는 그 설치의 .env 와 설치 폴더만 만진다 — 둘 다 운영 계정의 것이라 그 계정으로는
# sudo 없이도 된다(시험도 그 길로 돈다).
OWN_FILES_ONLY=0; [[ "${1:-}" == "hwax-request" ]] && OWN_FILES_ONLY=1
[[ $EUID -eq 0 || $RENDER_ONLY -eq 1 || $OWN_FILES_ONLY -eq 1 ]] || err "root 로 실행하세요 (sudo)"

OPERATOR="${OPERATOR:-${SUDO_USER:-}}"
[[ -z "$OPERATOR" && $OWN_FILES_ONLY -eq 1 && $EUID -ne 0 ]] && OPERATOR="$(id -un)"
[[ -n "$OPERATOR" && "$OPERATOR" != "root" ]] \
    || err "운영 계정을 알 수 없습니다. 일반 사용자로 sudo 하거나 OPERATOR=<이름> 을 주세요."
[[ $RENDER_ONLY -eq 1 ]] || id "$OPERATOR" >/dev/null 2>&1 || err "그런 계정이 없습니다: $OPERATOR"

# ───────────────────────── 이 설치는 무슨 플랫폼인가 ─────────────────────────
# 우선순위: env > /etc/platform-instances/<slug>.conf(지난 설치가 남긴 것) > 번들 기본값.
ETC="${ETC:-}"
INSTANCES_DIR="$ETC/etc/platform-instances"
instance_conf_get() { [[ -f "$INSTANCES_DIR/$1.conf" ]] && sed -n "s|^$2=||p" "$INSTANCES_DIR/$1.conf" | tail -n1 || true; }

if [[ -z "${APP_SLUG:-}" ]]; then
    # slug 를 안 줬다 — 이 서버에 설치된 인스턴스가 하나면 그것, 여럿이면 물어본다.
    mapfile -t _known < <(ls "$INSTANCES_DIR"/*.conf 2>/dev/null | xargs -rn1 basename | sed 's/\.conf$//')
    if [[ ${#_known[@]} -eq 1 ]]; then
        APP_SLUG="${_known[0]}"
    elif [[ ${#_known[@]} -gt 1 ]]; then
        err "이 서버에 인스턴스가 여럿입니다: ${_known[*]} — APP_SLUG=<slug> 로 어느 것인지 주세요."
    else
        APP_SLUG="$APP_SLUG_DEFAULT"
    fi
fi
[[ "$APP_SLUG" =~ ^[a-z][a-z0-9]{0,31}$ ]] || err "APP_SLUG 는 소문자·숫자 한 덩어리 32자 이내여야 합니다: $APP_SLUG"
APP_NAME="${APP_NAME:-$(instance_conf_get "$APP_SLUG" APP_NAME)}"; APP_NAME="${APP_NAME:-$APP_NAME_DEFAULT}"
APP_TAGLINE="${APP_TAGLINE:-$(instance_conf_get "$APP_SLUG" APP_TAGLINE)}"
EXTENSIONS="${EXTENSIONS-$(instance_conf_get "$APP_SLUG" EXTENSIONS)}"
APP_PORT="${APP_PORT:-$(instance_conf_get "$APP_SLUG" APP_PORT)}"; APP_PORT="${APP_PORT:-$APP_PORT_DEFAULT}"

# **설치 경로·DB·유닛 이름이 전부 slug 에서 나온다.** 한 서버에 여러 플랫폼을
# 얹을 때 이것이 겹치면 서로를 덮어쓴다.
INSTALL_DIR="${INSTALL_DIR:-$(instance_conf_get "$APP_SLUG" INSTALL_DIR)}"
INSTALL_DIR="${INSTALL_DIR:-/home/$OPERATOR/apps/$APP_SLUG}"
PG_VERSION="${PG_VERSION:-16}"                          # 두 서버가 같아야 복제가 된다
DB_NAME="${DB_NAME:-$APP_SLUG}"
DB_USER="${DB_USER:-$APP_SLUG}"
SERVICE_NAME="$APP_SLUG"
SERVICE_UNIT="/etc/systemd/system/${SERVICE_NAME}.service"

# sed 치환값에 들어가면 뜻을 갖는 글자(& | \)를 막는다 — 이름에 '&' 가 있으면 매치 전체가 들어간다.
sed_escape() { printf '%s' "$1" | sed -e 's/[&|\\]/\\&/g'; }

# 이 인스턴스의 설정을 남긴다 — 다음 배포가 기억한다.
instance_save() {
    mkdir -p "$INSTANCES_DIR"
    cat > "$INSTANCES_DIR/$APP_SLUG.conf" <<EOF
# $APP_NAME ($APP_SLUG) — deploy.sh 가 기억한다(env 로 덮으면 갱신). 설치 뒤 slug 는 바꾸지 않는다.
APP_NAME=$APP_NAME
APP_TAGLINE=$APP_TAGLINE
APP_PORT=$APP_PORT
EXTENSIONS=$EXTENSIONS
INSTALL_DIR=$INSTALL_DIR
DATA_DIR=${DATA_DIR:-}
BACKUP_HOST_DIR=${BACKUP_HOST_DIR:-}
DOE_ROOT_HOST_DIR=${DOE_ROOT_HOST_DIR:-}
ANSYS_HOST_DIR=${ANSYS_HOST_DIR:-}
ANSYS_VERSION=${ANSYS_VERSION:-}
WORKER_COUNT=${WORKER_COUNT:-}
WORKER_CPU_PERCENT=${WORKER_CPU_PERCENT:-}
WORKER_MEMORY_MAX=${WORKER_MEMORY_MAX:-}
DATAWORKER_CPU_PERCENT=${DATAWORKER_CPU_PERCENT:-}
DATAWORKER_MEMORY_MAX=${DATAWORKER_MEMORY_MAX:-}
MCP_HOST=${MCP_HOST:-}
EOF
    chmod 644 "$INSTANCES_DIR/$APP_SLUG.conf"
}

as_op() { sudo -u "$OPERATOR" "$@"; }

# ───────────────────────── 이중화 · 공용 스토리지 ─────────────────────────
# ha.sh 가 /etc/platform-ha.conf(호스트) 와 $INSTALL_DIR/deploy.conf(플랫폼) 를 읽어
# HA_ROLE · LB_MODE · PEER_IP · DB_VIP · PUBLIC_HOST · DATA_DIR (local 이면 WEB_VIP) 를 채운다(env 가 우선).
[[ -f "$HERE/ha.sh" ]] || err "ha.sh 가 $HERE 에 없습니다 (릴리스 번들에서 실행하세요)"
# shellcheck disable=SC1091
source "$HERE/ha.sh"
SELF_IP_GIVEN="${SELF_IP:-}"   # env 로 직접 준 것만 — setup 이 다시 잴 때 이것은 지킨다
ha_load

# **무엇이 공용이고 무엇이 로컬인가.** DATA_DIR(/data/<공통폴더>/<slug>)를 주면 첨부 · 백업 ·
# 인증서 · .env 는 거기(두 서버가 같이 본다), 코드(SIF) · 로그는 이 서버($INSTALL_DIR)다.
# 안 주면 지금까지처럼 전부 $INSTALL_DIR — 단독 서버.
if [[ -n "$DATA_DIR" ]]; then
    ENV_FILE="$DATA_DIR/.env"
    FILESTORE_HOST_DIR="$DATA_DIR/filestore"
    BACKUP_HOST_DIR="$DATA_DIR/backup"
else
    ENV_FILE="$INSTALL_DIR/.env"
    FILESTORE_HOST_DIR="$INSTALL_DIR/filestore"
    BACKUP_HOST_DIR="${BACKUP_HOST_DIR:-}"
fi
LOG_HOST_DIR="$INSTALL_DIR/logs"
# 앱이 DB 를 찾는 주소 — DB VIP 가 있으면 그것, 이중화인데 아직 없으면 주(master) 서버, 아니면 로컬.
if [[ -n "$DB_VIP" ]]; then DB_HOST="$DB_VIP"
elif [[ "$HA_ROLE" == "backup" ]]; then DB_HOST="$PEER_IP"
elif [[ "$HA_ROLE" == "master" ]]; then DB_HOST="$SELF_IP"
else DB_HOST="localhost"; fi
DB_HOST="${DB_HOST_OVERRIDE:-$DB_HOST}"

# 동기화 타이머 — 차례가 된 데이터 소스(코어 구독 먼저)를 작업으로 넣는다(scripts/sync_datasources.py --due). 앱과 같은 SIF.
SYNC_SERVICE_NAME="${APP_SLUG}-sync"
SYNC_SERVICE_UNIT="/etc/systemd/system/${SYNC_SERVICE_NAME}.service"
SYNC_TIMER_UNIT="/etc/systemd/system/${SYNC_SERVICE_NAME}.timer"
SYNC_ENABLED="${SYNC_ENABLED:-1}"                      # 0 으로 두면 타이머 안 설치
# 지표 타이머 — 매시간 차례가 된 지표를 작업으로 넣는다(scripts/recompute_metrics.py --due). 세는 것은 데이터 워커.
METRICS_SERVICE_NAME="${APP_SLUG}-metrics"
METRICS_SERVICE_UNIT="/etc/systemd/system/${METRICS_SERVICE_NAME}.service"
METRICS_TIMER_UNIT="/etc/systemd/system/${METRICS_SERVICE_NAME}.timer"
METRICS_ENABLED="${METRICS_ENABLED:-1}"                # 0 으로 두면 타이머 안 설치
# 데이터 작업 워커 — 온톨로지의 일괄 입력 · 내보내기 · 구독 · 지표 세기(python -m app.data_worker). 해석 워커와 따로.
DATAWORKER_SERVICE_NAME="${APP_SLUG}-dataworker"
DATAWORKER_SERVICE_UNIT="/etc/systemd/system/${DATAWORKER_SERVICE_NAME}.service"

# ───────────────────────── MCP 서버 (Claude 연동, 선택) ─────────────────────────
# 별도 venv + 별도 systemd 유닛. 백엔드 SIF 와 의존성이 충돌해 컨테이너에 못 넣는다.
MCP_SERVICE_NAME="${APP_SLUG}-mcp"
WORKER_SERVICE_NAME="${APP_SLUG}-worker"
WORKER_SERVICE_UNIT="/etc/systemd/system/${WORKER_SERVICE_NAME}@.service"
# **아래 넷은 한 번 주면 기억한다**(CompCore 와 같은 방식) — env > /etc/platform-instances/<slug>.conf
# (지난 배포가 남긴 것) > 기본값. 전에는 기억하지 않아서 `update` 때 빠뜨리면 공용 폴더 · Ansys 의
# bind 가 **조용히 빠지고**, 워커는 1 개로 줄었다(2026-10-04). 바꿀 때만 새 값으로 `update` 한다.
#: 띄울 해석 작업 워커 수. **Mechanical 라이선스 수를 넘기지 않는다**(1.5단계부터).
WORKER_COUNT="${WORKER_COUNT:-$(instance_conf_get "$APP_SLUG" WORKER_COUNT)}"
WORKER_COUNT="${WORKER_COUNT:-1}"
# 워커 묶음의 상한 — 사람이 정한 값만 기억한다(비우면 그 서버를 재서 정한다, `worker_limits`).
WORKER_CPU_PERCENT="${WORKER_CPU_PERCENT:-$(instance_conf_get "$APP_SLUG" WORKER_CPU_PERCENT)}"
WORKER_MEMORY_MAX="${WORKER_MEMORY_MAX:-$(instance_conf_get "$APP_SLUG" WORKER_MEMORY_MAX)}"
# 데이터 작업 워커의 상한 — 같은 방식(사람이 정한 값만 기억, 비우면 그 서버를 재서 `dataworker_limits`).
DATAWORKER_CPU_PERCENT="${DATAWORKER_CPU_PERCENT:-$(instance_conf_get "$APP_SLUG" DATAWORKER_CPU_PERCENT)}"
DATAWORKER_MEMORY_MAX="${DATAWORKER_MEMORY_MAX:-$(instance_conf_get "$APP_SLUG" DATAWORKER_MEMORY_MAX)}"
#: 호스트(또는 공용 스토리지)의 Ansys 설치 폴더. 주면 워커 유닛이 /ansys_inc 에 건다.
#: **이미지에 굽지 않는다** — 수십 GB 이고 버전을 올릴 때마다 다시 구워야 한다.
ANSYS_HOST_DIR="${ANSYS_HOST_DIR:-$(instance_conf_get "$APP_SLUG" ANSYS_HOST_DIR)}"
#: Ansys 버전 번호(252 = 2025 R2). 임베디드가 찾는 환경변수 이름(AWP_ROOT252)에 들어간다.
ANSYS_VERSION="${ANSYS_VERSION:-$(instance_conf_get "$APP_SLUG" ANSYS_VERSION)}"
ANSYS_VERSION="${ANSYS_VERSION:-252}"
#: CAD(CompCore)가 DOE 를 내보내는 공용 폴더. 주면 컨테이너의 /data/doe 에 **읽기 전용**으로
#: 걸고 .env 의 DOE_ROOTS 를 그 경로로 채운다. 안 주면 「새 해석 작업」 의 「CAD 폴더에서 선택」 이
#: 막힌다(그것이 기본값 — 아무 경로나 읽게 두면 그 화면이 서버의 모든 폴더를 여는 문이 된다).
DOE_ROOT_HOST_DIR="${DOE_ROOT_HOST_DIR:-$(instance_conf_get "$APP_SLUG" DOE_ROOT_HOST_DIR)}"
#: 컨테이너 안에서 그 폴더가 보이는 이름. 앱의 DOE_ROOTS 가 이 값이다.
DOE_ROOT_IN_CONTAINER="/data/doe"
MCP_SERVICE_UNIT="$ETC/etc/systemd/system/${MCP_SERVICE_NAME}.service"
# 설치된 systemd 유닛에서 Environment=KEY=VALUE 값을 읽는다(없으면 빈 문자열).
# → 한 번 배포한 MCP 설정을 다음 배포가 자동으로 기억하게 하는 장치.
unit_env() {  # $1=key
    [[ -f "$MCP_SERVICE_UNIT" ]] || return 0
    sed -n "s|^Environment=$1=||p" "$MCP_SERVICE_UNIT" | tail -n1
}

MCP_ENABLED="${MCP_ENABLED:-1}"                        # 0 으로 두면 MCP 전체 건너뜀
# 우선순위: 명시한 env > 설치된 유닛에 저장된 값 > 기본값(번들의 BUILD_INFO).
# → 최초 한 번 'MCP_HOST=… ./deploy.sh' 하면, 이후 './deploy.sh update' 가
#   매번 다시 지정하지 않아도 같은 값을 유지한다(되돌리려면 그때만 env 로 덮어쓰기).
# **앱 포트 +2** — 인스턴스마다 앱 포트가 다르므로 번들의 mcp_port 는 기본 포트일 때만 맞는다.
MCP_PORT_DEFAULT="$(bundle mcp_port)"
[[ "$APP_PORT" == "$APP_PORT_DEFAULT" && -n "$MCP_PORT_DEFAULT" ]] || MCP_PORT_DEFAULT=$((APP_PORT + 2))
# **MCP 는 밖에서 부르라고 있다**(사람들의 Claude · HWAX 게이트웨이 — ADR 0010). 그래서 단독 서버도
# 기본이 0.0.0.0 이다 — Standard Platform · CompCore 운영(이중화)이 받는 모양과 같다. 인증은 백엔드가
# 토큰으로 하고, 앱 포트(0.0.0.0)와 드러나는 면이 같다. 사람이 고른 값은 설치 기록(`MCP_HOST=`)에
# 남는다. v0.14.0 까지 단독 서버의 기본은 127.0.0.1 이었고 그 값이 유닛에만 남아 있다 — 사람이 고른
# 값이 아니므로 열어 준다(서버 안에서만 쓰려면 `sudo MCP_HOST=127.0.0.1 ./deploy.sh update`).
MCP_HOST_OPENED=0
MCP_HOST="${MCP_HOST:-$(instance_conf_get "$APP_SLUG" MCP_HOST)}"
if [[ -z "$MCP_HOST" ]]; then
    MCP_HOST="$(unit_env MCP_HOST)"
    [[ "$MCP_HOST" == "127.0.0.1" ]] && { MCP_HOST=""; MCP_HOST_OPENED=1; }
fi
MCP_HOST="${MCP_HOST:-0.0.0.0}"
MCP_PORT="${MCP_PORT:-$(unit_env MCP_PORT)}";  MCP_PORT="${MCP_PORT:-$MCP_PORT_DEFAULT}"
MCP_API_BASE="${MCP_API_BASE:-$(unit_env PLATFORM_API_BASE)}"
MCP_API_BASE="${MCP_API_BASE:-http://127.0.0.1:$APP_PORT}"
# 받을 Host(쉼표구분) — 적은 호스트는 그 Origin(http(s)://<호스트>)도 받는다(mcp_server 의
# `ontology.transport_security`). 비우면 비-localhost 바인딩 시 검사를 끈다(사내망). 포털 nginx 의
# `<slug>-mcp` 라우트로 받으면 포털 호스트 · 게이트웨이가 부르는 `<서버>:<MCP 포트>` 를 적는다.
# Origin 만 다른 곳은 MCP_ALLOWED_ORIGINS. 둘 다 위처럼 기억된다.
MCP_ALLOWED_HOSTS="${MCP_ALLOWED_HOSTS:-$(unit_env MCP_ALLOWED_HOSTS)}"
MCP_ALLOWED_ORIGINS="${MCP_ALLOWED_ORIGINS:-$(unit_env MCP_ALLOWED_ORIGINS)}"
# 우리 nginx(LB_MODE=local)는 Host 를 그대로 넘기므로 공개 호스트명이 허용 목록에 있어야 한다.
# 메인 서버의 nginx 가 무엇을 넘기는지는 모르므로 그때는 비워 둔다(0.0.0.0 이면 보호를 끈다 — 사내망).
[[ "$HA_ROLE" != "" && "$LB_MODE" == "local" && -z "$MCP_ALLOWED_HOSTS" ]] && MCP_ALLOWED_HOSTS="$PUBLIC_HOST,$WEB_VIP,$SELF_IP,$PEER_IP"

# ───────────────────────── 조각들 ─────────────────────────
# apptainer 는 **우분투 기본 저장소에 없다** — 공식 PPA 에만 있다. `apt-get install apptainer`
# 를 바로 부르면 새 서버에서 「Unable to locate package」 로 멈추고, set -e 라 그 뒤의 준비가
# 통째로 안 된다. CI(`.github/actions/apptainer`)가 까는 길과 같은 길로 간다.
APPTAINER_PPA="ppa:apptainer/ppa"
APPTAINER_DOCS="https://apptainer.org/docs/admin/main/installation.html"
APPTAINER_DEBS="https://github.com/apptainer/apptainer/releases"
OS_RELEASE="${OS_RELEASE:-/etc/os-release}"

# **source 하지 않는다** — os-release 의 VERSION 이 번들 버전(VERSION)을 덮는다.
os_id() { sed -n 's/^ID=//p' "$OS_RELEASE" 2>/dev/null | tr -d '"'; }

ensure_apptainer() {
    if command -v apptainer >/dev/null 2>&1; then
        info "apptainer 가 이미 있습니다: $(apptainer --version 2>/dev/null || echo '?')"
        return 0
    fi
    # **번들에 동봉한 .deb 가 1순위.** 폐쇄망 서버는 PPA 에 못 닿아 사람이 .deb 를 구해 와야 했다
    # (첫 서버 설치 때 실제로 겪었다). build_bundle.sh 가 빌드 머신(PPA 있음 · 운영과 같은
    # 우분투 24.04/amd64)에서 apptainer 와 최소 서버에 없을 수 있는 의존성을 받아 둔다.
    local debs="${HERE:-.}/apptainer_debs"
    if compgen -G "$debs/*.deb" >/dev/null; then
        info "apptainer 설치 (번들 동봉 .deb)"
        # apt 가 닿으면 나머지 의존성까지 함께 풀고, 완전 차단이면 dpkg 로 바로.
        if apt-get install -y "$debs"/*.deb 2>/dev/null \
            || { dpkg -i "$debs"/*.deb 2>/dev/null && { apt-get install -y -f 2>/dev/null || true; }; }; then
            if command -v apptainer >/dev/null 2>&1; then
                info "apptainer 설치: $(apptainer --version 2>/dev/null || echo '?')"
                return 0
            fi
        fi
        warn "동봉 .deb 로는 설치되지 않았습니다 — 저장소 · PPA 를 차례로 시도합니다."
    fi
    # 이미 닿는 저장소(사내 미러 등)에 있으면 그것을 쓴다 — PPA 를 굳이 더하지 않는다.
    if apt-cache policy apptainer 2>/dev/null | grep -q 'Candidate: [0-9]'; then
        info "apptainer 설치 (이미 닿는 저장소에서)"
        apt-get install -y --no-install-recommends apptainer
        return 0
    fi
    if [[ "$(os_id)" != "ubuntu" ]]; then
        err "apt 에서 apptainer 를 찾을 수 없고 우분투가 아니라 PPA 를 쓸 수 없습니다. $APPTAINER_DOCS 대로 먼저 설치하고 'sudo ./deploy.sh prepare' 를 다시 돌리세요 — 이미 만든 DB·폴더는 그대로 둡니다."
    fi
    info "apptainer 공식 PPA 추가: $APPTAINER_PPA"
    if ! { apt-get install -y --no-install-recommends software-properties-common \
            && add-apt-repository -y "$APPTAINER_PPA" \
            && apt-get update; }; then
        err "PPA 를 추가하지 못했습니다 — 서버가 ppa.launchpadcontent.net 에 닿지 않는 것 같습니다(폐쇄망·프록시). 이 번들에는 apptainer_debs/ 가 없습니다 — 새 릴리스 번들(.deb 동봉)을 쓰거나, 닿는 PC 에서 apptainer .deb 를 받아($APPTAINER_DEBS) 옮기고 'sudo apt install ./apptainer_*.deb' 로 설치한 뒤 'sudo ./deploy.sh prepare' 를 다시 돌리세요 — 이미 만든 DB·폴더는 그대로 둡니다."
    fi
    apt-get install -y --no-install-recommends apptainer \
        || err "PPA 를 더했는데 apptainer 를 설치하지 못했습니다 — 위의 apt 출력을 확인하세요."
    info "apptainer 설치: $(apptainer --version 2>/dev/null || echo '?')"
}

ensure_dirs() {
    info "설치 폴더 준비: $INSTALL_DIR$( [[ -n "$DATA_DIR" ]] && echo " · 공용 $DATA_DIR" )"
    # **운영 데이터는 SIF 밖이다.** 이미지가 통째로 교체돼도 살아남아야 한다.
    as_op mkdir -p "$INSTALL_DIR" "$LOG_HOST_DIR"
    if [[ -n "$DATA_DIR" ]]; then
        [[ -d "$(dirname "$DATA_DIR")" ]] || err "공용 폴더가 없습니다: $(dirname "$DATA_DIR") — /data 가 마운트됐는지 확인하세요"
        mkdir -p "$DATA_DIR" "$FILESTORE_HOST_DIR" "$BACKUP_HOST_DIR" "$DATA_DIR/tls" "$DATA_DIR/db"
        chown "$OPERATOR:$OPERATOR" "$DATA_DIR" "$FILESTORE_HOST_DIR" "$BACKUP_HOST_DIR"
    else
        as_op mkdir -p "$FILESTORE_HOST_DIR"
    fi
    instance_save
    ha_save
}

generate_env_if_missing() {
    # **있으면 손대지 않는다.** 여기에 JWT 비밀키가 있어서, 덮으면 전원이 다시
    # 로그인한다. 그리고 그것은 배포가 할 일이 아니다.
    [[ -f "$ENV_FILE" ]] && { info ".env 가 이미 있습니다($ENV_FILE) — 그대로 둡니다."; return 0; }
    [[ -f "$HERE/.env.example" ]] || err ".env.example 이 스크립트 옆에 없습니다 ($HERE)"
    # 비밀번호는 **주 DB** 에서 돌린다. 대기 서버(읽기 전용)에서는 할 수 없다 — 이중화의 두 번째
    # 서버는 공용 폴더의 .env 를 그대로 쓰므로 여기 올 일이 없다. 왔다면 순서가 틀린 것이다.
    if pg_in_recovery; then
        if [[ -n "$DATA_DIR" ]]; then
            err "이 서버의 DB 는 대기입니다. .env 는 주 서버에서 install 할 때 $ENV_FILE 에 만들어집니다 — 주 서버에서 먼저 install"
        else
            err "이 서버의 DB 는 대기입니다. 공용 폴더(DATA_DIR)가 없으니 주 서버의 .env 를 그대로 복사해 두세요:
  scp <주 서버>:$INSTALL_DIR/.env $ENV_FILE   (JWT 비밀 · DB 주소가 두 서버에서 같아야 합니다)"
        fi
    fi

    local pw secret
    pw="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
    secret="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"

    info ".env 생성 (난수 비밀키 + DB 비밀번호)"
    # **DB 비밀번호를 여기서 돌린다.** 그래야 .env 와 Postgres 역할이 반드시
    # 같은 값을 갖는다 — 따로 두면 언제 어긋났는지 알 방법이 없다.
    sudo -u postgres psql -v ON_ERROR_STOP=1 <<SQL
ALTER USER "$DB_USER" WITH PASSWORD '$pw';
SQL

    sed -e "s|REPLACE_WITH_RANDOM_48_CHAR_SECRET|$secret|" \
        -e "s|REPLACE_DB_USER|$DB_USER|" \
        -e "s|REPLACE_DB_PASSWORD|$pw|" \
        -e "s|REPLACE_DB_NAME|$DB_NAME|" \
        -e "s|@localhost:5432/|@$DB_HOST:5432/|" \
        -e "s|^PORT=.*|PORT=$APP_PORT|" \
        -e "s|^APP_SLUG=.*|APP_SLUG=$APP_SLUG|" \
        -e "s|^APP_NAME=.*|APP_NAME=$(sed_escape "$APP_NAME")|" \
        -e "s|^APP_TAGLINE=.*|APP_TAGLINE=$(sed_escape "$APP_TAGLINE")|" \
        -e "s|^EXTENSIONS=.*|EXTENSIONS=$EXTENSIONS|" \
        "$HERE/.env.example" > "$ENV_FILE"
    if [[ -n "$BACKUP_HOST_DIR" ]]; then
        # 컨테이너 안에서 보이는 경로다 — 유닛이 $BACKUP_HOST_DIR 를 /data/backup 에 건다.
        sed -i -e "s|^# BACKUP_DIR=.*|BACKUP_DIR=/data/backup|" "$ENV_FILE"
    fi
    if [[ -n "$DOE_ROOT_HOST_DIR" ]]; then
        # 여기도 **컨테이너 안에서 보이는 경로**다. 호스트 경로를 적으면 앱이 없는 폴더를
        # 열려다 「폴더가 없습니다」 만 말한다 — 그때 사람은 마운트를 의심하지 않는다.
        sed -i -e "s|^# DOE_ROOTS=.*|DOE_ROOTS=$DOE_ROOT_IN_CONTAINER|" "$ENV_FILE"
    fi
    if [[ -n "$HA_ROLE" ]]; then
        # 프록시 뒤 · 경로 접두어. nginx 가 /<slug>/ 를 떼고 넘기고, 앱은 화면 · 쿠키 · API 주소를
        # 이 접두어 아래로 맞춘다. 쿠키의 Secure 는 요청이 https 인지 보고 앱이 스스로 붙인다 —
        # 여기서 강제로 켜면 메인 서버 없이 IP 로 확인하는 동안 새로고침마다 로그인 화면이다.
        cat >> "$ENV_FILE" <<EOF

# --- 이중화 · 프록시 뒤 (deploy.sh 가 넣었다) ---
# https://$PUBLIC_HOST/$APP_SLUG/ — nginx 가 접두어를 떼고 넘긴다. 화면 · 쿠키 · API 가 이 아래로 맞춰진다.
PUBLIC_PATH=/$APP_SLUG
# X-Forwarded-* 를 믿는다 — 프록시(nginx) 뒤에서만 켠다.
TRUST_PROXY=true
EOF
    fi
    chown "$OPERATOR:$OPERATOR" "$ENV_FILE"
    # 비밀키가 들어 있다. 남이 읽을 이유가 없다.
    chmod 600 "$ENV_FILE"
    warn "$ENV_FILE 를 만들었습니다 — 공개 전에 CORS·백업 경로를 확인하세요."
}

# **`.env` 의 경로는 유닛이 거는 자리와 같아야 한다** — 공용 폴더 · 백업 폴더를 설치 뒤에 정해도
# 맞춘다(CompCore 와 같은 장치). 이 값들은 `.env` 를 처음 만들 때만 채워졌다. 그래서 나중에
# `DOE_ROOT_HOST_DIR=… update` 를 하면 유닛은 폴더를 거는데 앱은 DOE_ROOTS 가 비어 「CAD 폴더에서
# 선택」 이 막혔다. 비밀키 · DB 같은 다른 줄은 건드리지 않는다.
set_env_key() {  # $1=key $2=value — 있으면 바꾸고, 주석으로만 있으면 풀고, 없으면 덧붙인다
    local key="$1" value="$2" current
    current="$(sed -n "s|^$key=||p" "$ENV_FILE" | tail -n1)"
    [[ "$current" == "$value" ]] && return 0
    if grep -q "^$key=" "$ENV_FILE"; then
        warn ".env 의 $key 를 바꿉니다: ${current:-(빈 값)} → $value (유닛이 거는 자리와 같아야 합니다)"
        sed -i "s|^$key=.*|$key=$(sed_escape "$value")|" "$ENV_FILE"
    elif grep -q "^# *$key=" "$ENV_FILE"; then
        sed -i "0,/^# *$key=/{s|^# *$key=.*|$key=$(sed_escape "$value")|}" "$ENV_FILE"
    else
        printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
    fi
    info ".env: $key=$value"
}

sync_env_paths() {
    [[ -f "$ENV_FILE" ]] || return 0
    if [[ -n "$DOE_ROOT_HOST_DIR" ]]; then set_env_key DOE_ROOTS "$DOE_ROOT_IN_CONTAINER"; fi
    if [[ -n "$BACKUP_HOST_DIR" ]]; then set_env_key BACKUP_DIR /data/backup; fi
    return 0
}

# ── CAD 공용 폴더 — **읽을 수 있는지 지금 본다.** 마운트가 빠지면 연결할 폴더 자체가 없고, 그 사실은
# 누군가 「CAD 폴더에서 선택」 을 연 날에야 드러난다. ──
check_doe_dir() {
    [[ -n "$DOE_ROOT_HOST_DIR" ]] || {
        warn "CAD 공용 폴더를 안 정했습니다 — 「새 해석 작업」 의 「CAD 폴더에서 선택」 이 막힙니다(파일 직접 업로드는 됩니다).
      정하려면 한 번: sudo DOE_ROOT_HOST_DIR=/mnt/exchange/CompCore ./deploy.sh update (그 뒤로는 기억합니다)"
        return 0
    }
    if as_op test -r "$DOE_ROOT_HOST_DIR" -a -x "$DOE_ROOT_HOST_DIR" 2>/dev/null; then
        info "CAD 공용 폴더 읽기 확인: $DOE_ROOT_HOST_DIR (폴더 $(as_op find "$DOE_ROOT_HOST_DIR" -maxdepth 1 -mindepth 1 -type d 2>/dev/null | wc -l) 개)"
    else
        warn "CAD 공용 폴더를 읽을 수 없습니다: $DOE_ROOT_HOST_DIR (계정 $OPERATOR)
      마운트부터 보세요: mount | grep exchange — 재부팅 뒤에도 붙게 /etc/fstab 에 _netdev 로 넣습니다."
    fi
}

# 이름 · 설명 · 확장은 배포로 바꿀 수 있다 — `sudo EXTENSIONS=hub,bom ./deploy.sh update`.
# **slug 만은 못 바꾼다** — DB · 쿠키 · 토큰 · 유닛 이름이 전부 거기서 나왔다.
sync_env_identity() {
    [[ -f "$ENV_FILE" ]] || return 0
    local current; current="$(sed -n 's|^APP_SLUG=||p' "$ENV_FILE" | tail -n1)"
    if [[ -n "$current" && "$current" != "$APP_SLUG" ]]; then
        err ".env 의 APP_SLUG 는 $current 인데 지금은 $APP_SLUG 입니다 — slug 는 설치 뒤 바꿀 수 없습니다 (다른 인스턴스면 APP_SLUG=$current 로)"
    fi
    local key value
    for key in APP_SLUG APP_NAME APP_TAGLINE EXTENSIONS; do
        value="${!key}"
        if grep -q "^$key=" "$ENV_FILE"; then
            sed -i "s|^$key=.*|$key=$(sed_escape "$value")|" "$ENV_FILE"
        else
            printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
        fi
    done
}

# ───────────────────────── HWAX 포털에 붙이기 (ADR 0009) ─────────────────────────
# `sudo PORTAL_JWKS_URL=… PORTAL_LAUNCH_URL=… ./deploy.sh update` — **env 로 준 것만 `.env` 에 적는다.**
# 안 주면 `.env` 그대로다(손으로 고친 값을 다음 update 가 지우지 않는다). 빈 값을 주면(`PORTAL_JWKS_URL=`)
# 비운다 — 끄는 길이다. 설치 기록(/etc/platform-instances)에 두지 않는 까닭: `.env` 는 update 가 덮지 않고
# 이중화의 두 서버가 함께 쓰는 한 벌(DATA_DIR)인데 기록은 서버마다라, 기록에서 옮겨 적으면 한쪽 서버의
# update 가 그 서버의 기록으로 다른 쪽이 적은 값을 덮는다.
# 게이트웨이 위임의 허용 주소(`HEAX_SSO_ALLOWED_IPS`)도 같은 길이다. **비밀(`HEAX_SSO_SECRET`)은 env 로 받지
# 않는다** — 아래 info 가 값을 찍고 셸 기록에 남는다. 비밀은 `hwax-request` 가 만들어 `.env` 에만 적는다.
PORTAL_ENV_KEYS=(PORTAL_JWKS_URL PORTAL_LAUNCH_URL PORTAL_AUDIENCE PORTAL_ISSUER HEAX_SSO_ALLOWED_IPS)

# $1=키 $2=값 — 활성 줄이 있으면 바꾸고, 주석 선언(`# KEY=`, 예시 파일의 것)이 있으면 그 줄을 살리고, 없으면
# 덧붙인다(끝에 개행이 없는 파일이면 먼저 개행 — 안 그러면 앞 줄과 한 줄이 된다).
env_file_set() {
    local key="$1" value
    value="$(sed_escape "$2")"
    if grep -q "^$key=" "$ENV_FILE"; then
        sed -i "s|^$key=.*|$key=$value|" "$ENV_FILE"
    elif grep -qE "^#[[:space:]]*$key=" "$ENV_FILE"; then
        sed -i -E "0,/^#[[:space:]]*$key=.*/s||$key=$value|" "$ENV_FILE"
    else
        if [[ -s "$ENV_FILE" && -n "$(tail -c1 "$ENV_FILE")" ]]; then printf '\n' >> "$ENV_FILE"; fi
        printf '%s=%s\n' "$key" "$2" >> "$ENV_FILE"
    fi
}

sync_env_portal() {
    [[ -f "$ENV_FILE" ]] || return 0
    local key given=0
    for key in "${PORTAL_ENV_KEYS[@]}"; do
        [[ -v "$key" ]] || continue
        env_file_set "$key" "${!key}"
        given=1
        info ".env: $key=${!key:-(비움)}"
    done
    [[ $given -eq 1 ]] || return 0
    [[ -n "$(sed -n 's|^PORTAL_JWKS_URL=||p' "$ENV_FILE" | tail -n1)" ]] || return 0
    # 포털 nginx 는 /<id>/ 를 벗겨 넘긴다 — 접두어가 없으면 로그인 뒤 돌아갈 곳이 포털의 첫 화면이 되고
    # 쿠키 path 도 어긋난다. 이미 적힌 값은 건드리지 않는다(포털 id 를 slug 와 다르게 지은 설치).
    if ! grep -q '^PUBLIC_PATH=' "$ENV_FILE"; then
        env_file_set PUBLIC_PATH "/$APP_SLUG"
        info ".env: PUBLIC_PATH=/$APP_SLUG — 포털의 id 가 slug 와 다르면 .env 에서 /<id> 로 고친다"
    fi
    if ! grep -q '^TRUST_PROXY=' "$ENV_FILE"; then
        env_file_set TRUST_PROXY true
        info ".env: TRUST_PROXY=true — 포털 nginx 뒤라 https 판정(쿠키 Secure) · 접속 주소를 그쪽에서 받는다"
    fi
}

# ───────────────────────── HWAX 포털 연동 요청서 (ADR 0009 · 0010) ─────────────────────────
# `sudo APP_SLUG=<slug> ./deploy.sh hwax-request` — 요청서 틀(저장소 `docs/[참고] HWAX포탈_연동_요청서.md`,
# 번들에서는 이 옆의 `HWAX-연동요청서.template.md`)을 **이 설치의 값**(slug · 이름 · 포트 · 접두)으로 채워
# `$INSTALL_DIR/HWAX-연동요청서.md` 에 쓴다. 손으로 고쳐 쓰면 다른 인스턴스의 포트가 남는다 — 그 한 줄이
# 포털의 라우트가 된다.
#
# 게이트웨이 위임 비밀(`HEAX_SSO_SECRET`)이 `.env` 에 없으면 여기서 만든다(있으면 그대로 — 이미 포털에 전한
# 값을 바꾸면 그 순간 위임이 전부 401 이다). **비밀과 내부 주소는 요청서에 쓰지 않는다** — 그 파일은 메일 ·
# 메신저로 돈다. 둘 다 담당에게 따로 전한다(화면에 읽는 길만 찍는다).
HWAX_REQUEST_TEMPLATE="HWAX-연동요청서.template.md"

hwax_request_template() {
    local bundled="$HERE/$HWAX_REQUEST_TEMPLATE" repo="$HERE/../docs/[참고] HWAX포탈_연동_요청서.md"
    if [[ -f "$bundled" ]]; then printf '%s' "$bundled"
    elif [[ -f "$repo" ]]; then printf '%s' "$repo"
    else err "요청서 틀이 없습니다 — $bundled (릴리스 번들에서 실행하세요)"; fi
}

env_file_get() { sed -n "s|^$1=||p" "$ENV_FILE" | tail -n1; }

cmd_hwax_request() {
    [[ -f "$ENV_FILE" ]] || err ".env 가 없습니다($ENV_FILE) — 이 인스턴스를 먼저 install 하세요"
    [[ -d "$INSTALL_DIR" ]] || err "설치 폴더가 없습니다($INSTALL_DIR) — 이 인스턴스를 먼저 install 하세요"
    local template out tmp prefix tagline made=0
    template="$(hwax_request_template)"
    out="$INSTALL_DIR/HWAX-연동요청서.md"
    # 게이트웨이의 env 접두 — 환경변수 이름이라 대문자 · 밑줄(slug 에는 하이픈이 없지만 규칙대로).
    prefix="$(printf '%s' "$APP_SLUG" | tr 'a-z-' 'A-Z_')"
    tagline="${APP_TAGLINE:-(한 줄 소개 — 포털 담당과 정한다)}"

    if [[ -z "$(env_file_get HEAX_SSO_SECRET)" ]]; then
        local secret
        secret="$(openssl rand -hex 32 2>/dev/null || python3 -c 'import secrets; print(secrets.token_hex(32))')"
        [[ "$secret" =~ ^[0-9a-f]{64}$ ]] || err "위임 비밀을 만들지 못했습니다(openssl · python3)"
        env_file_set HEAX_SSO_SECRET "$secret"
        unset secret
        made=1
    fi

    tmp="$out.tmp"
    # 틀 설명 상자는 뺀다 · 연달아 빈 줄은 하나로(`cat -s`).
    sed -e '/<!-- 틀: 시작 -->/,/<!-- 틀: 끝 -->/d' \
        -e "s|{{ID}}|$APP_SLUG|g" \
        -e "s|{{NAME}}|$(sed_escape "$APP_NAME")|g" \
        -e "s|{{TAGLINE}}|$(sed_escape "$tagline")|g" \
        -e "s|{{APP_PORT}}|$APP_PORT|g" \
        -e "s|{{MCP_PORT}}|$MCP_PORT|g" \
        -e "s|{{PREFIX}}|$prefix|g" \
        -e "s|{{DATE}}|$(date +%F)|g" \
        -e "s|{{VERSION}}|$(sed_escape "$VERSION")|g" \
        "$template" | cat -s > "$tmp"
    if grep -n '{{[A-Z_]*}}' "$tmp" >&2; then
        rm -f "$tmp"
        err "요청서 틀에 채우지 못한 자리가 있습니다(위) — 틀과 deploy.sh 의 자리 목록이 어긋났습니다"
    fi
    mv "$tmp" "$out"
    chmod 644 "$out"
    [[ $EUID -eq 0 ]] && { chown "$OPERATOR:$OPERATOR" "$out" 2>/dev/null || true; }

    info "요청서: $out"
    echo "    $APP_NAME ($APP_SLUG) · 앱 :$APP_PORT · MCP :$MCP_PORT · 게이트웨이 접두 $prefix — 포털 담당에게 이 파일을 보냅니다."
    echo
    echo "  따로 전할 것(파일에 없다):"
    case "$HA_ROLE" in
        master) echo "    · 서버 주소 — A(주, 이 서버) ${SELF_IP:-?} · B(대기) ${PEER_IP:-?}" ;;
        backup) echo "    · 서버 주소 — A(주) ${PEER_IP:-?} · B(대기, 이 서버) ${SELF_IP:-?}" ;;
        *)      echo "    · 서버 주소 — 이 서버 ${SELF_IP:-?} (단독)" ;;
    esac
    echo "    · 위임 비밀 — sudo grep '^HEAX_SSO_SECRET=' $ENV_FILE   (안전한 길로 — 메신저 평문 말고)"
    if [[ $made -eq 1 ]]; then
        echo
        warn "위임 비밀을 새로 만들어 $ENV_FILE 에 적었습니다 — 앱이 읽게 다시 띄우세요:"
        echo "    sudo APP_SLUG=$APP_SLUG ./deploy.sh restart${HA_ROLE:+   (이중화면 다른 서버에서도)}"
    fi
    # 게이트웨이 · 포털 nginx(`<slug>-mcp` 라우트)가 우리 MCP 를 부르려면 — 바인딩 · 받을 Host.
    # 포털 nginx 는 Host 에 포털 호스트를 싣는다 — 받을 Host 에 없으면 421(Origin 은 403)이고,
    # 그때 포털은 중계를 따로 두어야 한다. 받을 Host 에 포털 호스트 · 게이트웨이가 부르는 서버
    # 주소를 적으면 그 Origin 까지 받는다(mcp_server 의 `ontology.transport_security`, SP 판 그대로).
    local portal_host want
    portal_host="$(env_file_get PORTAL_LAUNCH_URL)"; portal_host="${portal_host#*://}"; portal_host="${portal_host%%/*}"
    want="${portal_host:-<포털 호스트>},${SELF_IP:-<A 주소>}:$MCP_PORT${PEER_IP:+,$PEER_IP:$MCP_PORT}"
    if [[ "$MCP_ENABLED" != "1" ]]; then
        warn "MCP 가 꺼져 있습니다(MCP_ENABLED=$MCP_ENABLED) — 게이트웨이가 붙을 MCP 가 없습니다."
    elif [[ "$MCP_HOST" == "127.0.0.1" || "$MCP_HOST" == "localhost" || "$MCP_HOST" == "::1" ]]; then
        warn "MCP 가 이 서버 안에만 열려 있습니다(MCP_HOST=$MCP_HOST) — 게이트웨이 · 포털 nginx 가 못 닿습니다:"
        echo "    sudo APP_SLUG=$APP_SLUG MCP_HOST=0.0.0.0 MCP_ALLOWED_HOSTS=$want ./deploy.sh update"
    elif [[ -z "$MCP_ALLOWED_HOSTS" ]]; then
        info "MCP 의 Host · Origin 검사가 꺼져 있습니다(바깥에 열고 받을 Host 를 안 적음) — 포털 nginx 로도 붙습니다. 켜 두려면:"
        echo "    sudo APP_SLUG=$APP_SLUG MCP_ALLOWED_HOSTS=$want ./deploy.sh update"
    elif [[ -n "$portal_host" && ",${MCP_ALLOWED_HOSTS// /}," != *",$portal_host,"* ]]; then
        warn "받을 Host(MCP_ALLOWED_HOSTS)에 포털 호스트($portal_host)가 없습니다 — 포털 nginx 의 $APP_SLUG-mcp 라우트가 421 · 403 입니다:"
        echo "    지금: $MCP_ALLOWED_HOSTS"
        # 옛 호스트는 그대로 둔다 — 포털이 그 길을 열기 전에는 게이트웨이 · 직접 주소가 그것으로 붙는다.
        echo "    sudo APP_SLUG=$APP_SLUG MCP_ALLOWED_HOSTS=$MCP_ALLOWED_HOSTS,$portal_host ./deploy.sh update"
    else
        info "MCP 가 받을 Host: $MCP_ALLOWED_HOSTS — 게이트웨이가 부르는 서버 주소(포트까지, 예: <A 주소>:$MCP_PORT)가 있는지 봅니다(없으면 421)."
    fi
    if [[ -z "$(env_file_get PORTAL_JWKS_URL)" ]]; then
        echo
        info "포털 담당에게 JWKS 주소(요청서 4-2)를 받으면:"
        echo "    sudo APP_SLUG=$APP_SLUG PORTAL_JWKS_URL=<받은 주소> PORTAL_LAUNCH_URL=https://hwax.sec.samsung.net/launch/$APP_SLUG ./deploy.sh update"
    fi
    local path; path="$(env_file_get PUBLIC_PATH)"
    if [[ -n "$path" && "$path" != "/$APP_SLUG" ]]; then
        warn "PUBLIC_PATH=$path 가 slug 와 다릅니다 — 요청서는 포털 id 를 slug($APP_SLUG)로 적습니다(이름은 하나로 — 요청서 2절)."
    fi
}

# ───────────────────────── 화면 주소의 접두어 ─────────────────────────
# **이중화든 단독이든 `/<slug>`** — `http://<서버>:<포트>/<slug>/`. Standard Platform · CompCore 운영(이중화)이
# 받는 모양과 같고, HWAX 포털이 넘기는 `/<id>/` 와도 같다(포털 id = slug). 단독 설치는 v0.14.0 까지 접두어
# 없이(`/`) 섰다. **접두어 없이 온 요청도 앱이 그대로 받는다**(`PrefixMiddleware`) — 옛 주소 · 게이트웨이의
# `/api/auth/sso` · MCP 의 `/api/…` 가 그대로 된다. 이미 적힌 값(빈 값 = 일부러 루트)은 건드리지 않는다.
sync_env_public_path() {
    [[ -f "$ENV_FILE" ]] || return 0
    grep -q '^PUBLIC_PATH=' "$ENV_FILE" && return 0
    env_file_set PUBLIC_PATH "/$APP_SLUG"
    info ".env: PUBLIC_PATH=/$APP_SLUG — 화면 주소가 http://<서버>:$APP_PORT/$APP_SLUG/ 입니다(접두어 없는 옛 주소도 그대로 됩니다 · 한 번 다시 로그인)"
}

place_sif() {
    [[ -f "$HERE/app.sif" ]] || err "app.sif 가 $HERE 에 없습니다 (릴리스 번들에서 실행하세요)"
    info "app.sif 배치 → $INSTALL_DIR/app.sif"
    install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/app.sif" "$INSTALL_DIR/app.sif"
}

# 컨테이너 안에서 한 번 실행. **웹 서비스와 같은 SIF·같은 .env 를 쓴다** —
# 다른 파이썬으로 마이그레이션을 돌리면 그 둘이 다른 스키마를 볼 수 있다.
in_container() {
    local backup_bind=()
    [[ -n "$BACKUP_HOST_DIR" ]] && backup_bind=(--bind "$BACKUP_HOST_DIR:/data/backup")
    as_op apptainer exec \
        --bind "$ENV_FILE:/opt/app/backend/.env:ro" \
        --bind "$FILESTORE_HOST_DIR:/data/filestore" \
        --bind "$LOG_HOST_DIR:/data/logs" \
        ${backup_bind[@]+"${backup_bind[@]}"} \
        "${SIF:-$INSTALL_DIR/app.sif}" "$@"
}

# ───────────────────────── pgvector — 온톨로지의 뜻 칸(SP ADR 0050) ─────────────────────────
# **pgvector** — 임베딩(글의 뜻을 숫자 1,024개로 적은 것)을 DB 에 담고 가까운 것을 찾는 확장. 온톨로지의
# `object_embeddings` 표(0015)가 그 형식을 쓴다 — 뜻으로 찾기 자체는 기본으로 꺼져 있어도(`EMBEDDING_BACKEND=off`)
# 표는 선다. pg_trgm 과 달리 「신뢰된 확장」 이 아니라 superuser 만 만든다 — 그래서 마이그레이션이 아니라 여기서
# postgres 계정으로 만든다(SP 판 그대로).
#
# **못 갖추면 멈춘다**(`require_vector`) — update 는 서비스를 **내리기 전에**(옛 판이 그대로 돈다), install · reset
# 은 마이그레이션 앞에서. prepare 는 경고하고 이어 간다. 고친 뒤 `sudo ./deploy.sh pgvector` 로 이것만 다시.
# **폐쇄망을 전제한다** — 번들의 `pgvector_debs/`(build_bundle.sh 가 빌드 머신 = 운영과 같은 우분투 24.04 에서
# 받는다)가 1순위, 없으면 apt.
#
# `extensions` 스키마에 둔다 — 앱의 표(public)와 섞이지 않고, 시험이 public 을 통째로 지웠다 세워도 남는다.
# 앱은 `extensions.vector` 로 적는다(search_path 에 기대지 않는다 — 복구한 DB 에는 그 설정이 따라오지 않는다).
VECTOR_SQL="SET client_min_messages = warning;
CREATE SCHEMA IF NOT EXISTS extensions;
GRANT USAGE ON SCHEMA extensions TO PUBLIC;
DO \$\$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        CREATE EXTENSION vector SCHEMA extensions;
    ELSIF (SELECT extnamespace::regnamespace::text FROM pg_extension WHERE extname = 'vector') <> 'extensions' THEN
        ALTER EXTENSION vector SET SCHEMA extensions;
    END IF;
END \$\$;
ALTER EXTENSION vector UPDATE;"
PG_SHARE="${PG_SHARE:-/usr/share/postgresql}"

# apt 는 **묻지 않게** — 스크립트로 도는 갱신에서 needrestart 의 「어느 서비스를 다시 띄울까」 창이 기다리면
# 갱신이 거기서 멈춘다. 다른 서비스를 다시 띄우지도 않는다(그것이 이 서버의 PostgreSQL 일 수 있다).
apt_quiet() { DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1 apt-get "$@"; }

# 패키지 — **대기 서버에도 깐다.** 확장은 복제로 오지만 그것을 읽는 라이브러리는 서버마다 있어야 하고,
# 승격하는 날 없으면 그 표를 못 읽는다. 번들의 .deb(빌드 머신 = 운영과 같은 우분투 24.04)가 1순위 —
# 폐쇄망에서도 되고 두 서버의 판이 같다. 없으면 apt.
ensure_vector_package() {  # $1=PostgreSQL 주 판(16)
    local major="$1" debs
    [[ -f "$PG_SHARE/$major/extension/vector.control" ]] && return 0
    info "pgvector 설치 (postgresql-$major-pgvector)"
    debs="$(compgen -G "${HERE:-.}/pgvector_debs/postgresql-$major-pgvector_*.deb" || true)"
    if [[ -n "$debs" ]]; then
        # apt 가 닿으면 의존성까지 함께 풀고, 완전 차단이면 dpkg 로 바로(의존성은 PostgreSQL 자신뿐이다).
        # shellcheck disable=SC2086
        apt_quiet install -y $debs 2>/dev/null || dpkg -i $debs 2>/dev/null || true
    fi
    [[ -f "$PG_SHARE/$major/extension/vector.control" ]] && return 0
    apt_quiet install -y --no-install-recommends "postgresql-$major-pgvector" && return 0
    warn "pgvector 를 깔지 못했습니다 — 저장소에 닿지 않고 번들에도 postgresql-$major-pgvector .deb 가 없습니다. 닿는 PC 에서 'apt-get download postgresql-$major-pgvector' 로 받아 옮겨 'sudo dpkg -i' 로 깐 뒤 sudo ./deploy.sh pgvector"
    return 1
}

ensure_vector() {
    local version major found
    version="$(sudo -u postgres psql -X -tAqc 'SHOW server_version_num' 2>/dev/null)" || version=""
    if [[ -z "$version" ]]; then
        warn "이 서버의 PostgreSQL 에 붙지 못해 pgvector 를 건너뜁니다 — DB 가 다른 서버면 그 서버에서 postgresql-<판>-pgvector 를 깔고: sudo -u postgres psql -d $DB_NAME -c 'CREATE SCHEMA IF NOT EXISTS extensions; GRANT USAGE ON SCHEMA extensions TO PUBLIC; CREATE EXTENSION IF NOT EXISTS vector SCHEMA extensions'"
        return 2   # 이 서버에서는 모른다 — 있는지는 마이그레이션이 본다(require_vector)
    fi
    major=$(( version / 10000 ))
    ensure_vector_package "$major" || return 1
    if pg_in_recovery; then
        # 대기는 만들 수 없다 — 주에서 만든 것이 복제로 온다. 아직 없으면 주 서버의 갱신이 만든다(B 먼저인
        # 이중화 갱신에서 B 가 여기 온다). 패키지는 깔았으니 그것으로 이 서버의 몫은 끝났다.
        found="$(sudo -u postgres psql -X -tAqd "$DB_NAME" -c "SELECT extversion FROM pg_extension WHERE extname = 'vector'" 2>/dev/null)" || found=""
        if [[ -n "$found" ]]; then
            info "pgvector: $found (주 DB 에서 복제로 왔다)"
        else
            info "pgvector: 패키지만 — 확장은 주 서버의 갱신이 만들어 복제로 온다"
        fi
        return 0
    fi
    if ! sudo -u postgres psql -X -v ON_ERROR_STOP=1 -q -d "$DB_NAME" -c "$VECTOR_SQL" >/dev/null; then
        warn "pgvector 확장을 만들지 못했습니다($DB_NAME) — 위의 psql 출력을 보세요"
        return 1
    fi
    found="$(sudo -u postgres psql -X -tAqd "$DB_NAME" -c "SELECT extversion FROM pg_extension WHERE extname = 'vector'")"
    info "pgvector: $found (extensions 스키마 · $DB_NAME)"
}

# **0015 부터 pgvector 를 쓰는 표가 있다**(`object_embeddings`) — 마이그레이션 앞에서 못 갖추면 여기서 멈춘다.
# update 는 서비스를 **내리기 전에** 부른다 — 내린 뒤 마이그레이션에서 멈추면 서비스가 꺼진 채 남는다(여기서
# 멈추면 옛 판이 그대로 돈다). DB 가 다른 서버라 이 서버에서 모르면(2) 지나간다 — 없으면 마이그레이션이 할
# 일을 말하며 멈춘다. 대기 서버는 패키지만 깔면 된다(확장은 주에서 복제로 온다 — ensure_vector 가 0).
require_vector() {
    local rc=0
    ensure_vector || rc=$?
    case "$rc" in
        0) ;;
        2) warn "pgvector 를 이 서버에서 확인하지 못했습니다 — DB 서버에 확장이 있어야 합니다(없으면 마이그레이션이 할 일을 말하며 멈춥니다)" ;;
        *) err "pgvector 를 갖추지 못해 멈춥니다 — 온톨로지의 뜻 칸 표(object_embeddings)가 확장을 씁니다. 위의 경고대로 고친 뒤 같은 명령을 다시 실행하세요(갱신이면 옛 판이 그대로 돕니다)" ;;
    esac
}

run_migrations() {
    info "마이그레이션 적용"
    in_container sh -c 'cd /opt/app/backend && /opt/app/venv/bin/python -m alembic upgrade head'
}

# 판마다의 업데이트 안내(`backend/seeds/notices`)를 공지 **초안**으로 넣는다 — 시스템 관리자가 공지
# 화면에서 읽고 발행한다. 같은 판은 두 번 안 들어오고 지운 초안도 안 되살아난다. **실패해도 배포를
# 세우지 않는다** — 안내가 비는 것은 불편이지 장애가 아니다. 이중화(A · B)면 주 DB 로 가므로 두 번째
# 서버에서는 넣을 것이 없다고 나온다.
run_notices() {
    info "업데이트 안내를 공지 초안으로 (이미 넣은 판은 건너뜀)"
    in_container sh -c 'cd /opt/app/backend && /opt/app/venv/bin/python scripts/import_notices.py' \
        || warn "업데이트 안내를 넣지 못했습니다 — 배포는 계속합니다(나중에 같은 스크립트를 다시 돌리면 됩니다)"
}

run_seed() {
    # 뿌리 부서와 관리자 계정. **이것 없이는 아무도 로그인할 수 없다** —
    # 가입은 승인이 필요한데 승인할 사람이 없기 때문이다. 멱등하다.
    info "설치 시드 (이미 있으면 건드리지 않음)"
    in_container sh -c 'cd /opt/app/backend && /opt/app/venv/bin/python scripts/seed_install.py'
}

# ───────────────────────── update 의 안전장치(SP 판 + 해석 워커 ★) ─────────────────────────
# update 는 서비스를 내린 뒤 SIF 를 갈고 마이그레이션한다. 그 사이에서 실패하면 서비스가 내려간 채 멈추고, 옛 번들
# 폴더에서 치면 DB 구조가 같을 때 조용히 판이 내려간다(SP 2026-11-08 점검). 그래서 — 해석 플랫폼 몫(SP 에 없는 것)은 ★:
#   1) 내리기 **전에** — 지금 깔린 판을 읽어 판이 내려가면 멈추고(ALLOW_DOWNGRADE=1 이면 통과), 새 SIF 를 옆
#      (app.sif.new)에 놓고, 그 이미지가 지금 DB 의 리비전을 아는지 본다. 여기서 실패하면 서비스는 그대로 돈다.
#   2) 내린 **뒤에** 실패하면 — 직전 SIF 로 되돌리고 다시 켠다(`update_rollback`). 마이그레이션은 한 트랜잭션이라
#      실패했으면 DB 는 그대로다.
#   3) 내리기 **전에** — 이번 갱신의 마이그레이션을 **지금 DB 부터** 세어 보인다(서버는 판을 건너뛰어 온다).
#      데이터를 지우는 것이 있으면 ★ 백업 폴더가 있을 때 **옛 판이 도는 동안 백업을 한 번 받는다**
#      (`update_backup_now`), 없으면 최근 백업을 보이고 묻는다(`update_migration_notice`, CONFIRM_DROPS=1 이면 지나감).
#   4) 내리기 **전에** — 이 설치의 타이머(동기화 · 지표 · 백업)를 멈추고, 도는 것이 있으면 끝나기를 기다린다
#      (`update_pause_timers` · `update_wait_jobs`). 백업의 pg_dump 가 표마다 AccessShareLock 을 쥔 채 돌면
#      마이그레이션의 ALTER TABLE 이 그 뒤에서 서비스를 내린 채 기다린다(SP 2026-11-28 점검). 마이그레이션도
#      잠금을 60초까지만 기다린다(`migrations/env.py`) — 넘으면 실패해 2) 로. 멈춘 타이머는 **끝나는 모든 길에서**
#      되살린다(`update_on_exit` — 성공 · 실패 · Ctrl-C · SIGTERM · ssh 끊김).
#   ★5) 내리기 **전에** — 도는 해석이 있으면 사람이 고른다(`update_running_solves`): 끝날 때까지 기다림 · 지금
#      멈추고 다시 대기 · 그만. 해석 워커는 **마이그레이션 전에** 멈춘다(`stop_solve_workers`) — 옛 코드가 새 DB
#      구조 위에서 작업을 끝내면 지운 칸에서 멈추고, 도는 STE 솔브는 `users` 를 쥐어 0015 를 막는다(2026-11-29 실측).
#   6) 다시 켠 뒤 **준비됨(/api/health/ready)이 설 때까지** 되돌리기를 쥔다 — 기동하다 죽는 판 · 503 인 판이
#      「[OK] 갱신 완료」 를 찍고 내려간 채 남지 않게.
UPDATE_DOWN=0          # 서비스를 내렸고 아직 준비됨을 못 봤다
UPDATE_FROM=""         # 지금 깔린 판(update_preflight 가 읽는다)
UPDATE_PREV_MOVED=0    # 직전 SIF 를 app.sif.prev 로 옮겼다
UPDATE_MIGRATIONS=""   # 이번 갱신의 마이그레이션 수(update_migration_notice) — 모르면 빈 값
UPDATE_MIGRATED=0      # 마이그레이션을 적용했다(되돌려도 DB 는 새 구조)
UPDATE_BACKUP=0        # ★ 내리기 전에 백업을 받는다(데이터를 지우는 마이그레이션 · 백업 폴더가 있다)
UPDATE_PAUSED_TIMERS=()  # update 가 멈춘 타이머(다시 켤 것)

# 지금 깔린 판 — 깔린 SIF 가 들고 있는 BUILD_INFO(`/api/health` 의 version 과 같다). 앱이 꺼져 있어도 읽는다.
installed_version() {
    [[ -f "$INSTALL_DIR/app.sif" ]] || return 0
    as_op apptainer exec "$INSTALL_DIR/app.sif" sed -n 's|^version=||p' /opt/app/BUILD_INFO.txt \
        2>/dev/null | tail -n1 || true
}

# 판이 내려가나 — $1 지금 판, $2 번들 판(`sort -V`). 같으면 다시 까는 것이고, 모르면 막지 않는다.
# 새 판이 **뜨지 않을** 비밀이면 내리기 전에 멈춘다 — 서비스는 그대로 돈다(SP ADR 0105 §1.4). 규칙은
# env-check.sh 의 `check_secrets` 하나다(앱의 기동 검사 `main.py _guard_production_secrets` 와 같다):
# 기본값 · 예시의 자리표(REPLACE_…)는 누구나 아는 값이라 오류, 짧은 값(32자 미만)은 경고만. 예전에는
# 내리고 마이그레이션한 **뒤에** 앱이 뜨지 않아서야 알았다(되돌리기는 되지만 그동안 서비스가 내려가 있다).
# 이미지가 APP_ENV 를 production 으로 덮으므로 .env 의 APP_ENV 는 안 본다.
update_check_secrets() {
    local checker="$HERE/env-check.sh" shown
    if [[ ! -f "$checker" ]]; then
        warn "env-check.sh 가 $HERE 에 없어 비밀 점검을 건너뜁니다 — 앱이 뜨지 않으면 update 가 직전 판으로 되돌립니다."
        return 0
    fi
    if shown="$(bash "$checker" --secrets "$ENV_FILE" 2>&1)"; then
        [[ -z "$shown" ]] || printf '%s\n' "$shown" | sed 's/^ *경고 */경고: /' >&2
        return 0
    fi
    printf '%s\n' "$shown" | sed 's/^ *\(오류\|경고\) */\1: /' >&2
    err "새 판이 뜨지 않을 비밀입니다(위의 오류) — 서비스는 그대로 돌고 있습니다. $ENV_FILE 을 고치고 다시 update 하세요(JWT_SECRET 은 python3 -c 'import secrets; print(secrets.token_urlsafe(48))' — 바꾸면 전원이 다시 로그인합니다, HEAX_SSO_SECRET 은 openssl rand -hex 32 로 만들어 포털 담당에게 전하거나 위임을 안 쓰면 비웁니다)."
}

is_downgrade() {
    [[ -n "$1" && -n "$2" && "$1" != "$2" ]] || return 1
    [[ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -n1)" == "$1" ]]
}

update_preflight() {
    UPDATE_FROM="$(installed_version)"
    if is_downgrade "$UPDATE_FROM" "$VERSION"; then
        [[ "${ALLOW_DOWNGRADE:-0}" == "1" ]] || err "판이 내려갑니다: 지금 $UPDATE_FROM → 이 번들 $VERSION — 옛 번들 폴더에서 친 것 아닌가요? 서비스는 그대로 돌고 있습니다. 정말 내리려면: sudo ALLOW_DOWNGRADE=1 APP_SLUG=$APP_SLUG ./deploy.sh update (DB 는 내려가지 않는다 — 그사이 DB 구조가 바뀌었으면 아래 확인에서 멈춘다)"
        warn "판을 내립니다: $UPDATE_FROM → $VERSION (ALLOW_DOWNGRADE=1)"
    fi
    [[ -f "$HERE/app.sif" ]] || err "app.sif 가 $HERE 에 없습니다 (릴리스 번들에서 실행하세요)"
    info "새 SIF 를 옆에 놓기 → $INSTALL_DIR/app.sif.new (서비스는 돌고 있다)"
    install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/app.sif" "$INSTALL_DIR/app.sif.new"
    info "새 판($VERSION)이 지금 DB 를 아는지 확인"
    local said
    if ! said="$(SIF="$INSTALL_DIR/app.sif.new" in_container sh -c \
        'cd /opt/app/backend && /opt/app/venv/bin/python -m alembic current' 2>&1)"; then
        rm -f "$INSTALL_DIR/app.sif.new"
        err "이 번들($VERSION)로는 지금 DB 를 열 수 없습니다 — 서비스는 그대로 돌고 있습니다. DB 가 이 번들보다 앞선 판으로 올라가 있으면 그 판의 번들 폴더에서 치세요. 마지막 줄: $(printf '%s\n' "$said" | tail -n1)"
    fi
    update_migration_notice "$(printf '%s\n' "$said" | grep -oE '^[0-9]{4}_[A-Za-z0-9_]+' | tail -n1 || true)"
}

# 최근 DB 백업 — `backup.sh` 의 덤프(`<BACKUP_DIR>/db/db-<시각>.dump`). 모르면 그렇다고 말한다.
latest_backup() {
    local dir="${BACKUP_HOST_DIR:-}" last=""
    if [[ -z "$dir" || ! -d "$dir/db" ]]; then
        echo "백업 폴더를 모릅니다(BACKUP_HOST_DIR) — 먼저 sudo ./backup.sh"
        return 0
    fi
    last="$(find "$dir/db" -maxdepth 1 -name 'db-*.dump' -printf '%f\n' 2>/dev/null | sort | tail -n1 || true)"
    if [[ -n "$last" ]]; then echo "$dir/db/$last"; else echo "없습니다 — 먼저 sudo ./backup.sh"; fi
}

# **이번 갱신이 DB 를 어떻게 바꾸나** — 새 이미지 안의 `release_notes.py pending` 이 지금 DB 리비전($1)부터
# 끝까지를 센다. 번들의 CHANGES.md 는 앞 릴리스와 견준 것이라 판을 건너뛴 서버에는 모자란다. 데이터를 지우는
# 마이그레이션(표 · 칸 지우기)이 있으면 되돌려도 그 값은 안 돌아온다 — ★ 백업 폴더가 있으면 내리기 전에 백업을
# 받기로 하고(`update_backup_now`, SKIP_UPDATE_BACKUP=1 이면 안 받음), 없으면 최근 백업을 보이고 **서비스를 내리기
# 전에** 묻는다 — 터미널이 아니면 CONFIRM_DROPS=1 일 때만 지나간다. 셀 수 없으면 막지 않는다.
update_migration_notice() {
    local current="$1" said="" first="" count drops
    if [[ -z "$current" ]]; then
        warn "지금 DB 의 리비전을 읽지 못해 이번 갱신의 마이그레이션을 세지 않습니다"
        return 0
    fi
    if ! said="$(SIF="$INSTALL_DIR/app.sif.new" in_container /opt/app/venv/bin/python \
        /opt/app/backend/scripts/release_notes.py pending --from "$current" 2>&1)"; then
        warn "이번 갱신의 마이그레이션을 세지 못했습니다 — 그대로 갑니다: $(printf '%s\n' "$said" | tail -n1)"
        return 0
    fi
    # 셈 줄을 **찾는다** — apptainer 의 경고가 앞에 섞일 수 있다(stderr 도 함께 받으므로).
    first="$(printf '%s\n' "$said" | grep -m1 -E '^pending=[0-9]+ drops=[0-9]+$' || true)"
    if [[ ! "$first" =~ ^pending=([0-9]+)\ drops=([0-9]+)$ ]]; then
        warn "이번 갱신의 마이그레이션을 읽지 못했습니다 — 그대로 갑니다: $(printf '%s\n' "$said" | tail -n1)"
        return 0
    fi
    count="${BASH_REMATCH[1]}"
    drops="${BASH_REMATCH[2]}"
    UPDATE_MIGRATIONS="$count"
    if (( count == 0 )); then
        info "DB 마이그레이션: 없음 — 이번 갱신은 DB 구조를 안 바꿉니다(지금 $current)"
        return 0
    fi
    info "DB 마이그레이션 ${count}개(지금 $current 부터) — 다시 켜기 전에 적용합니다. 그 뒤 앞 판 이미지로 되돌려도 DB 는 새 구조 그대로입니다:"
    printf '%s\n' "$said" | sed -n '/^pending=/,$p' | sed -n '2,$p'
    (( drops == 0 )) && return 0
    warn "데이터를 지우는 마이그레이션이 ${drops}개 있습니다(위의 ⚠) — 되돌려도 지운 값은 돌아오지 않습니다."
    if [[ -n "$BACKUP_HOST_DIR" && -f "$HERE/backup.sh" && "${SKIP_UPDATE_BACKUP:-0}" != "1" ]]; then
        info "그래서 서비스를 내리기 전에 백업을 한 번 받습니다(타이머를 멈춘 뒤, 옛 판이 도는 동안) → $BACKUP_HOST_DIR"
        UPDATE_BACKUP=1
        return 0
    fi
    warn "최근 백업: $(latest_backup)"
    if [[ "${CONFIRM_DROPS:-0}" == "1" ]]; then
        warn "CONFIRM_DROPS=1 — 묻지 않고 갑니다"
        return 0
    fi
    if [[ -t 0 ]]; then
        local answer=""
        read -r -p "백업을 확인했고 계속합니다 — 서비스를 내리고 적용할까요? [y/N] " answer || true
        [[ "$answer" == "y" || "$answer" == "Y" ]] && return 0
    fi
    rm -f "$INSTALL_DIR/app.sif.new"
    err "갱신을 멈췄습니다 — 서비스는 그대로 돌고 있습니다. 백업을 확인한 뒤 다시 치세요. 묻지 않고 가려면: sudo CONFIRM_DROPS=1 APP_SLUG=$APP_SLUG ./deploy.sh update"
}

# ★ 갱신 전 백업 — **옛 판이 도는 동안** 번들의 backup.sh 로 한 번 받는다(앞의 같은 시각 덤프를 건너뛰는 설정을
# 끈다 — 밤 백업 뒤에 바뀐 것까지). 못 받으면 내리기 전에 멈춘다(서비스는 그대로, 타이머는 덫이 되살린다).
update_backup_now() {
    (( UPDATE_BACKUP )) || return 0
    if ! as_op env SKIP_IF_FRESH_HOURS=0 bash "$HERE/backup.sh" \
        -e "$ENV_FILE" -f "$FILESTORE_HOST_DIR" -o "$BACKUP_HOST_DIR"; then
        rm -f "$INSTALL_DIR/app.sif.new"
        err "갱신 전 백업을 받지 못해 멈춥니다 — 서비스는 그대로 돌고 있습니다. 위의 backup.sh 출력을 보고 고친 뒤 다시 치세요. 백업 없이 가려면: sudo SKIP_UPDATE_BACKUP=1 CONFIRM_DROPS=1 APP_SLUG=$APP_SLUG ./deploy.sh update"
    fi
    info "갱신 전 백업: $(latest_backup)"
}

# 이 설치의 주기 일 — 타이머로 도는 oneshot 서비스(이름 = <이름>.service · <이름>.timer).
update_timer_names() {
    printf '%s\n' "$SYNC_SERVICE_NAME" "$METRICS_SERVICE_NAME" "$BACKUP_SERVICE_NAME"
}

# 켜져 있는 타이머를 멈추고 기억한다 — 다시 켠 뒤(되돌린 뒤에도) `update_resume_timers` 가 되살린다.
update_pause_timers() {
    local one
    UPDATE_PAUSED_TIMERS=()
    while read -r one; do
        [[ -n "$one" ]] || continue
        [[ "$(systemctl is-active "$one.timer" 2>/dev/null || true)" == "active" ]] || continue
        systemctl stop "$one.timer" && UPDATE_PAUSED_TIMERS+=("$one")
    done < <(update_timer_names)
    if (( ${#UPDATE_PAUSED_TIMERS[@]} )); then
        info "타이머를 잠시 멈춤(다시 켠 뒤 되살린다): ${UPDATE_PAUSED_TIMERS[*]}"
    fi
    return 0
}

# 멈춘 타이머를 되살린다 — **그사이 끈(disable) 것은 켜지 않는다**(setup_* 가 설정을 따라 끈 것이다).
update_resume_timers() {
    local one
    for one in ${UPDATE_PAUSED_TIMERS[@]+"${UPDATE_PAUSED_TIMERS[@]}"}; do
        [[ "$(systemctl is-enabled "$one.timer" 2>/dev/null || true)" == "enabled" ]] || continue
        systemctl start "$one.timer" 2>/dev/null \
            || warn "$one.timer 를 다시 켜지 못했습니다 — sudo systemctl start $one.timer"
    done
    UPDATE_PAUSED_TIMERS=()
    return 0
}

# 주기 일이 **지금 돌고 있으면** 끝나기를 기다린다(UPDATE_WAIT_SECONDS, 기본 300초) — 마이그레이션이 없으면
# 안 기다린다(잠그는 문장이 없다). 끝나지 않으면 타이머를 되살리고 **내리기 전에** 멈춘다(서비스는 그대로).
update_wait_jobs() {
    [[ "$UPDATE_MIGRATIONS" == "0" ]] && return 0
    local limit="${UPDATE_WAIT_SECONDS:-300}" waited=0 one state busy=()
    while :; do
        busy=()
        while read -r one; do
            [[ -n "$one" ]] || continue
            state="$(systemctl is-active "$one.service" 2>/dev/null || true)"
            [[ "$state" == "active" || "$state" == "activating" || "$state" == "reloading" ]] && busy+=("$one")
        done < <(update_timer_names)
        (( ${#busy[@]} )) || return 0
        if (( waited >= limit )); then
            update_resume_timers
            rm -f "$INSTALL_DIR/app.sif.new"
            err "지금 ${busy[*]} 이(가) 돌고 있습니다(${limit}초 기다림) — DB 를 쥔 채로는 마이그레이션이 잠금을 기다리다 멈춥니다. 서비스는 그대로 돌고 있습니다. 끝난 뒤 다시 치거나, 멈춘 뒤 치세요: sudo systemctl stop ${busy[*]/%/.service}  (더 기다리려면 sudo UPDATE_WAIT_SECONDS=<초> ./deploy.sh update)"
        fi
        (( waited == 0 )) && info "도는 일이 끝나기를 기다립니다(최대 ${limit}초): ${busy[*]}"
        sleep 5
        waited=$((waited + 5))
    done
}

# ★ 도는 해석 — 갱신은 해석 워커를 다시 띄운다. 도는 것이 있으면 사람이 고른다(UPDATE_RUNNING):
#   wait    — 끝날 때까지 기다린다(UPDATE_WAIT_SOLVES 초, 기본 0 = 끝까지). 그동안 워커가 대기 작업을 새로 집을 수 있다.
#   requeue — 지금 멈춘다 — 워커가 TERM 을 받아 그 작업을 **다시 대기**로 돌린다(실패가 아니다, 시도로 세지 않는다).
#             지금 깔린 판이 그 기능 앞이면 워커가 하던 일을 끝내려다 5분(TimeoutStopSec) 뒤 끊기고, 다른 워커가
#             되살린다(시도 한 번으로 센다).
#   (없음)  — 터미널이면 묻고, 아니면 **내리기 전에 멈춘다**(서비스는 그대로).
# 새 이미지로 지금 DB 를 읽는다(`scripts/running_simulations.py` — 모델이 아니라 SQL). 셀 수 없으면 말하고 지나간다.
update_running_solves() {
    local said first count queued answer="" choice="${UPDATE_RUNNING:-}" waited=0 limit="${UPDATE_WAIT_SOLVES:-0}"
    while :; do
        if ! said="$(SIF="$INSTALL_DIR/app.sif.new" in_container /opt/app/venv/bin/python \
            /opt/app/backend/scripts/running_simulations.py 2>&1)"; then
            warn "도는 해석을 세지 못했습니다 — 그대로 갑니다(서버 화면 「워커 · 솔버」 카드에서 확인하세요): $(printf '%s\n' "$said" | tail -n1)"
            return 0
        fi
        first="$(printf '%s\n' "$said" | grep -m1 -E '^running=[0-9]+ queued=[0-9]+$' || true)"
        if [[ ! "$first" =~ ^running=([0-9]+)\ queued=([0-9]+)$ ]]; then
            warn "도는 해석을 읽지 못했습니다 — 그대로 갑니다: $(printf '%s\n' "$said" | tail -n1)"
            return 0
        fi
        count="${BASH_REMATCH[1]}"
        queued="${BASH_REMATCH[2]}"
        if (( count == 0 )); then
            info "도는 해석: 없음 (대기 ${queued}개 — 다시 켠 뒤 이어서 돈다)"
            return 0
        fi
        if [[ "$choice" == "wait" ]]; then
            if (( limit > 0 && waited >= limit )); then
                rm -f "$INSTALL_DIR/app.sif.new"
                err "도는 해석이 ${limit}초 안에 끝나지 않았습니다 — 서비스는 그대로 돌고 있습니다. 끝난 뒤 다시 치거나: sudo UPDATE_RUNNING=requeue APP_SLUG=$APP_SLUG ./deploy.sh update (지금 멈추고 다시 대기)"
            fi
            if (( waited % 300 == 0 )); then
                info "도는 해석 ${count}개가 끝나기를 기다립니다(${waited}초째 · 대기 ${queued}개):"
                printf '%s\n' "$said" | sed -n '/^running=/,$p' | sed -n '2,$p'
            fi
            sleep 15
            waited=$((waited + 15))
            continue
        fi
        warn "도는 해석이 ${count}개 있습니다 — 갱신은 해석 워커를 다시 띄웁니다:"
        printf '%s\n' "$said" | sed -n '/^running=/,$p' | sed -n '2,$p'
        if [[ -z "$choice" && -t 0 ]]; then
            read -r -p "[w] 끝날 때까지 기다림 · [r] 지금 멈추고 다시 대기 · [N] 그만 — 고르세요: " answer || true
            case "$answer" in
                w|W) choice=wait; continue ;;
                r|R) choice=requeue ;;
            esac
        fi
        if [[ "$choice" == "requeue" ]]; then
            warn "지금 멈춥니다 — 도는 해석 ${count}개는 다시 대기로 돌아가, 다시 켠 뒤 처음부터 다시 풉니다."
            return 0
        fi
        rm -f "$INSTALL_DIR/app.sif.new"
        err "도는 해석이 ${count}개 있어 멈춥니다 — 서비스는 그대로 돌고 있습니다. 끝난 뒤 다시 치거나 고르세요: sudo UPDATE_RUNNING=wait APP_SLUG=$APP_SLUG ./deploy.sh update (끝날 때까지 기다림) · sudo UPDATE_RUNNING=requeue APP_SLUG=$APP_SLUG ./deploy.sh update (지금 멈추고 다시 대기)"
    done
}

# ★ 해석 워커를 **마이그레이션 전에** 멈춘다. 새 유닛(KillMode=mixed)을 먼저 렌더해 TERM 이 워커 본체에만 가게
# 하고(도는 작업 → 다시 대기), 인스턴스를 **한꺼번에** 멈춘다(차례로 멈추면 워커마다 기다림이 쌓인다).
stop_solve_workers() {
    [[ -f "$WORKER_SERVICE_UNIT" ]] || return 0
    if [[ -f "$HERE/worker.service.template" ]]; then
        render_unit_paths "$HERE/worker.service.template" > "$WORKER_SERVICE_UNIT"
        systemctl daemon-reload
    fi
    info "해석 워커 중지 (${WORKER_SERVICE_NAME}@*)"
    systemctl stop "${WORKER_SERVICE_NAME}@*" 2>/dev/null || true
}

# 되돌릴 때 — 멈췄던 워커를 다시 띄운다(데이터 작업 워커는 꺼 둔 것이면 그대로).
start_workers_again() {
    local i
    for (( i = 1; i <= WORKER_COUNT; i++ )); do
        systemctl start "${WORKER_SERVICE_NAME}@${i}" 2>/dev/null || true
    done
    if [[ "$(systemctl is-enabled "$DATAWORKER_SERVICE_NAME" 2>/dev/null || true)" == "enabled" ]]; then
        systemctl start "$DATAWORKER_SERVICE_NAME" 2>/dev/null || true
    fi
}

# 직전 SIF 를 남기고 새 SIF 로 간다. **같은 판을 다시 까는 것이면 app.sif.prev 를 덮지 않는다** —
# 연달아 두 번 쳐도 그 앞 판으로 되돌릴 자리가 남는다.
swap_sif() {
    if [[ -f "$INSTALL_DIR/app.sif" && ( -z "$UPDATE_FROM" || "$UPDATE_FROM" != "$VERSION" ) ]]; then
        info "직전 SIF 보관 → app.sif.prev"
        mv -f "$INSTALL_DIR/app.sif" "$INSTALL_DIR/app.sif.prev"
        UPDATE_PREV_MOVED=1
    fi
    mv -f "$INSTALL_DIR/app.sif.new" "$INSTALL_DIR/app.sif"
}

# 서비스를 내린 뒤 실패하면(EXIT 덫) — 직전 SIF 로 되돌리고 다시 켠다. 성공한 뒤에는 아무것도 안 한다.
update_rollback() {
    local code="${1:-$?}"  # update_on_exit 가 넘긴다 — 덫으로 바로 불리면 $?
    [[ $UPDATE_DOWN -eq 1 && $code -ne 0 ]] || return 0
    UPDATE_DOWN=0
    warn "갱신이 서비스를 내린 뒤 실패했습니다 — 직전 판${UPDATE_FROM:+($UPDATE_FROM)}으로 되돌리고 다시 켭니다"
    if [[ $UPDATE_PREV_MOVED -eq 1 && -f "$INSTALL_DIR/app.sif.prev" ]]; then
        mv -f "$INSTALL_DIR/app.sif.prev" "$INSTALL_DIR/app.sif"
    fi
    rm -f "$INSTALL_DIR/app.sif.new"
    systemctl stop "$SERVICE_NAME" 2>/dev/null || true  # 새 판이 떠 있었으면(준비됨을 못 봤다) 내린다
    systemctl start "$SERVICE_NAME" || warn "$SERVICE_NAME 을 다시 켜지 못했습니다 — journalctl -u $SERVICE_NAME -n 50"
    start_workers_again
    update_resume_timers
    health_check >/dev/null || warn "되돌린 판도 아직 준비되지 않았습니다 — sudo ./deploy.sh status · journalctl -u $SERVICE_NAME -n 50"
    if (( UPDATE_MIGRATED )); then
        warn "되돌렸습니다. **마이그레이션은 적용된 채입니다** — 옛 판이 새 DB 구조 위에서 돕니다(칸 · 표를 더한 것은 대개 괜찮다). 위의 오류를 고친 뒤 다시 update 하세요. 데이터를 지우는 마이그레이션이 있었으면 갱신 전 백업에서 복구합니다(README 「되돌리기」)."
    else
        warn "되돌렸습니다. 마이그레이션은 한 트랜잭션이라 실패했으면 DB 는 그대로입니다 — 위의 오류를 고친 뒤 다시 update 하세요. 「lock timeout」 으로 멈췄으면 다른 접속(백업의 pg_dump · 긴 작업)이 표를 쥐고 있던 것입니다 — 그것이 끝난 뒤 다시 치세요."
    fi
    exit "$code"
}

# update 가 끝나는 **모든 길**(성공 · 실패 · Ctrl-C · SIGTERM · ssh 끊김)에서 — 서비스를 내린 뒤 실패했으면
# 되돌리고(update_rollback), 어느 길이든 멈춘 타이머를 되살린다. 덫 안에서는 멈추지 않는다(set +e) — ssh 가
# 끊겨 글을 못 찍어도 되살리기는 끝까지 간다.
update_on_exit() {
    local code=$?
    set +e
    trap - INT TERM HUP
    update_rollback "$code"
    update_resume_timers
    exit "$code"
}

# 덫을 건다 — 타이머를 멈추기 **전에.** 신호는 exit 로 바꿔 EXIT 덫이 돌게 한다(130 · 143 · 129).
update_arm_exit() {
    trap update_on_exit EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
}

# **임시 파일 상한을 앱이 요청마다 걸 수 있게 한다**(SP ADR 0048 — `shared/querycap.py`). 정렬 · 해시가 디스크로
# 넘어간 임시 파일에 상한이 없으면 무거운 질의 하나가 디스크를 다 채워 DB 가 멈춘다. 그 설정(temp_file_limit)은
# superuser 만 바꾸므로 앱 계정에 권한을 준다(PostgreSQL 15 부터). 권한이 없으면 앱은 상한 없이 돈다 — 그래서
# 실패해도 멈추지 않는다. 대기 서버는 건너뛴다(주에서 준 것이 복제로 넘어온다). 멱등하다.
grant_temp_limit() {
    pg_in_recovery && return 0
    local version
    version="$(sudo -u postgres psql -X -tAqc 'SHOW server_version_num' 2>/dev/null)" || version=""
    if [[ -z "$version" ]]; then
        warn "이 서버의 PostgreSQL 에 붙지 못해 임시 파일 상한 권한을 건너뜁니다(DB 가 다른 서버면 그 서버에서: GRANT SET ON PARAMETER temp_file_limit TO \"$DB_USER\")"
        return 0
    fi
    if (( version < 150000 )); then
        warn "PostgreSQL 15 아래라 앱이 임시 파일 상한을 걸 수 없습니다"
        return 0
    fi
    if sudo -u postgres psql -X -qc "GRANT SET ON PARAMETER temp_file_limit TO \"$DB_USER\"" >/dev/null; then
        info "임시 파일 상한 권한: $DB_USER (읽기 요청마다 READ_TEMP_LIMIT)"
    else
        warn "임시 파일 상한 권한을 주지 못했습니다 — 앱은 상한 없이 돕니다"
    fi
}

# 유닛 템플릿의 자리표시 — 세 유닛(앱 · 동기화 · 백업)이 같은 경로를 본다.
# 백업 폴더가 없으면 그 --bind 줄을 통째로 뺀다(apptainer 는 없는 원본을 거부한다).
render_unit_paths() {  # $1=template
    # 줄 끝의 '\' 가 다음 줄로 잇는다 — 빈 줄로 두면 거기서 명령이 끊기므로 줄을 아예 지운다.
    local backup_sed ansys_sed
    if [[ -n "$BACKUP_HOST_DIR" ]]; then
        backup_sed="s|^@@BACKUP_BIND@@.*|    --bind $BACKUP_HOST_DIR:/data/backup \\\\|"
    else
        backup_sed='/^@@BACKUP_BIND@@/d'
    fi
    # 해석 워커만 쓰는 자리 — Ansys 설치본. 앱 유닛 템플릿에는 이 표식이 없어 아무 일도 안 한다.
    # CAD 가 내보내는 공용 폴더 — 앱(탐색 · 가져오기)과 워커 유닛이 같은 것을 본다.
    local doe_sed
    if [[ -n "$DOE_ROOT_HOST_DIR" ]]; then
        doe_sed="s|^@@DOE_BIND@@.*|    --bind $DOE_ROOT_HOST_DIR:$DOE_ROOT_IN_CONTAINER:ro \\\\|"
    else
        doe_sed='/^@@DOE_BIND@@/d'
    fi
    local ansys_env_sed
    if [[ -n "$ANSYS_HOST_DIR" ]]; then
        ansys_sed="s|^@@ANSYS_BIND@@.*|    --bind $ANSYS_HOST_DIR:/ansys_inc \\\\|"
        # 컨테이너 안에서 보는 경로다. 호스트 경로를 심으면 그 경로는 컨테이너에 없다.
        ansys_env_sed="s|^@@ANSYS_ENV@@.*|Environment=AWP_ROOT${ANSYS_VERSION}=/ansys_inc/v${ANSYS_VERSION}|"
    else
        ansys_sed='/^@@ANSYS_BIND@@/d'
        ansys_env_sed='/^@@ANSYS_ENV@@/d'
    fi
    # 데이터 작업 워커만 쓰는 자리 — 그 서버를 재서 정한 상한. 다른 템플릿에는 이 표식이 없다.
    dataworker_limits
    sed -e "s|@@USER@@|$OPERATOR|g" \
        -e "s|@@INSTALL_DIR@@|$INSTALL_DIR|g" \
        -e "s|@@APP_NAME@@|$APP_NAME|g" \
        -e "s|@@APP_SLUG@@|$APP_SLUG|g" \
        -e "s|@@DATAWORKER_CPU_PERCENT@@|$DATAWORKER_CPU_QUOTA|g" \
        -e "s|@@DATAWORKER_MEMORY_MAX@@|$DATAWORKER_MEMORY_LIMIT|g" \
        -e "s|@@ENV_FILE@@|$ENV_FILE|g" \
        -e "s|@@FILESTORE_DIR@@|$FILESTORE_HOST_DIR|g" \
        -e "s|@@LOG_DIR@@|$LOG_HOST_DIR|g" \
        -e "s|@@BACKUP_DIR@@|${BACKUP_HOST_DIR:-}|g" \
        -e "$backup_sed" \
        -e "$doe_sed" \
        -e "$ansys_sed" \
        -e "$ansys_env_sed" \
        "$1"
}

render_service_unit() {
    [[ -f "$HERE/app.service.template" ]] || err "app.service.template 이 $HERE 에 없습니다"
    info "systemd 유닛 렌더 → $SERVICE_UNIT"
    render_unit_paths "$HERE/app.service.template" > "$SERVICE_UNIT"
    chmod 644 "$SERVICE_UNIT"
    systemctl daemon-reload
}

# ── 해석 워커 묶음(systemd slice, ADR 0012) ──────────────────────────────────────────
# 워커 전부가 **한 칸의 CPU · 메모리를 나눠 쓴다** — 해석이 몰려도 앱 · DB · MCP 몫이 남는다. 상한이
# 없던 때 운영 서버의 메모리가 바닥나 서버째 멈췄다(2026-10-23). 메모리를 넘으면 운영체제가 **그
# 묶음 안의** 가장 큰 솔버 하나를 끊고(그 작업은 「메모리 부족」 으로 실패한다) 서버는 산다. 스왑은
# 못 쓰게 한다 — 스왑으로 버티는 동안 서버 전체가 느려져 멈춘 것과 같다.
#
# 상한은 **그 서버를 재서** 정한다 — 앱 · DB · 운영체제 몫으로 코어 max(2, 1/8) · 메모리 max(4 GB, 1/5)
# 를 남긴다. 사람이 정하려면 `sudo WORKER_CPU_PERCENT=1200 WORKER_MEMORY_MAX=40G ./deploy.sh update`
# (기억한다). 시험은 HOST_CPUS · HOST_MEM_MB 로 서버 크기를 준다.
WORKER_SLICE="${APP_SLUG}-workers.slice"
#: 한 해석이 쓰는 코어(CalculiX OMP_NUM_THREADS · Ansys SOLVER_PROCESSES 기본)와 큰 해석 하나가 쓸
#: 메모리(MB) — 권장 워커 수를 셀 때만 쓴다(상한은 묶음이 지킨다).
WORKER_JOB_CPUS=2
WORKER_JOB_MEM_MB=4096

worker_limits() {  # → HOST_CPUS HOST_MEM_MB KEEP_MEM_MB SLICE_CPU_PERCENT SLICE_MEM_MB SLICE_MEMORY_MAX
    HOST_CPUS="${HOST_CPUS:-$(nproc 2>/dev/null || echo 2)}"
    HOST_MEM_MB="${HOST_MEM_MB:-$(awk '/^MemTotal:/{print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 4096)}"
    local keep_cpu=$(( HOST_CPUS / 8 )); (( keep_cpu < 2 )) && keep_cpu=2
    local cpus=$(( HOST_CPUS - keep_cpu )); (( cpus < 1 )) && cpus=1
    SLICE_CPU_PERCENT="${WORKER_CPU_PERCENT:-$(( cpus * 100 ))}"
    KEEP_MEM_MB=$(( HOST_MEM_MB / 5 )); (( KEEP_MEM_MB < 4096 )) && KEEP_MEM_MB=4096
    SLICE_MEM_MB=$(( HOST_MEM_MB - KEEP_MEM_MB )); (( SLICE_MEM_MB < 1024 )) && SLICE_MEM_MB=1024
    SLICE_MEMORY_MAX="${WORKER_MEMORY_MAX:-${SLICE_MEM_MB}M}"
    if [[ -n "$WORKER_MEMORY_MAX" ]]; then  # 사람이 준 값으로 권장 수도 센다(G · M)
        case "${WORKER_MEMORY_MAX^^}" in
            *G) SLICE_MEM_MB=$(( ${WORKER_MEMORY_MAX%[gG]} * 1024 )) ;;
            *M) SLICE_MEM_MB=${WORKER_MEMORY_MAX%[mM]} ;;
        esac
    fi
}

# 데이터 작업 워커의 칸 — **해석 묶음 밖, 앱 · DB · 운영체제 몫 안에서** 코어 하나 · 그 몫의 1/4 메모리(최소 1G).
# 작업을 하나씩 도는 파이썬 하나라 코어 하나면 되고, 지식 그래프 지도 · 큰 일괄 입력이 몫을 다 먹지 않게
# 메모리를 막는다. 사람이 정하려면 `sudo DATAWORKER_MEMORY_MAX=3G ./deploy.sh update`(기억한다).
dataworker_limits() {  # → DATAWORKER_CPU_QUOTA DATAWORKER_MEMORY_LIMIT
    worker_limits
    DATAWORKER_CPU_QUOTA="${DATAWORKER_CPU_PERCENT:-100}"
    local mem=$(( KEEP_MEM_MB / 4 )); (( mem < 1024 )) && mem=1024
    DATAWORKER_MEMORY_LIMIT="${DATAWORKER_MEMORY_MAX:-${mem}M}"
}

worker_slice_text() {
    worker_limits
    cat <<EOF
# $APP_NAME ($APP_SLUG) 해석 워커 묶음 — deploy.sh 가 이 서버(코어 $HOST_CPUS · 메모리 ${HOST_MEM_MB}M)를 재서 썼다.
# 워커 전부가 이 칸을 나눠 쓴다. 넘으면 이 묶음 안의 가장 큰 솔버가 끊긴다(「메모리 부족」). ADR 0012.
[Unit]
Description=$APP_NAME 해석 워커 묶음 (CPU · 메모리 상한)
Before=slices.target

[Slice]
CPUQuota=${SLICE_CPU_PERCENT}%
CPUWeight=20
IOWeight=20
MemoryMax=$SLICE_MEMORY_MAX
MemorySwapMax=0
EOF
}

# 그 워커의 `worker-<N>.env` 에 적힌 값(같은 이름이 여럿이면 마지막 줄) — 없으면 빈 값. 따옴표 ·
# 빈칸 · CR(Windows 에서 쓴 파일)은 뺀다.
worker_env_get() {  # $1 = 워커 번호, $2 = 이름
    local file="$INSTALL_DIR/worker-$1.env"
    [[ -f "$file" ]] || return 0
    sed -n "s|^[[:space:]]*$2[[:space:]]*=||p" "$file" | tail -n1 | tr -d "\r\"' \t"
}

# **STE 전용 워커 수**(ADR 0020) — `worker-<N>.env` 에 `SIMULATION_PLACES=ste` 만 적힌 워커. STE 작업은
# 솔브 동안 STE 잡을 기다리기만 해서 이 서버의 코어 · 메모리를 거의 안 쓴다(메시 · 추출만 여기서 한다).
# 비었거나 `local` 이 섞이면 이 서버에서 푸는 워커다.
ste_only_workers() {
    local i n=0 places one only
    local -a parts
    for (( i = 1; i <= WORKER_COUNT; i++ )); do
        places="$(worker_env_get "$i" SIMULATION_PLACES)"
        [[ -n "$places" ]] || continue
        only=1
        IFS=',' read -ra parts <<< "$places"
        for one in "${parts[@]}"; do
            [[ -z "$one" || "$one" == ste ]] || only=0
        done
        (( only )) && n=$(( n + 1 ))
    done
    echo "$n"
}

# 권장 워커 수 — 코어로도 메모리로도 넘지 않게. 넘게 띄워도 묶음이 지키지만, 그때는 해석끼리
# 서로 느려지거나(코어) 큰 해석이 끊긴다(메모리). 말만 하고 막지 않는다. **STE 전용 워커는 세지
# 않는다** — 대부분 STE 를 기다리기만 한다(ADR 0020).
worker_advice() {
    worker_limits
    local by_cpu=$(( SLICE_CPU_PERCENT / 100 / WORKER_JOB_CPUS )); (( by_cpu < 1 )) && by_cpu=1
    local by_mem=$(( SLICE_MEM_MB / WORKER_JOB_MEM_MB )); (( by_mem < 1 )) && by_mem=1
    local advised=$(( by_cpu < by_mem ? by_cpu : by_mem ))
    local light heavy
    light="$(ste_only_workers)"
    heavy=$(( WORKER_COUNT - light ))
    info "워커 묶음 상한: CPU ${SLICE_CPU_PERCENT}% · 메모리 $SLICE_MEMORY_MAX (이 서버 코어 $HOST_CPUS · 메모리 $(( HOST_MEM_MB / 1024 ))G) — 권장 워커 수 $advised 개 이하"
    if (( light > 0 )); then
        info "STE 전용 워커 $light 개(worker-N.env 의 SIMULATION_PLACES=ste)는 권장 수에 세지 않습니다 — 솔브 동안 STE 를 기다리기만 합니다. 이 서버에서 푸는 워커는 $heavy 개입니다."
    fi
    if (( heavy > advised )); then
        if (( light > 0 )); then
            warn "이 서버에서 푸는 워커 $heavy 개는 이 서버에 많습니다 — 한 해석이 코어 ${WORKER_JOB_CPUS}개 · 메모리 $(( WORKER_JOB_MEM_MB / 1024 ))G 남짓을 쓰면 해석끼리 느려지거나 큰 해석이 「메모리 부족」 으로 끊깁니다. WORKER_COUNT 를 줄이면 번호가 큰 워커부터 내려가니, worker-N.env 를 다시 나눠 STE 전용 워커를 뒤 번호에 둔 뒤 줄이세요."
        else
            warn "워커 $WORKER_COUNT 개는 이 서버에 많습니다 — 한 해석이 코어 ${WORKER_JOB_CPUS}개 · 메모리 $(( WORKER_JOB_MEM_MB / 1024 ))G 남짓을 쓰면 해석끼리 느려지거나 큰 해석이 「메모리 부족」 으로 끊깁니다."
        fi
        echo "    sudo APP_SLUG=$APP_SLUG WORKER_COUNT=$(( advised + light )) ./deploy.sh update"
    fi
}

# ── 해석 작업 워커 — 앱과 같은 이미지로 `python -m app.worker`. 없으면 작업이 queued 에 쌓인다. ──
setup_worker() {
    [[ -f "$HERE/worker.service.template" ]] \
        || { warn "worker.service.template 없음 — 워커 유닛 건너뜀"; return 0; }
    info "해석 작업 워커 유닛 렌더 → $WORKER_SERVICE_UNIT (인스턴스 $WORKER_COUNT 개)"
    render_unit_paths "$HERE/worker.service.template" > "$WORKER_SERVICE_UNIT"
    chmod 644 "$WORKER_SERVICE_UNIT"
    worker_slice_text > "/etc/systemd/system/$WORKER_SLICE"
    chmod 644 "/etc/systemd/system/$WORKER_SLICE"
    systemctl daemon-reload
    worker_advice

    # **줄인 수만큼 내린다.** 전에 4개를 띄운 서버에서 WORKER_COUNT=2 로 다시 깔면, 안 내린
    # 둘이 옛 이미지로 계속 돈다 — 그리고 그 사실은 아무 데도 안 적힌다.
    local running
    running="$(systemctl list-units --plain --no-legend "${WORKER_SERVICE_NAME}@*.service" 2>/dev/null | awk '{print $1}')"
    local unit index
    for unit in $running; do
        index="${unit#"${WORKER_SERVICE_NAME}@"}"; index="${index%.service}"
        if [[ "$index" =~ ^[0-9]+$ ]] && (( index > WORKER_COUNT )); then
            systemctl disable --now "$unit" >/dev/null 2>&1 || true
        fi
    done

    local i
    for (( i = 1; i <= WORKER_COUNT; i++ )); do
        systemctl enable "${WORKER_SERVICE_NAME}@${i}" >/dev/null 2>&1 || true
        systemctl restart "${WORKER_SERVICE_NAME}@${i}" || warn "워커 ${i} 기동 실패"
    done
    check_workers
}

# **떠 있는지 잠시 뒤에 본다.** Type=simple 이라 restart 는 프로세스가 시작만 하면 성공이다 —
# 곧바로 죽어 10초마다 다시 뜨는 워커도 설치는 「완료」 로 찍혔다(v0.5.0 첫 운영 설치). 죽은
# 워커는 「activating (auto-restart)」 에 머무므로 is-active 가 아니다.
check_workers() {
    local i bad=0
    sleep "${WORKER_SETTLE_SECONDS:-6}"
    for (( i = 1; i <= WORKER_COUNT; i++ )); do
        systemctl is-active --quiet "${WORKER_SERVICE_NAME}@${i}" && continue
        bad=1
        warn "워커 ${i} 이 떠 있지 않습니다 — 죽고 다시 뜨기를 되풀이하는 중일 수 있습니다. 마지막 기록:"
        journalctl -u "${WORKER_SERVICE_NAME}@${i}" -n 15 --no-pager >&2 || true
    done
    [[ $bad -eq 0 ]] && info "해석 작업 워커 $WORKER_COUNT 개가 떠 있습니다"
    return 0
}

# ── 데이터 작업 워커 — 같은 SIF 재사용. 없으면 일괄 입력 · 내보내기 · 구독이 「대기」 에 머문다. ──
setup_dataworker() {
    [[ -f "$HERE/dataworker.service.template" ]] \
        || err "dataworker.service.template 없음 — 번들이 깨졌습니다"
    local had_unit=0
    [[ -f "$DATAWORKER_SERVICE_UNIT" ]] && had_unit=1
    dataworker_limits
    info "데이터 작업 워커 렌더 → $DATAWORKER_SERVICE_UNIT (CPU ${DATAWORKER_CPU_QUOTA}% · 메모리 $DATAWORKER_MEMORY_LIMIT — 해석 묶음 밖)"
    render_unit_paths "$HERE/dataworker.service.template" > "$DATAWORKER_SERVICE_UNIT"
    chmod 644 "$DATAWORKER_SERVICE_UNIT"
    systemctl daemon-reload
    # **운영자가 꺼 둔(disable) 워커는 켜지 않는다**(SP ADR 0049). update 가 다시 켜면 끈 까닭(지도 계산이
    # 서버를 버겁게 했다 등)이 그대로 되살아난다. 처음 설치(유닛이 없던 때)만 켠다.
    if (( had_unit )) && [[ "$(systemctl is-enabled "$DATAWORKER_SERVICE_NAME" 2>/dev/null || true)" == "disabled" ]]; then
        warn "데이터 작업 워커($DATAWORKER_SERVICE_NAME)는 꺼 둔 상태라 켜지 않습니다 — 다시 켜기: sudo systemctl enable --now $DATAWORKER_SERVICE_NAME"
        return 0
    fi
    systemctl enable "$DATAWORKER_SERVICE_NAME" >/dev/null 2>&1 || true
    systemctl restart "$DATAWORKER_SERVICE_NAME" \
        || warn "데이터 작업 워커 기동 실패 — 'journalctl -u $DATAWORKER_SERVICE_NAME' 확인. 일괄 입력 · 내보내기 · 구독이 「대기」 에 머뭅니다"
}

# ── 지표 타이머 — 매시간(:30) 차례가 된 지표를 작업으로 넣는다. 같은 SIF. 비치명적. ──
setup_metrics_timer() {
    [[ "$METRICS_ENABLED" == "1" ]] || { info "지표 타이머 비활성(METRICS_ENABLED=0) — 건너뜀"; return 0; }
    [[ -f "$HERE/metrics.service.template" && -f "$HERE/metrics.timer.template" ]] \
        || { warn "metrics.*.template 없음 — 지표 타이머 건너뜀"; return 0; }
    info "지표 타이머 렌더 → $METRICS_TIMER_UNIT"
    render_unit_paths "$HERE/metrics.service.template" > "$METRICS_SERVICE_UNIT"
    sed -e "s|@@APP_NAME@@|$APP_NAME|g" "$HERE/metrics.timer.template" > "$METRICS_TIMER_UNIT"
    chmod 644 "$METRICS_SERVICE_UNIT" "$METRICS_TIMER_UNIT"
    systemctl daemon-reload
    systemctl enable --now "${METRICS_SERVICE_NAME}.timer" >/dev/null 2>&1 \
        || warn "지표 타이머 기동 실패 — 'systemctl status ${METRICS_SERVICE_NAME}.timer' 확인"
    info "지표 타이머: 매시간 차례가 된 지표를 다시 셉니다 — 「매일 밤」 은 2시대 (journalctl -u $METRICS_SERVICE_NAME)"
}

# ── MCP 서버 (선택) — 별도 venv + systemd. 실패는 전부 비치명적(백엔드 배포 무관). ──
mcp_unit_text() {
    sed -e "s|@@USER@@|$OPERATOR|g" \
        -e "s|@@INSTALL_DIR@@|$INSTALL_DIR|g" \
        -e "s|@@APP_NAME@@|$APP_NAME|g" \
        -e "s|@@APP_SLUG@@|$APP_SLUG|g" \
        -e "s|@@API_BASE@@|$MCP_API_BASE|g" \
        -e "s|@@MCP_HOST@@|$MCP_HOST|g" \
        -e "s|@@MCP_PORT@@|$MCP_PORT|g" \
        -e "s|@@MCP_ALLOWED_HOSTS@@|$MCP_ALLOWED_HOSTS|g" \
        -e "s|@@MCP_ALLOWED_ORIGINS@@|$MCP_ALLOWED_ORIGINS|g" \
        -e "s|@@APP_SLUG@@|$APP_SLUG|g" \
        "$HERE/mcp.service.template"
}

render_mcp_service_unit() {
    [[ -f "$HERE/mcp.service.template" ]] \
        || { warn "mcp.service.template 없음 — MCP 유닛 건너뜀"; return 1; }
    info "MCP systemd 유닛 렌더 → $MCP_SERVICE_UNIT"
    mcp_unit_text > "$MCP_SERVICE_UNIT"
    chmod 644 "$MCP_SERVICE_UNIT"
    systemctl daemon-reload
}

setup_mcp() {
    [[ "$MCP_ENABLED" == "1" ]] || { info "MCP 비활성(MCP_ENABLED=0) — 건너뜀"; return 0; }
    [[ -d "$HERE/mcp_server" ]] || { warn "번들에 mcp_server/ 없음 — MCP 건너뜀"; return 0; }

    info "MCP 서버 설치 (별도 venv + systemd)"
    local md="$INSTALL_DIR/mcp_server"

    # 1) 소스 배치
    as_op mkdir -p "$md"
    install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/mcp_server/server.py" "$md/server.py"
    # 사용 가이드 — get_guide 가 읽는 본문. server.py 옆 guide/ 에 있어야 한다.
    # 이게 빠지면 get_guide 가 "가이드를 읽을 수 없습니다" 를 돌려주고, AI 는
    # 도구 설명만으로 일하게 된다(치명적이진 않지만 품질이 떨어진다).
    if [[ -d "$HERE/mcp_server/guide" ]]; then
        as_op mkdir -p "$md/guide"
        as_op cp -r "$HERE/mcp_server/guide/." "$md/guide/"
    fi
    # 결과 화면(MCP Apps 패널) — server.py 옆 panels/ 에 있어야 ui://<slug>/<화면> 이 화면을 낸다. 빠지면
    # HWAX 챗 · Claude 의 결과 아래에 「화면이 이 설치에 없습니다」 가 뜬다(도구 결과 숫자는 그대로).
    # 통째로 갈아 끼운다 — 없어진 화면이 옛 판으로 남지 않게. 서버는 부를 때마다 읽어 다시 띄울 일이 없다.
    if [[ -d "$HERE/mcp_server/panels" ]]; then
        as_op rm -rf "$md/panels"
        as_op mkdir -p "$md/panels"
        as_op cp -r "$HERE/mcp_server/panels/." "$md/panels/"
    fi
    install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/mcp_server/requirements.txt" "$md/requirements.txt"
    [[ -f "$HERE/mcp_server/README.md" ]] \
        && install -o "$OPERATOR" -g "$OPERATOR" -m 644 "$HERE/mcp_server/README.md" "$md/README.md" || true

    # 2) venv 없으면 생성
    if [[ ! -x "$md/venv/bin/python" ]]; then
        info "MCP venv 생성: $md/venv"
        if ! as_op python3 -m venv "$md/venv"; then
            warn "python3 -m venv 실패('python3-venv' 설치 필요?) — MCP 미설치(백엔드 영향 없음)"; return 0
        fi
    fi

    # 3) 의존성 설치 — 동봉 휠 우선(오프라인), 없으면 온라인 시도
    local pip="$md/venv/bin/pip"
    if [[ -d "$HERE/mcp_server/wheels" ]]; then
        as_op rm -rf "$md/wheels"
        as_op cp -r "$HERE/mcp_server/wheels" "$md/wheels"   # 재실행 안전(중첩 방지)
        info "MCP 의존성 설치 (오프라인 휠)"
        if ! as_op "$pip" install -q --no-index --find-links "$md/wheels" -r "$md/requirements.txt"; then
            warn "오프라인 휠 설치 실패 — MCP 미설치. 수동: cd $md && ./venv/bin/pip install --no-index --find-links wheels -r requirements.txt"; return 0
        fi
    else
        info "MCP 의존성 설치 (온라인 pip — 휠 미동봉)"
        if ! as_op "$pip" install -q -r "$md/requirements.txt"; then
            warn "pip 설치 실패(폐쇄망?). 백엔드 배포는 정상. 수동 설치 후 'systemctl restart $MCP_SERVICE_NAME'"; return 0
        fi
    fi

    # 4) 유닛 렌더 + 기동
    if [[ $MCP_HOST_OPENED -eq 1 ]]; then
        info "MCP 를 밖에서도 받게 엽니다(0.0.0.0:$MCP_PORT) — 전에는 기본이 127.0.0.1(이 서버 안만)이었습니다."
        echo "    이 서버 안에서만 쓰려면: sudo APP_SLUG=$APP_SLUG MCP_HOST=127.0.0.1 ./deploy.sh update"
    fi
    render_mcp_service_unit || return 0
    systemctl enable "$MCP_SERVICE_NAME" >/dev/null 2>&1 || true
    systemctl restart "$MCP_SERVICE_NAME" \
        || warn "MCP 서비스 기동 실패 — 'journalctl -u $MCP_SERVICE_NAME' 확인"
    info "MCP 서버: http://$MCP_HOST:$MCP_PORT/mcp  → 백엔드 $MCP_API_BASE"
}

# ── 동기화 타이머 — 같은 SIF 재사용, 별도 venv 없음. 비치명적. ──
setup_sync_timer() {
    [[ "$SYNC_ENABLED" == "1" ]] || { info "동기화 타이머 비활성(SYNC_ENABLED=0) — 건너뜀"; return 0; }
    [[ -f "$HERE/sync.service.template" && -f "$HERE/sync.timer.template" ]] \
        || { warn "sync.*.template 없음 — 동기화 타이머 건너뜀"; return 0; }
    info "동기화 타이머 렌더 → $SYNC_TIMER_UNIT"
    render_unit_paths "$HERE/sync.service.template" > "$SYNC_SERVICE_UNIT"
    sed -e "s|@@APP_NAME@@|$APP_NAME|g" "$HERE/sync.timer.template" > "$SYNC_TIMER_UNIT"
    chmod 644 "$SYNC_SERVICE_UNIT" "$SYNC_TIMER_UNIT"
    systemctl daemon-reload
    systemctl enable --now "${SYNC_SERVICE_NAME}.timer" >/dev/null 2>&1 \
        || warn "동기화 타이머 기동 실패 — 'systemctl status ${SYNC_SERVICE_NAME}.timer' 확인"
    info "동기화 타이머: 5분마다 차례가 된 코어 구독 · 데이터 소스를 작업으로 넣습니다 (journalctl -u $SYNC_SERVICE_NAME — 돌리는 것은 $DATAWORKER_SERVICE_NAME)"
}

# ── 백업 타이머 — 백업 폴더를 알 때만. 이중화면 두 서버 모두 걸리고, backup.sh 가 「오늘
# 것이 이미 있으면」 건너뛴다(한 대가 죽어도 다른 대가 받는다). ──
BACKUP_SERVICE_NAME="${APP_SLUG}-backup"
BACKUP_SERVICE_UNIT="/etc/systemd/system/${BACKUP_SERVICE_NAME}.service"
BACKUP_TIMER_UNIT="/etc/systemd/system/${BACKUP_SERVICE_NAME}.timer"
setup_backup_timer() {
    [[ -n "$BACKUP_HOST_DIR" ]] || return 0
    [[ -f "$HERE/backup.service.template" && -f "$HERE/backup.timer.template" ]] \
        || { warn "backup.*.template 없음 — 백업 타이머 건너뜀"; return 0; }
    install -o "$OPERATOR" -g "$OPERATOR" -m 755 "$HERE/backup.sh" "$INSTALL_DIR/backup.sh"
    install -o "$OPERATOR" -g "$OPERATOR" -m 755 "$HERE/restore.sh" "$INSTALL_DIR/restore.sh"
    # 두 서버가 같은 시각에 같은 덤프를 받지 않게 — 대기(backup) 서버는 30분 뒤.
    local at="03:00"; [[ "$HA_ROLE" == "backup" ]] && at="03:30"
    info "백업 타이머 렌더 → $BACKUP_TIMER_UNIT (매일 $at → $BACKUP_HOST_DIR)"
    render_unit_paths "$HERE/backup.service.template" > "$BACKUP_SERVICE_UNIT"
    sed -e "s|@@APP_NAME@@|$APP_NAME|g" -e "s|@@AT@@|$at|g" "$HERE/backup.timer.template" > "$BACKUP_TIMER_UNIT"
    chmod 644 "$BACKUP_SERVICE_UNIT" "$BACKUP_TIMER_UNIT"
    systemctl daemon-reload
    systemctl enable --now "${BACKUP_SERVICE_NAME}.timer" >/dev/null 2>&1 \
        || warn "백업 타이머 기동 실패 — 'systemctl status ${BACKUP_SERVICE_NAME}.timer' 확인"
}

health_check() {
    # 기동 직후에는 아직 안 뜬다. 몇 초 기다려 준다.
    # **준비됨(/api/health/ready)을 본다**(SP ADR 0077) — 살아 있음(/api/health)은 DB 가 끊겼거나
    # 마이그레이션이 덜 올라가도 200 이라, 여기가 「응답함」 이라 말하고 사람은 화면의 500 으로 먼저
    # 알았다. 503 이면 본문(무엇이 아닌지)을 보인다. 준비됨이 없는 옛 판(되돌린 SIF — 404)이면
    # 살아 있음으로 본다.
    # $1 = 몇 번 물을까(대략 초, 기본 10) — update 는 되돌리기를 걸고 더 오래 기다린다.
    local base="http://127.0.0.1:$APP_PORT/api/health" got code body last="" tries="${1:-10}"
    for _ in $(seq 1 "$tries"); do
        got="$(curl -sS --max-time 4 -w $'\n%{http_code}' "$base/ready" 2>/dev/null)" || got=""
        code="${got##*$'\n'}"
        body="${got%$'\n'*}"
        case "$code" in
            200) echo "$body"; return 0 ;;
            404) if curl -fsS --max-time 2 "$base" 2>/dev/null; then echo; return 0; fi ;;
            503) last="$body" ;;
        esac
        sleep 1
    done
    if [[ -n "$last" ]]; then
        warn "앱은 응답하지만 준비되지 않았습니다(503): $last"
    else
        warn "$base/ready 가 응답하지 않습니다 — journalctl -u $SERVICE_NAME -n 50"
    fi
    return 1
}

# ───────────────────────── 명령 ─────────────────────────
cmd_prepare() {
    info "OS 패키지 설치 (postgresql-$PG_VERSION, python3-venv$( [[ -n "$HA_ROLE" ]] && echo ', keepalived' )$( [[ "$LB_MODE" == "local" ]] && echo ', nginx' ))"
    # python3-venv: MCP 서버가 별도 venv 로 돈다. 없으면 install 때 MCP 만 조용히
    # 건너뛰어지고, 그 사실은 Claude 를 붙이는 날에야 드러난다.
    # apptainer 는 여기 없다 — 기본 저장소에 없어서, 맨 끝 `ensure_apptainer` 가 따로 깐다.
    # **PostgreSQL 은 버전을 박아 깐다.** 두 서버의 버전이 다르면 복제가 안 된다 — 「postgresql」
    # 메타패키지는 OS 가 주는 것을 깔아 서버마다 달라질 수 있다.
    # keepalived 는 DB VIP 를 나중에 받아도 바로 켤 수 있게 이중화면 늘 깐다. nginx 는 우리가 LB 일 때만.
    local ha_pkgs=(); [[ -n "$HA_ROLE" ]] && ha_pkgs=(keepalived)
    [[ "$LB_MODE" == "local" ]] && ha_pkgs+=(nginx openssl)
    apt-get update
    apt-get install -y --no-install-recommends \
        "postgresql-$PG_VERSION" "postgresql-client-$PG_VERSION" postgresql-contrib \
        ca-certificates curl python3 python3-venv rsync ${ha_pkgs[@]+"${ha_pkgs[@]}"}

    info "postgresql 기동"
    systemctl enable postgresql
    systemctl start postgresql || warn "postgresql 이 뜨지 않았습니다 — 대기 서버라면 db-standby 뒤에 뜹니다"

    ensure_dirs

    if pg_in_recovery; then
        info "이 서버의 DB 는 대기(복제본) — 역할 · 데이터베이스는 주에서 만든 것이 넘어온다. 건너뜁니다."
        ensure_vector_package "$PG_VERSION" || true
        ensure_apptainer
        cat <<MSG

[OK] 대기 서버 준비 완료.  ($APP_NAME · 주 $PEER_IP)
  다음: sudo ./deploy.sh install
MSG
        return 0
    fi

    info "DB 역할 확인: $DB_USER"
    if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='$DB_USER'" | grep -q 1; then
        # 비밀번호는 .env 를 만들 때 돌린다 — 여기 값은 어디에도 안 쓰인다.
        sudo -u postgres psql -c "CREATE USER \"$DB_USER\" WITH PASSWORD 'placeholder-rotated-on-env-creation';"
        info "DB 역할 생성: $DB_USER"
    else
        info "DB 역할이 이미 있습니다: $DB_USER"
    fi

    info "데이터베이스 확인: $DB_NAME"
    if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" | grep -q 1; then
        sudo -u postgres psql -c "CREATE DATABASE \"$DB_NAME\" OWNER \"$DB_USER\" ENCODING 'UTF8';"
        info "데이터베이스 생성: $DB_NAME"
    else
        info "데이터베이스가 이미 있습니다: $DB_NAME"
    fi
    grant_temp_limit

    ensure_vector || warn "pgvector 를 갖추지 못했습니다 — install · update 가 마이그레이션 앞에서 다시 갖추고, 그때도 못 갖추면 멈춥니다. 고친 뒤: sudo ./deploy.sh pgvector"

    # **맨 끝에 둔다.** PPA 에 닿지 않는 서버에서 여기서 멈춰도 DB·폴더는 이미 서 있고,
    # apptainer 만 따로 깐 뒤 prepare 를 다시 돌리면 된다(앞 단계는 멱등하다).
    ensure_apptainer

    cat <<MSG

[OK] 서버 준비 완료.  ($APP_NAME · DB $DB_NAME · 포트 $APP_PORT$( [[ -n "$HA_ROLE" ]] && echo " · 이중화 $HA_ROLE" ))
  다음: sudo ./deploy.sh install$( [[ "$HA_ROLE" == "master" ]] && printf '\n  이중화: sudo ./deploy.sh db-primary   (그 뒤 상대 서버에서 prepare → db-standby → install)' )
MSG
}

cmd_install() {
    [[ -f "$HERE/app.sif" ]] || err "app.sif 가 없습니다 — 릴리스 번들을 풀고 그 안에서 실행하세요"
    info "$APP_NAME ($APP_SLUG) $VERSION — 계정 $OPERATOR · 설치 경로 $INSTALL_DIR · 포트 $APP_PORT · 확장 ${EXTENSIONS:-없음}"

    ensure_dirs
    generate_env_if_missing
    sync_env_identity
    sync_env_public_path
    sync_env_portal
    sync_env_paths
    place_sif
    require_vector
    run_migrations
    run_seed
    run_notices
    render_service_unit

    systemctl enable "$SERVICE_NAME"
    systemctl restart "$SERVICE_NAME"
    health_check || true

    setup_worker || warn "해석 작업 워커 설정 건너뜀(비치명적)"
    setup_dataworker
    setup_mcp || warn "MCP 설정 건너뜀(비치명적)"
    setup_sync_timer || warn "동기화 타이머 건너뜀(비치명적)"
    setup_metrics_timer || warn "지표 타이머 건너뜀(비치명적)"
    setup_backup_timer || warn "백업 타이머 건너뜀(비치명적)"
    setup_lb
    check_doe_dir

    # 번들에 mcp_server/ 가 없으면 위에서 「건너뜀」 이었다 — 없는 서비스를 안내하지 않는다.
    local mcp_line=""
    [[ -f "$MCP_SERVICE_UNIT" ]] && mcp_line=$'\n'"  MCP    : sudo systemctl status $MCP_SERVICE_NAME   (Claude 연동, 선택)"
    cat <<MSG

[OK] 설치 완료.
  로그   : sudo journalctl -u $SERVICE_NAME -f
  접속   : $( [[ -n "$HA_ROLE" ]] && echo "https://$PUBLIC_HOST/$APP_SLUG/  (직접: http://$SELF_IP:$APP_PORT/)" || echo "http://<서버주소>:$APP_PORT/" )
  자료   : 첨부 $FILESTORE_HOST_DIR · 설정 $ENV_FILE · 로그 $LOG_HOST_DIR$( [[ -n "$BACKUP_HOST_DIR" ]] && echo " · 백업 $BACKUP_HOST_DIR" )
  워커   : sudo systemctl status ${WORKER_SERVICE_NAME}@1   (해석 작업 $WORKER_COUNT 개)
           sudo systemctl status $DATAWORKER_SERVICE_NAME   (일괄 입력 · 내보내기 · 구독)
  CAD    : $( [[ -n "$DOE_ROOT_HOST_DIR" ]] && echo "$DOE_ROOT_HOST_DIR → $DOE_ROOT_IN_CONTAINER (읽기 전용)" || echo "안 걸림 — DOE_ROOT_HOST_DIR 를 한 번 주면 「CAD 폴더에서 선택」 이 열립니다" )
  Ansys  : $( [[ -n "$ANSYS_HOST_DIR" ]] && echo "$ANSYS_HOST_DIR → /ansys_inc (v$ANSYS_VERSION)" || echo "안 걸림 — 리눅스 Ansys 를 쓰면 ANSYS_HOST_DIR 를 한 번 줍니다" )
  기억   : $INSTANCES_DIR/$APP_SLUG.conf — 다음 update 는 위 경로를 다시 안 줘도 됩니다$mcp_line

  위에 찍힌 관리자 임시 비밀번호는 **다시 표시되지 않습니다.**
  첫 로그인에서 변경이 강제됩니다.
MSG
}

cmd_update() {
    [[ -f "$HERE/app.sif" ]]     || err "app.sif 가 $HERE 에 없습니다"
    [[ -f "$ENV_FILE" ]] || err "$ENV_FILE 가 없습니다 — 먼저 install 하세요"
    info "$APP_NAME ($APP_SLUG) $VERSION — 포트 $APP_PORT · 확장 ${EXTENSIONS:-없음}"
    ensure_dirs
    sync_env_identity
    sync_env_public_path
    sync_env_portal
    sync_env_paths

    # **내리기 전에** — 못 갖추면 여기서 멈춘다(옛 판이 그대로 돈다). 0015 의 뜻 칸 표가 확장을 쓴다.
    require_vector
    # **내리기 전에** — 새 판이 뜨지 않을 비밀(기본값 · 자리표)이면 여기서 멈춘다(서비스는 그대로).
    update_check_secrets
    # **내리기 전에** — 판이 내려가지 않나 · 새 SIF 를 옆에 놓고 · 그 이미지가 지금 DB 를 아나 · 이번 마이그레이션
    # (지우는 것이 있으면 백업할지 묻기). 여기서 멈추면 서비스는 그대로 돈다(위의 「update 의 안전장치」).
    update_preflight
    # 여기부터 끝나는 모든 길에서 멈춘 타이머를 되살리고, 서비스를 내린 뒤면 되돌린다(update_on_exit).
    update_arm_exit
    # **내리기 전에** — 타이머를 멈추고 도는 주기 일(백업의 pg_dump 등)이 끝나기를 기다린다(위의 4).
    update_pause_timers
    update_wait_jobs
    # **내리기 전에** — 지우는 마이그레이션이면 옛 판이 도는 동안 백업 한 번(위의 3), 도는 해석은 사람이 고른다(위의 5).
    update_backup_now
    update_running_solves

    # 여기부터 준비됨을 볼 때까지 실패하면(끊겨도) 직전 SIF 로 되돌리고 다시 켠다 — **내리기 전에** 세운다.
    UPDATE_DOWN=1
    info "$SERVICE_NAME 중지"
    systemctl stop "$SERVICE_NAME" || true
    # 워커도 함께 — 옛 코드가 새 마이그레이션 위에서 작업을 집거나 끝내면 안 된다. 데이터 작업 워커는 하던
    # 작업을 끝내고 멈추고(TimeoutStopSec), 해석 워커는 도는 해석을 다시 대기로 돌리고 멈춘다(위의 5).
    # 처음 올리는 판이면 데이터 작업 워커 유닛이 없다.
    systemctl stop "$DATAWORKER_SERVICE_NAME" 2>/dev/null || true
    stop_solve_workers

    # **직전 이미지를 남긴다.** 롤백은 이 파일을 되돌리는 것뿐이다. 새 SIF 는 이미 옆에 있어 옮기기만
    # 한다 — 서비스가 내려가 있는 동안 1~3GB 를 복사하지 않는다.
    swap_sif
    run_migrations
    UPDATE_MIGRATED=1
    run_notices
    # 앱이 뜨기 전에 — 앱은 기동 뒤 처음 읽을 때 한 번 걸어 보고 그 답을 기억한다.
    grant_temp_limit
    # 템플릿(경로·하드닝)이 바뀌었을 수 있으므로 다시 렌더한다.
    render_service_unit

    systemctl start "$SERVICE_NAME"
    # **준비됨이 설 때까지 되돌리기를 쥔다**(위의 6) — 기동하다 죽거나 503 이면 직전 판으로 되돌리고 0 이 아닌
    # 값으로 끝난다. 기다리는 시간은 UPDATE_READY_SECONDS(기본 120 — 큰 설치는 처음 기동이 느리다).
    info "준비됨(/api/health/ready)을 기다립니다 — 최대 약 ${UPDATE_READY_SECONDS:-120}초"
    health_check "${UPDATE_READY_SECONDS:-120}" \
        || err "새 판($VERSION)이 준비되지 않았습니다 — 직전 판으로 되돌립니다. 원인: journalctl -u $SERVICE_NAME -n 80"
    # 되돌리기는 여기까지 — 덫은 끝까지 둔다(뒤의 setup_* 가 실패해도 · 끊겨도 타이머는 되살린다).
    UPDATE_DOWN=0

    # 워커 · MCP 도 함께 갱신(유닛 재렌더 + 재기동). **워커를 빠뜨리면 API 는 새 코드, 워커는 옛 이미지로
    # 돈다** — 같은 SIF 를 쓰므로 다시 띄우기만 하면 맞는다.
    setup_worker || warn "해석 작업 워커 설정 건너뜀(비치명적)"
    setup_dataworker
    setup_mcp || warn "MCP 설정 건너뜀(비치명적)"
    setup_sync_timer || warn "동기화 타이머 건너뜀(비치명적)"
    setup_metrics_timer || warn "지표 타이머 건너뜀(비치명적)"
    setup_backup_timer || warn "백업 타이머 건너뜀(비치명적)"
    setup_lb
    check_doe_dir
    # 위의 setup_* 가 다시 건 것 말고도 — update 가 멈춘 타이머를 되살린다(끈 것은 그대로).
    update_resume_timers

    cat <<MSG

[OK] 갱신 완료. ($VERSION)

  **파일만 되돌아간다 — 마이그레이션은 취소되지 않는다.**
  롤백:
    sudo systemctl stop $SERVICE_NAME $DATAWORKER_SERVICE_NAME '${WORKER_SERVICE_NAME}@*'
    sudo mv $INSTALL_DIR/app.sif.prev $INSTALL_DIR/app.sif
    sudo systemctl start $SERVICE_NAME $DATAWORKER_SERVICE_NAME
    sudo systemctl start $(for (( i = 1; i <= WORKER_COUNT; i++ )); do printf '%s@%s ' "$WORKER_SERVICE_NAME" "$i"; done)
MSG
}

cmd_reset() {
    cat <<MSG

  ⚠ 초기화 — 다음이 **전부 사라집니다**:
      DB       : $DB_NAME 을 지우고 빈 상태로 다시 만듭니다
      첨부     : $FILESTORE_HOST_DIR/* 를 지웁니다
  .env · DB 역할 · systemd 유닛은 그대로 둡니다.

MSG
    read -r -p "정말 진행하려면 '$DB_NAME' 을 그대로 입력하세요: " confirm
    [[ "$confirm" == "$DB_NAME" ]] || err "취소했습니다. 아무것도 바뀌지 않았습니다."

    pg_in_recovery && err "이 서버의 DB 는 대기입니다 — 초기화는 주 서버에서."
    systemctl stop "$SERVICE_NAME" 2>/dev/null || true
    # 붙어 있으면 DROP DATABASE 가 「다른 사용자가 접속 중」 으로 멈춘다 — 워커도 함께.
    systemctl stop "$DATAWORKER_SERVICE_NAME" 2>/dev/null || true
    systemctl stop "${WORKER_SERVICE_NAME}@*" 2>/dev/null || true
    info "데이터베이스 재생성: $DB_NAME"
    sudo -u postgres psql -v ON_ERROR_STOP=1 <<SQL
DROP DATABASE IF EXISTS "$DB_NAME";
CREATE DATABASE "$DB_NAME" OWNER "$DB_USER" ENCODING 'UTF8';
SQL
    info "첨부 삭제"
    as_op find "$FILESTORE_HOST_DIR" -mindepth 1 -delete 2>/dev/null || true

    require_vector
    run_migrations
    run_seed
    run_notices
    systemctl start "$SERVICE_NAME"
    health_check || true
    # 워커를 다시 띄운다(꺼 둔 데이터 작업 워커는 그대로).
    start_workers_again
    echo
    echo "[OK] 초기화 완료. 위에 찍힌 관리자 임시 비밀번호로 로그인하세요."
}

cmd_status() {
    echo "== $APP_NAME ($APP_SLUG) · 확장 ${EXTENSIONS:-없음} =="
    echo "  설치 경로 : $INSTALL_DIR$( [[ -n "$DATA_DIR" ]] && echo "  · 공용 $DATA_DIR" )"
    echo "  DB        : $DB_NAME @ $DB_HOST"
    echo "  포트      : $APP_PORT"
    echo "  워커      : $WORKER_COUNT 개 · Ansys $( [[ -n "$ANSYS_HOST_DIR" ]] && echo "$ANSYS_HOST_DIR (v$ANSYS_VERSION)" || echo "안 걸림" )"
    worker_limits
    echo "  워커 묶음 : CPU ${SLICE_CPU_PERCENT}% · 메모리 $SLICE_MEMORY_MAX 상한 · 지금 $(systemctl show "$WORKER_SLICE" -p MemoryCurrent --value 2>/dev/null | awk '{ if ($1 ~ /^[0-9]+$/) printf "%.1fG 사용", $1/1073741824; else print "—" }')"
    dataworker_limits
    echo "  데이터 워커: CPU ${DATAWORKER_CPU_QUOTA}% · 메모리 $DATAWORKER_MEMORY_LIMIT 상한(해석 묶음 밖) · $(systemctl is-enabled "$DATAWORKER_SERVICE_NAME" 2>/dev/null || echo 없음) · $(systemctl is-active "$DATAWORKER_SERVICE_NAME" 2>/dev/null || true)"
    [[ -f "$INSTALL_DIR/app.sif" ]] && echo "  SIF       : $(stat -c '%y' "$INSTALL_DIR/app.sif")"
    echo
    systemctl --no-pager --lines=10 status "$SERVICE_NAME" || true
    echo
    echo "== /api/health =="
    health_check || true
    if [[ -f "$MCP_SERVICE_UNIT" ]]; then
        echo
        echo "== MCP ($MCP_SERVICE_NAME · http://$MCP_HOST:$MCP_PORT/mcp) =="
        systemctl --no-pager --lines=5 status "$MCP_SERVICE_NAME" || true
    fi
    if [[ -f "$SYNC_TIMER_UNIT" ]]; then
        echo
        echo "== 동기화 타이머 ($SYNC_SERVICE_NAME.timer) =="
        systemctl --no-pager list-timers "${SYNC_SERVICE_NAME}.timer" || true
    fi
    if [[ -f "$METRICS_TIMER_UNIT" ]]; then
        echo
        echo "== 지표 타이머 ($METRICS_SERVICE_NAME.timer) =="
        systemctl --no-pager list-timers "${METRICS_SERVICE_NAME}.timer" || true
    fi
    if [[ -f "$BACKUP_TIMER_UNIT" ]]; then
        echo
        echo "== 백업 타이머 ($BACKUP_SERVICE_NAME.timer → $BACKUP_HOST_DIR) =="
        systemctl --no-pager list-timers "${BACKUP_SERVICE_NAME}.timer" || true
        [[ -f "$BACKUP_HOST_DIR/LAST_BACKUP.txt" ]] && head -n1 "$BACKUP_HOST_DIR/LAST_BACKUP.txt"
    fi
    echo
    echo "== CAD 공용 폴더 (${DOE_ROOT_HOST_DIR:-안 정함} → $DOE_ROOT_IN_CONTAINER) =="
    check_doe_dir
    echo
    ha_status
}

# ───────────────────────── setup — 물어보고 알아서 ─────────────────────────
# 운영자가 env 이름과 순서를 외우지 않게. 답한 값은 instance · ha 설정 파일에 남아 다음 배포가
# 기억한다. 주(A)는 끝에 B 로 넘길 파일(.env · 복제 비밀번호)을 handoff/ 에 모아 두고, 대기(B)는
# 그것을 A 에서 scp 로 받아 제자리에 둔다 — 사람이 파일을 손으로 옮기지 않는다.
#
# **원격 자동 설치는 `--yes`** — 묻지 않고 env 로 준 값(없으면 [ ] 의 기본값)으로 같은 순서를 밟는다.
# 역할만은 기본값을 두지 않는다(SETUP_ROLE=A|B|1) — 단독 서버가 이중화 주(A)로 깔리면 안 된다.
SETUP_YES=0
ask() {  # $1=변수 $2=질문 $3=기본값
    local answer
    if [[ $SETUP_YES -eq 1 ]]; then
        answer="${!1:-}"; printf -v "$1" '%s' "${answer:-$3}"
        echo "$2: ${!1}"   # 무엇으로 깔았는지 찍는다(화면 — setup.log 는 계획을 확정한 뒤부터 쓴다)
        return 0
    fi
    if [[ -n "$3" ]]; then read -r -p "$2 [$3]: " answer; else read -r -p "$2: " answer; fi
    printf -v "$1" '%s' "${answer:-$3}"
}
cmd_setup() {
    local plan_only=0 arg
    for arg in "$@"; do
        case "$arg" in --plan) plan_only=1 ;; --yes) SETUP_YES=1 ;; *) err "setup 이 모르는 인자: $arg (--plan · --yes)" ;; esac
    done
    [[ -t 0 || $plan_only -eq 1 || $SETUP_YES -eq 1 ]] || err "setup 은 물어보며 진행합니다 — 터미널에서 직접(원격이면 ssh -t) 실행하세요.
      원격 자동 설치는 값을 env 로 주고 --yes: sudo SETUP_ROLE=1 APP_SLUG=<slug> APP_NAME=… ./deploy.sh setup --yes"
    [[ $SETUP_YES -eq 0 || -n "${SETUP_ROLE:-}" ]] || err "--yes 에는 SETUP_ROLE=A|B|1 이 필요합니다(주 · 대기 · 단독)."
    echo
    echo "== $APP_NAME_DEFAULT 설치 안내 ($VERSION) — 물음에 답하면 나머지는 이 스크립트가 합니다. 비우면 [ ] 안의 값 =="
    echo
    local role="${SETUP_ROLE:-}"
    ask role "이 서버는 주(A) 입니까, 대기(B) 입니까? (A/B, 서버 한 대뿐이면 1)" "A"
    case "${role^^}" in A) HA_ROLE=master ;; B) HA_ROLE=backup ;; 1) HA_ROLE="" ;; *) err "A, B, 1 중 하나로 답하세요." ;; esac
    ask APP_SLUG "플랫폼 이름 — 기계용, 소문자·숫자만 (예: plmhub). 설치 뒤엔 못 바꿉니다" "${APP_SLUG:-}"
    [[ "$APP_SLUG" =~ ^[a-z][a-z0-9]{0,31}$ ]] || err "소문자·숫자 한 덩어리 32자 이내여야 합니다: $APP_SLUG"
    if [[ "$HA_ROLE" == backup ]]; then
        # 이름 · 포트 · 확장은 A 의 .env 에 이미 있다 — 다시 묻지 않고 받아온 것을 쓴다.
        APP_NAME="$(instance_conf_get "$APP_SLUG" APP_NAME)"; APP_NAME="${APP_NAME:-$APP_NAME_DEFAULT}"
        APP_PORT="$(instance_conf_get "$APP_SLUG" APP_PORT)"; APP_PORT="${APP_PORT:-$APP_PORT_DEFAULT}"
        EXTENSIONS="$(instance_conf_get "$APP_SLUG" EXTENSIONS)"
    else
        ask APP_NAME "화면에 보일 이름 (예: PLM 기준정보)" "$(instance_conf_get "$APP_SLUG" APP_NAME)"
        APP_NAME="${APP_NAME:-$APP_NAME_DEFAULT}"
        ask APP_PORT "앱 포트 — 같은 서버의 다른 플랫폼과 10 이상 벌립니다" "$(instance_conf_get "$APP_SLUG" APP_PORT)"
        APP_PORT="${APP_PORT:-$APP_PORT_DEFAULT}"
        ask EXTENSIONS "켤 확장 모듈, 쉼표로 (없으면 그냥 Enter)" "$(instance_conf_get "$APP_SLUG" EXTENSIONS)"
    fi
    # CAD 공용 폴더 · Ansys 는 **서버마다** 마운트하는 자리라 A · B 모두 묻는다. 비우면 그 기능만 꺼진다.
    local remembered
    remembered="$(instance_conf_get "$APP_SLUG" DOE_ROOT_HOST_DIR)"
    ask DOE_ROOT_HOST_DIR "CAD(CompCore) 공용 폴더 — 「CAD 폴더에서 선택」 이 읽는 곳 (예: /mnt/exchange/CompCore, 없으면 Enter)" "${remembered:-$DOE_ROOT_HOST_DIR}"
    remembered="$(instance_conf_get "$APP_SLUG" ANSYS_HOST_DIR)"
    ask ANSYS_HOST_DIR "리눅스 Ansys 설치 폴더 (예: /opt/ansys_inc, 안 쓰면 Enter)" "${remembered:-$ANSYS_HOST_DIR}"
    # `--yes` 면 env 로 준다(PEER_ACCOUNT) — 안 주면 이 서버의 운영 계정과 같은 이름으로 본다.
    local peer_account="${PEER_ACCOUNT:-}"
    if [[ -n "$HA_ROLE" ]]; then
        ask PEER_IP "상대 서버의 IP ($( [[ "$HA_ROLE" == master ]] && echo 'B' || echo 'A' ))" "$PEER_IP"
        [[ -n "$PEER_IP" ]] || err "상대 서버 IP 가 필요합니다."
        ask PUBLIC_HOST "사용자가 브라우저에 치는 호스트명" "${PUBLIC_HOST:-hwax.sec.samsung.net}"
        ask DATA_DIR "공용 스토리지 폴더 (예: /data/$APP_SLUG — 아직 없으면 그냥 Enter)" "$DATA_DIR"
        if [[ -z "$DATA_DIR" && "$HA_ROLE" == backup ]]; then
            ask peer_account "A 서버의 계정 이름 — .env 와 복제 비밀번호를 거기서 받아옵니다" "$OPERATOR"
            ask SSH_PORT "A 서버의 ssh 포트" "${SSH_PORT:-22}"
        fi
    fi
    # 답한 값으로 파생값을 다시 계산한다.
    INSTALL_DIR="/home/$OPERATOR/apps/$APP_SLUG"; DB_NAME="$APP_SLUG"; DB_USER="$APP_SLUG"
    SERVICE_NAME="$APP_SLUG"; SERVICE_UNIT="/etc/systemd/system/${SERVICE_NAME}.service"
    SYNC_SERVICE_NAME="${APP_SLUG}-sync"; SYNC_SERVICE_UNIT="/etc/systemd/system/${SYNC_SERVICE_NAME}.service"
    SYNC_TIMER_UNIT="/etc/systemd/system/${SYNC_SERVICE_NAME}.timer"
    MCP_SERVICE_NAME="${APP_SLUG}-mcp"; MCP_SERVICE_UNIT="$ETC/etc/systemd/system/${MCP_SERVICE_NAME}.service"
    WORKER_SERVICE_NAME="${APP_SLUG}-worker"; WORKER_SERVICE_UNIT="/etc/systemd/system/${WORKER_SERVICE_NAME}@.service"
    DATAWORKER_SERVICE_NAME="${APP_SLUG}-dataworker"; DATAWORKER_SERVICE_UNIT="/etc/systemd/system/${DATAWORKER_SERVICE_NAME}.service"
    METRICS_SERVICE_NAME="${APP_SLUG}-metrics"; METRICS_SERVICE_UNIT="/etc/systemd/system/${METRICS_SERVICE_NAME}.service"
    METRICS_TIMER_UNIT="/etc/systemd/system/${METRICS_SERVICE_NAME}.timer"
    BACKUP_SERVICE_NAME="${APP_SLUG}-backup"; BACKUP_SERVICE_UNIT="/etc/systemd/system/${BACKUP_SERVICE_NAME}.service"
    BACKUP_TIMER_UNIT="/etc/systemd/system/${BACKUP_SERVICE_NAME}.timer"
    MCP_PORT=$((APP_PORT + 2)); MCP_API_BASE="http://127.0.0.1:$APP_PORT"
    [[ -n "$HA_ROLE" ]] && MCP_HOST="0.0.0.0"
    SELF_IP="${SELF_IP_GIVEN:-}"   # 상대 IP 를 이제 아니, 그쪽으로 나가는 내 주소를 다시 잰다
    ha_load
    if [[ -n "$DATA_DIR" ]]; then ENV_FILE="$DATA_DIR/.env"; FILESTORE_HOST_DIR="$DATA_DIR/filestore"; BACKUP_HOST_DIR="$DATA_DIR/backup"
    else ENV_FILE="$INSTALL_DIR/.env"; FILESTORE_HOST_DIR="$INSTALL_DIR/filestore"; BACKUP_HOST_DIR=""; fi
    LOG_HOST_DIR="$INSTALL_DIR/logs"
    if [[ -n "$DB_VIP" ]]; then DB_HOST="$DB_VIP"; elif [[ "$HA_ROLE" == backup ]]; then DB_HOST="$PEER_IP"; elif [[ "$HA_ROLE" == master ]]; then DB_HOST="$SELF_IP"; else DB_HOST="localhost"; fi

    cat <<PLAN

── 할 일 ──────────────────────────────────────────────
  플랫폼   : $( [[ "$HA_ROLE" == backup ]] && echo "($APP_SLUG) — 이름 · 포트 · 확장은 A 의 설정을 그대로 받습니다" || echo "$APP_NAME ($APP_SLUG) · 포트 $APP_PORT · 확장 ${EXTENSIONS:-없음}" )
  이 서버  : $( case "$HA_ROLE" in master) echo "주(A) $SELF_IP — 상대 B $PEER_IP";; backup) echo "대기(B) $SELF_IP — 주 A $PEER_IP";; *) echo "단독";; esac )
  DB       : 이름 $DB_NAME · 앱이 붙는 곳 $DB_HOST
  파일     : 설치 $INSTALL_DIR$( [[ -n "$DATA_DIR" ]] && echo " · 공용 $DATA_DIR" )
  연결     : CAD ${DOE_ROOT_HOST_DIR:-안 함} · Ansys ${ANSYS_HOST_DIR:-안 함} — 다음 배포부터 기억합니다
  순서     : 1) 패키지 · DB 역할 (prepare)$( case "$HA_ROLE" in master) echo "  2) PostgreSQL 주 (db-primary)  3) 앱 (install)  4) B 에 넘길 파일 모으기";; backup) echo "  2) A 에서 .env · 복제 비밀번호 받기  3) PostgreSQL 대기 (db-standby)  4) 앱 (install)";; *) echo "  2) 앱 (install)";; esac )
  기록     : $INSTALL_DIR/setup.log (임시 관리자 비밀번호도 여기 남습니다)
───────────────────────────────────────────────────────
PLAN
    [[ $plan_only -eq 1 ]] && return 0
    if [[ $SETUP_YES -eq 0 ]]; then
        local go; read -r -p "진행할까요? (y/N): " go; [[ "${go,,}" == "y" ]] || err "취소했습니다. 아무것도 바뀌지 않았습니다."
    fi

    as_op mkdir -p "$INSTALL_DIR"
    # **A 에서 받아오는 것은 로그 기록(tee) 전에.** 비밀번호를 묻는 scp 가 tee 뒤에서 터미널을
    # 읽으면 셸이 작업을 정지시킨다(실측 — 「[2]+ Stopped」). 이미 제자리에 있으면 안 받는다.
    if [[ "$HA_ROLE" == backup && -z "$DATA_DIR" ]]; then
        if [[ -f "$ENV_FILE" && -f /etc/pg-ha.replpass ]]; then
            info ".env 와 복제 비밀번호가 이미 있습니다 — A 에서 다시 받지 않습니다"
        else
            local handoff="$INSTALL_DIR/handoff"
            info "A($PEER_IP) 에서 .env · 복제 비밀번호 받기 — $peer_account 계정의 비밀번호를 물으면 입력하세요"
            as_op mkdir -p "$handoff"
            # --yes 면 비밀번호를 칠 사람이 없다 — 키로만 붙고, 안 되면 기다리지 않고 멈춘다.
            local batch=(); [[ $SETUP_YES -eq 1 ]] && batch=(-o BatchMode=yes)
            as_op scp -q ${batch[@]+"${batch[@]}"} -P "${SSH_PORT:-22}" "$peer_account@$PEER_IP:apps/$APP_SLUG/handoff/pg-ha.replpass" \
                "$peer_account@$PEER_IP:apps/$APP_SLUG/handoff/.env" "$handoff/" \
                || err "A 에서 받지 못했습니다. A 에서 setup 이 끝났는지, 계정 · IP · ssh 포트가 맞는지 확인하세요."
            install -o root -g postgres -m 640 "$handoff/pg-ha.replpass" /etc/pg-ha.replpass
            install -o "$OPERATOR" -g "$OPERATOR" -m 600 "$handoff/.env" "$ENV_FILE"
            rm -rf "$handoff"
        fi
    fi
    local log="$INSTALL_DIR/setup.log"
    # 화면에 찍히는 것을 전부 파일에도 — 임시 비밀번호가 「한 번만」 찍히는 문제를 여기서 푼다.
    # **파일은 tee 보다 먼저 만든다.** tee 는 뒤늦게 뜨므로 그 뒤에 chown 하면 「없는 파일」 이다(실측).
    touch "$log"; chown "$OPERATOR:$OPERATOR" "$log"; chmod 600 "$log"
    exec > >(tee -a "$log") 2>&1
    echo "[$(date -Is)] setup 시작 — $APP_NAME ($APP_SLUG) $HA_ROLE"

    cmd_prepare
    case "$HA_ROLE" in
        master)
            cmd_db primary
            cmd_install
            # B 로 넘길 것 — 운영 계정이 읽을 수 있게 모아 둔다(B 의 setup 이 scp 로 집어 간다).
            local handoff="$INSTALL_DIR/handoff"
            mkdir -p "$handoff"
            install -o "$OPERATOR" -g "$OPERATOR" -m 600 /etc/pg-ha.replpass "$handoff/pg-ha.replpass"
            install -o "$OPERATOR" -g "$OPERATOR" -m 600 "$ENV_FILE" "$handoff/.env"
            chown "$OPERATOR:$OPERATOR" "$handoff"; chmod 700 "$handoff"
            cat <<MSG

[OK] 주(A) 설치 끝. 다음은 **B 서버에서**  sudo ./deploy.sh setup  — 물음에 B 라고 답하면
     A($SELF_IP) 의 $handoff/ 에서 .env 와 복제 비밀번호를 받아 갑니다(A 계정의 비밀번호를 한 번 묻습니다).
     임시 관리자 비밀번호는 위에 찍혔고 $log 에도 있습니다.
MSG
            ;;
        backup)
            [[ -f "$ENV_FILE" ]] || err "$ENV_FILE 가 없습니다 — A 에서 setup 이 끝났나요?"
            # A 의 .env 가 정한 이름 · 포트 · 확장을 그대로 — 두 서버는 같은 인스턴스다.
            local v
            v="$(sed -n 's|^APP_NAME=||p' "$ENV_FILE" | tail -n1)";    [[ -n "$v" ]] && APP_NAME="$v"
            v="$(sed -n 's|^APP_TAGLINE=||p' "$ENV_FILE" | tail -n1)"; APP_TAGLINE="$v"
            v="$(sed -n 's|^EXTENSIONS=||p' "$ENV_FILE" | tail -n1)";  EXTENSIONS="$v"
            v="$(sed -n 's|^PORT=||p' "$ENV_FILE" | tail -n1)";        [[ -n "$v" ]] && APP_PORT="$v"
            MCP_PORT=$((APP_PORT + 2)); MCP_API_BASE="http://127.0.0.1:$APP_PORT"
            info "A 의 설정을 받았습니다 — $APP_NAME · 포트 $APP_PORT · 확장 ${EXTENSIONS:-없음}"
            cmd_db standby
            cmd_install
            cat <<MSG

[OK] 대기(B) 설치 끝. 양쪽에서  sudo ./deploy.sh status  로 확인하세요 —
     이 서버는 「역할: 대기 · streaming ← $PEER_IP」 여야 합니다.
MSG
            ;;
        *)
            cmd_install
            ;;
    esac
    echo "[$(date -Is)] setup 끝"
}

# ───────────────────────── remove — 인스턴스 지우기 ─────────────────────────
# 리허설로 올린 것을 치우거나 플랫폼을 내릴 때. **공용 폴더(DATA_DIR)는 안 지운다** — 첨부와 백업은
# 사람이 보고 지우는 것이다. 이름을 그대로 쳐야 진행된다(reset 과 같은 무늬).
cmd_remove() {
    cat <<MSG

  ⚠ 인스턴스 삭제 — $APP_NAME ($APP_SLUG). 다음이 **전부 사라집니다**:
      유닛     : $SERVICE_NAME · ${WORKER_SERVICE_NAME}@* · $DATAWORKER_SERVICE_NAME · $MCP_SERVICE_NAME · $SYNC_SERVICE_NAME.timer · $METRICS_SERVICE_NAME.timer · $BACKUP_SERVICE_NAME.timer
      DB       : $DB_NAME 과 역할 $DB_USER (이 서버의 PostgreSQL 이 주일 때)
      설치 폴더: $INSTALL_DIR (SIF · .env · 로그$( [[ -z "$DATA_DIR" ]] && echo ' · 첨부' ))
      기록     : $INSTANCES_DIR/$APP_SLUG.conf
  남기는 것: $( [[ -n "$DATA_DIR" ]] && echo "공용 폴더 $DATA_DIR (첨부 · 백업 · .env)" || echo "없음" ). 호스트 설정(/etc/platform-ha.conf · pg-ha)도 그대로.

MSG
    read -r -p "정말 진행하려면 '$APP_SLUG' 을 그대로 입력하세요: " confirm
    [[ "$confirm" == "$APP_SLUG" ]] || err "취소했습니다. 아무것도 바뀌지 않았습니다."

    local unit
    # 해석 워커는 인스턴스 유닛이다 — 떠 있는 것을 하나씩 내린다(남으면 지운 SIF 를 붙든 채 돈다).
    for unit in $(systemctl list-units --all --plain --no-legend "${WORKER_SERVICE_NAME}@*.service" 2>/dev/null | awk '{print $1}'); do
        systemctl disable --now "$unit" >/dev/null 2>&1 || true
    done
    for unit in "$SERVICE_NAME.service" "$DATAWORKER_SERVICE_NAME.service" "$MCP_SERVICE_NAME.service" \
                "$SYNC_SERVICE_NAME.timer" "$SYNC_SERVICE_NAME.service" \
                "$METRICS_SERVICE_NAME.timer" "$METRICS_SERVICE_NAME.service" \
                "$BACKUP_SERVICE_NAME.timer" "$BACKUP_SERVICE_NAME.service" \
                "${WORKER_SERVICE_NAME}@.service" "$WORKER_SLICE"; do
        systemctl disable --now "$unit" >/dev/null 2>&1 || true
        rm -f "/etc/systemd/system/$unit"
    done
    systemctl daemon-reload
    info "유닛 삭제"
    if pg_in_recovery; then
        warn "이 서버의 DB 는 대기라 DB 는 여기서 못 지웁니다 — 주 서버에서 remove 하면 복제로 함께 사라집니다."
    else
        sudo -u postgres psql -v ON_ERROR_STOP=1 <<SQL
DROP DATABASE IF EXISTS "$DB_NAME";
-- 임시 파일 상한 권한(grant_temp_limit)이 남아 있으면 역할을 못 지운다(PostgreSQL 15+).
DO \$\$ BEGIN
    IF current_setting('server_version_num')::int >= 150000
       AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$DB_USER') THEN
        EXECUTE 'REVOKE SET ON PARAMETER temp_file_limit FROM "$DB_USER"';
    END IF;
END \$\$;
DROP ROLE IF EXISTS "$DB_USER";
SQL
        info "DB · 역할 삭제: $DB_NAME"
    fi
    rm -rf "$INSTALL_DIR"
    rm -f "$INSTANCES_DIR/$APP_SLUG.conf"
    [[ -n "$LB_MODE" && "$LB_MODE" == "local" ]] && rm -f "/etc/nginx/platforms.d/$APP_SLUG.conf" "/etc/nginx/conf.d/${APP_SLUG}-upstream.conf" && { nginx -t >/dev/null 2>&1 && systemctl reload nginx || true; }
    echo
    echo "[OK] $APP_SLUG 를 지웠습니다.$( [[ -n "$DATA_DIR" ]] && echo " 공용 폴더 $DATA_DIR 는 남아 있습니다." )"
}

# 아무것도 바꾸지 않고 결과만 — ETC=<폴더> 를 주면 거기 쓰고, 없으면 임시 폴더에 쓴 뒤 화면에 보여 준다.
cmd_render() {
    local show=0
    if [[ -z "${ETC:-}" ]]; then ETC="$(mktemp -d)"; show=1; fi
    local tpl unit
    mkdir -p "$ETC/etc/systemd/system"
    # 설정 파일도 그 아래에 — 실제 배포가 남길 것과 같은 모양을 본다.
    instance_save; ha_save
    for tpl in app.service worker.service dataworker.service sync.service metrics.service backup.service; do
        [[ -f "$HERE/$tpl.template" ]] || continue
        case "$tpl" in
            app.service) unit="$SERVICE_NAME.service" ;;
            # 인스턴스 유닛이라 이름에 @ 가 붙는다 — 실제 배포가 남기는 파일 이름과 같게 둔다.
            worker.service) unit="${WORKER_SERVICE_NAME}@.service" ;;
            dataworker.service) unit="$DATAWORKER_SERVICE_NAME.service" ;;
            sync.service) unit="$SYNC_SERVICE_NAME.service" ;;
            metrics.service) unit="$METRICS_SERVICE_NAME.service" ;;
            *) unit="$BACKUP_SERVICE_NAME.service" ;;
        esac
        render_unit_paths "$HERE/$tpl.template" > "$ETC/etc/systemd/system/$unit"
    done
    # 경로를 여기서 짓는다 — `$MCP_SERVICE_UNIT` 은 ETC 를 정하기 전에 지어져 진짜 /etc 를 가리킬 수 있다.
    [[ -f "$HERE/mcp.service.template" ]] \
        && mcp_unit_text > "$ETC/etc/systemd/system/${MCP_SERVICE_NAME}.service"
    worker_slice_text > "$ETC/etc/systemd/system/$WORKER_SLICE"
    worker_advice
    render_lb
    if [[ $show -eq 1 ]]; then
        find "$ETC" -type f | sort | while read -r f; do echo "### ${f#"$ETC"}"; cat "$f"; echo; done
    else
        echo "렌더 결과: $ETC"
    fi
}

cmd_auto() {
    if [[ -f "$INSTALL_DIR/app.sif" && -f "$ENV_FILE" && -f "$SERVICE_UNIT" ]]; then
        info "기존 설치를 찾았습니다 → update"
        cmd_update
    else
        info "새 설치 → install"
        cmd_install
    fi
}

usage() {
    cat <<MSG
$APP_NAME 배포 스크립트 ($VERSION)

  sudo ./deploy.sh [setup|prepare|install|update|reset|status]

  setup     **처음이면 이것.** 물음에 답하면 prepare → (DB 주/대기) → install 을 알아서
  prepare   최초 1회: apt 패키지, apptainer(공식 PPA), postgres, DB 역할·DB
  install   SIF + .env + systemd, 마이그레이션, 시드, 기동
  update    SIF 교체 + 마이그레이션 + 재시작 (자료 그대로)
  reset     DB·첨부 초기화 (파괴적)
  remove    이 인스턴스를 지운다 — 유닛 · DB · 설치 폴더 (공용 폴더는 남김, 파괴적)
  status    서비스 상태 + health (+ 이중화 · DB 주/대기)
  (없으면)  자동: 처음이면 install, 아니면 update

  이중화(서버 두 대) — README 「이중화」:
  db-primary              이 서버의 PostgreSQL 을 주로 (복제 계정 · 감시 · 원복 잠금)
  db-standby [--from IP]  이 서버의 PostgreSQL 을 대기로 (데이터는 주에서 새로 받는다)
  db-promote              대기를 주로 (장애)      db-demote  주를 곱게 내림 (계획 전환)
  db-status               역할 · 복제 지연 · VIP
  lb                      메인 서버용 nginx 조각 · keepalived(DB VIP)를 지금 설정으로 다시 만들고 반영

  pgvector                온톨로지의 뜻 칸 확장(pgvector)만 — 패키지(번들의 pgvector_debs/ 먼저) + 확장.
                          install · update 가 마이그레이션 앞에서 돈다(못 갖추면 멈춤). 고친 뒤 이것만 다시

지금 설정 (env 로 덮을 수 있음):
  APP_SLUG    = $APP_SLUG   (APP_NAME="$APP_NAME" EXTENSIONS=${EXTENSIONS:-없음}) — 다른 인스턴스는 APP_SLUG=<slug>
  OPERATOR    = $OPERATOR
  INSTALL_DIR = $INSTALL_DIR
  DATA_DIR    = ${DATA_DIR:-(없음 — 단독 서버, 전부 INSTALL_DIR)}
  DB_NAME     = $DB_NAME @ $DB_HOST
  DB_USER     = $DB_USER
  APP_PORT    = $APP_PORT
  MCP_ENABLED = $MCP_ENABLED   (MCP_HOST=$MCP_HOST MCP_PORT=$MCP_PORT MCP_API_BASE=$MCP_API_BASE)
  HA_ROLE     = ${HA_ROLE:-(없음)}   PEER_IP=$PEER_IP DB_VIP=${DB_VIP:-(없음)} PUBLIC_HOST=$PUBLIC_HOST LB_MODE=$LB_MODE${WEB_VIP:+ WEB_VIP=$WEB_VIP}

  HWAX 포털에 붙이기 — sudo PORTAL_JWKS_URL=<포털 JWKS> PORTAL_LAUNCH_URL=<포털>/launch/<id> ./deploy.sh update
    (준 것만 .env 에 적는다 · 빈 값이면 비운다 · PUBLIC_PATH/TRUST_PROXY 가 없으면 /<slug> · true 를 더한다)
  hwax-request  포털 담당에게 보낼 연동 요청서를 이 설치의 값으로 채워 $INSTALL_DIR/HWAX-연동요청서.md 에
                (게이트웨이 위임 비밀이 .env 에 없으면 만든다 — 비밀 · 내부 주소는 파일에 안 쓴다)
MSG
}

case "${1:-}" in
    setup)          shift; cmd_setup "$@" ;;
    remove)         cmd_remove ;;
    prepare)        cmd_prepare ;;
    install)        cmd_install ;;
    update)         cmd_update  ;;
    reset)          cmd_reset   ;;
    status)         cmd_status  ;;
    db-primary)     shift; ensure_dirs; cmd_db primary "$@" ;;
    db-standby)     shift; [[ "${1:-}" == "--from" ]] && shift; ensure_dirs; cmd_db standby "${1:-}" ;;
    db-promote)     cmd_db promote ;;
    db-demote)      cmd_db demote ;;
    db-status)      cmd_db status ;;
    lb)             ensure_dirs; setup_lb ;;
    pgvector)       ensure_vector || err "pgvector 를 갖추지 못했습니다 — 위의 경고를 보세요" ;;
    render)         cmd_render ;;
    hwax-request)   cmd_hwax_request ;;
    ""|auto)        cmd_auto    ;;
    -h|--help|help) usage       ;;
    *)              usage; exit 1 ;;
esac
