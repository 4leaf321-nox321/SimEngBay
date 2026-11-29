#!/usr/bin/env bash
# 해석 워커 유닛의 멈춤을 **systemd · apptainer 아래에서** 실측한다 — sudo 로 한 번.
#
#   sudo ./scripts/check_worker_stop.sh <app.sif>
#
# **무엇을 보나.** `deploy/worker.service.template` 은 `KillMode=mixed` 다 — `systemctl stop` · `restart` 의
# TERM 이 워커 본체(ExecStart = apptainer)에만 가고, 워커가 도는 단계를 그룹째 멈춘 뒤 그 작업을 다시
# 대기로 돌린다. 옛 기본값(`control-group`)은 TERM 을 cgroup 의 모든 프로세스(단계 자식 · 솔버)에 한꺼번에
# 보내, 도는 해석이 「도중에 죽었다(-15)」 로 실패했다(2026-11-29).
#
# 같은 꼴 — apptainer exec → 파이썬 워커 → **새 세션의** 단계 자식 → 솔버 자리(`sleep`) — 을 임시 유닛
# (`systemd-run`)으로 두 번 띄운다: `KillMode=mixed` 와 `control-group`. 각각 `systemctl stop` 한 뒤
# 워커가 TERM 을 받았나 · **단계 자식이 systemd 에게서 TERM 을 직접 받았나** · 몇 초 · 남은 프로세스를 본다.
#
#   기대 — mixed        : 워커만 TERM, 자식은 워커가 그룹째 멈춤(직접 받은 TERM 없음), 몇 초 안에 끝
#        — control-group : 자식도 TERM 을 직접 받는다(옛 실패의 까닭)
#
# DB · 앱은 안 쓴다 — 작업이 queued 로 돌아오는 것은 시험(`tests/api/test_simulation_workers.py`)과 apptainer
# 재기(시작 프로세스에만 TERM, 2026-11-29: 0.6 초에 queued · 시도 0, 자식 · 손자 남지 않음)가 봤다. 여기서
# 보는 것은 그 사이의 한 칸 — **systemd 가 KillMode 마다 누구에게 TERM 을 보내나**다. app.sif 는 python3 가
# 든 것이면 된다(운영 번들의 것이 가장 좋다). 남기는 것은 없다(임시 유닛 · 임시 폴더).
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "오류: sudo 로 실행하세요 — sudo $0 <app.sif>" >&2; exit 1; }
SIF="${1:-}"
[[ -n "$SIF" && -f "$SIF" ]] \
    || { echo "오류: app.sif 경로를 주세요 — 예: sudo $0 /home/<계정>/apps/<slug>/app.sif" >&2; exit 1; }
SIF="$(realpath "$SIF")"
user="${SUDO_USER:-}"
[[ -n "$user" && "$user" != "root" ]] \
    || { echo "오류: 일반 계정에서 sudo 로 실행하세요(유닛은 그 계정으로 돈다)" >&2; exit 1; }
command -v systemd-run >/dev/null || { echo "오류: systemd-run 이 없습니다" >&2; exit 1; }
APPTAINER="$(command -v apptainer)" || { echo "오류: apptainer 가 없습니다" >&2; exit 1; }
group="$(id -gn "$user")"

work="$(sudo -u "$user" mktemp -d)"
trap 'rm -rf "$work"' EXIT

# 워커 흉내 — 진짜 워커(app/worker.py · subprocess_executor)와 같은 꼴만 남겼다.
cat > "$work/mimic.py" <<'PY'
import os, signal, subprocess, sys, time

marks = sys.argv[1]


def mark(name, text=""):
    with open(os.path.join(marks, name), "w") as out:
        out.write(text or str(time.time()))


if len(sys.argv) > 2 and sys.argv[2] == "child":
    # 단계 자식 — systemd 가 TERM 을 **직접** 보내면 여기 적힌다(워커는 KILL 로 멈춘다).
    def on_term(*_):
        mark("child-got-term")
        os._exit(143)

    signal.signal(signal.SIGTERM, on_term)
    solver = subprocess.Popen(["sleep", "600"])  # 솔버 자리 — 자식과 같은 그룹
    mark("solver.pid", str(solver.pid))
    mark("ready")
    solver.wait()
    sys.exit(0)

stopping = []


def on_term(*_):
    stopping.append(time.time())
    mark("worker-got-term")


signal.signal(signal.SIGTERM, on_term)
child = subprocess.Popen([sys.executable, __file__, marks, "child"], start_new_session=True)
mark("child.pid", str(child.pid))
while child.poll() is None:
    if stopping:
        # 진짜 워커처럼 그룹째 멈춘다 — KILL 로(자식의 「TERM 을 받음」 표시와 섞이지 않게).
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()
        mark("worker-stopped-child")
        break
    time.sleep(0.2)
sys.exit(0)
PY
chown "$user:$group" "$work/mimic.py"

alive() { [[ -n "$1" && -d "/proc/$1" ]] && echo "남음" || echo "없음"; }
has() { [[ -f "$1" ]] && echo "예" || echo "아니오"; }

bad=0
run_one() {  # $1=KillMode
    local mode="$1" unit="kill-mode-check-$1-$$" marks="$work/$1" i started took child solver
    sudo -u "$user" mkdir -p "$marks"
    systemd-run --quiet --unit="$unit" --uid="$user" --gid="$group" \
        -p KillMode="$mode" -p TimeoutStopSec=30 -p WorkingDirectory="$work" \
        "$APPTAINER" exec "$SIF" sh -c "exec python3 $work/mimic.py $marks"
    for i in $(seq 1 120); do [[ -f "$marks/ready" ]] && break; sleep 0.5; done
    if [[ ! -f "$marks/ready" ]]; then
        echo "오류: [$mode] 흉내 워커가 서지 않았습니다 — 마지막 기록:" >&2
        journalctl -u "$unit" -n 20 --no-pager >&2 || true
        systemctl stop "$unit" 2>/dev/null || true
        systemctl reset-failed "$unit" 2>/dev/null || true
        bad=1
        return 0
    fi
    child="$(cat "$marks/child.pid")"; solver="$(cat "$marks/solver.pid")"
    started="$(date +%s.%N)"
    systemctl stop "$unit"
    took="$(awk -v a="$started" -v b="$(date +%s.%N)" 'BEGIN { printf "%.1f", b - a }')"
    sleep 1
    systemctl reset-failed "$unit" 2>/dev/null || true
    echo "== KillMode=$mode =="
    echo "  워커가 TERM 을 받음        : $(has "$marks/worker-got-term")"
    echo "  자식이 TERM 을 직접 받음   : $(has "$marks/child-got-term")"
    echo "  워커가 자식을 그룹째 멈춤  : $(has "$marks/worker-stopped-child")"
    echo "  멈추는 데                  : ${took} 초"
    echo "  단계 자식 · 솔버 자리      : $(alive "$child") · $(alive "$solver")"
    if [[ "$mode" == "mixed" ]]; then
        if [[ -f "$marks/worker-got-term" && ! -f "$marks/child-got-term" && -f "$marks/worker-stopped-child" \
              && "$(alive "$child")" == "없음" && "$(alive "$solver")" == "없음" ]]; then
            echo "  → 기대대로: TERM 은 워커에만 갔고, 워커가 자식을 멈췄다"
        else
            echo "  → 기대와 다름 — 위 값을 그대로 알려 주세요"; bad=1
        fi
    else
        if [[ -f "$marks/child-got-term" ]]; then
            echo "  → 기대대로: 자식도 TERM 을 직접 받았다(옛 기본값이 도는 해석을 실패로 만든 까닭)"
        else
            echo "  → 기대와 다름 — 위 값을 그대로 알려 주세요"; bad=1
        fi
    fi
}

echo "app.sif: $SIF · 계정: $user"
run_one mixed
run_one control-group
exit $bad
