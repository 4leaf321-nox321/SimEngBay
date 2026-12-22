"""배포 스크립트가 만드는 유닛 · nginx · keepalived 설정 — **root 없이 렌더만** 해서 본다.

서버 두 대에 올리는 설정은 서버에 가서야 틀린 것이 드러난다(그리고 그때는 SSH 로 붙어 있는
자리다). `deploy.sh render` 가 아무것도 바꾸지 않고 결과만 쓰므로, 여기서 모양을 잠근다."""

from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
DEPLOY = REPO / "deploy"
REQUEST_TEMPLATE = REPO / "docs" / "[참고] HWAX포탈_연동_요청서.md"

# 기본 — 메인 서버(포탈 + nginx)가 로드밸런서. A · B 에는 앱 · DB 만.
HA_ENV = {
    "HA_ROLE": "master",
    "PEER_IP": "10.0.0.2",
    "SELF_IP": "10.0.0.1",
    "DB_VIP": "10.0.0.11",
    "PUBLIC_HOST": "portal.example.local",
    "VRRP_IFACE": "eth0",
    "DATA_DIR": "/data/common/testplatform",
}
# 메인 서버가 없을 때 — A · B 자체에 nginx + 웹 VIP.
LOCAL_ENV = {**HA_ENV, "LB_MODE": "local", "WEB_VIP": "10.0.0.10"}


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    """릴리스 번들의 모양 — build_bundle.sh 가 담는 것 중 렌더에 필요한 것만."""
    stage = tmp_path / "bundle"
    stage.mkdir()
    for name in ["deploy.sh", "ha.sh", "pg-ha.sh", "backup.sh", "restore.sh"]:
        shutil.copy(DEPLOY / name, stage / name)
    for tpl in DEPLOY.glob("*.template"):
        shutil.copy(tpl, stage / tpl.name)
    # HWAX 연동 요청서의 틀 — build_bundle.sh 가 이 이름으로 담는다(이름이 어긋나면
    # hwax-request 가 못 찾는다).
    shutil.copy(REQUEST_TEMPLATE, stage / "HWAX-연동요청서.template.md")
    (stage / "BUILD_INFO").write_text(
        "app_name=Test Platform\napp_slug=testplatform\nport=8040\nmcp_port=8042\nversion=t\n",
        encoding="utf-8",
    )
    return stage


def read(etc: Path, rel: str) -> str:
    return (etc / "etc" / rel).read_text(encoding="utf-8")


def render(bundle: Path, etc: Path, **env: str) -> subprocess.CompletedProcess[str]:
    full = {
        **os.environ,
        "OPERATOR": "ops",
        "INSTALL_DIR": "/opt/testplatform",
        "ETC": str(etc),
        **env,
    }
    return subprocess.run(
        ["bash", str(bundle / "deploy.sh"), "render"],
        cwd=bundle,
        env=full,
        capture_output=True,
        text=True,
        check=True,
    )


def test_단독_서버는_설치_폴더_하나에_전부(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(bundle, etc, INSTALL_DIR="/home/ops/apps/testplatform")
    unit = (etc / "etc/systemd/system/testplatform.service").read_text(encoding="utf-8")
    assert "--bind /home/ops/apps/testplatform/.env:/opt/app/backend/.env:ro" in unit
    assert "--bind /home/ops/apps/testplatform/filestore:/data/filestore" in unit
    assert "--bind /home/ops/apps/testplatform/logs:/data/logs" in unit
    # 백업 폴더를 모르면 그 --bind 줄이 **아예 없다** — 빈 줄이면 ExecStart 가 거기서 끊긴다.
    assert ":/data/backup" not in unit
    assert "@@" not in unit
    # 로컬 PostgreSQL 에 묶지 않는다 — 이중화에서는 DB 가 상대 서버에 있다.
    assert not [x for x in unit.splitlines() if x.startswith("Requires=")]
    assert not (etc / "etc/nginx").exists()
    assert not (etc / "etc/keepalived").exists()


def _mcp_host(etc: Path) -> str:
    unit = read(etc, "systemd/system/testplatform-mcp.service")
    return next(
        line.split("=", 2)[2]
        for line in unit.splitlines()
        if line.startswith("Environment=MCP_HOST=")
    )


def _remembered(etc: Path, key: str) -> str | None:
    conf = read(etc, "platform-instances/testplatform.conf")
    found = [line.split("=", 1)[1] for line in conf.splitlines() if line.startswith(f"{key}=")]
    return found[-1] if found else None


def test_MCP_는_단독_서버에서도_밖에서_받는다(bundle: Path, tmp_path: Path) -> None:
    """MCP 는 사람들의 Claude · HWAX 게이트웨이가 밖에서 부르라고 있다 — 단독 서버가 127.0.0.1
    로만 열면 아무도 못 붙는다(v0.14.0 운영 서버에서 겪었다). Standard Platform · CompCore 운영
    (이중화)이 받는 모양과 같게 0.0.0.0 이 기본이고, 고른 값은 설치 기록에 남는다."""
    etc = tmp_path / "etc"
    render(bundle, etc)
    assert _mcp_host(etc) == "0.0.0.0"
    assert _remembered(etc, "MCP_HOST") == "0.0.0.0"


def test_옛_기본값_127_은_열고_고른_값은_지킨다(bundle: Path, tmp_path: Path) -> None:
    """v0.14.0 까지의 단독 기본(127.0.0.1)은 유닛에만 남아 있다 — 사람이 고른 값이 아니므로
    연다. 사람이 env 로 고른 값은 설치 기록에 남아 다음 배포가 지킨다."""
    etc = tmp_path / "etc"
    units = etc / "etc/systemd/system"
    units.mkdir(parents=True)
    (units / "testplatform-mcp.service").write_text(
        "[Service]\nEnvironment=MCP_HOST=127.0.0.1\nEnvironment=MCP_PORT=8042\n",
        encoding="utf-8",
    )
    render(bundle, etc)
    assert _mcp_host(etc) == "0.0.0.0"
    # 포트는 유닛이 기억한 그대로다(이것은 사람이 고른 값일 수 있다).
    assert "Environment=MCP_PORT=8042" in read(etc, "systemd/system/testplatform-mcp.service")

    render(bundle, etc, MCP_HOST="127.0.0.1")
    assert _mcp_host(etc) == "127.0.0.1" and _remembered(etc, "MCP_HOST") == "127.0.0.1"
    render(bundle, etc)  # 다시 안 붙여도 지킨다
    assert _mcp_host(etc) == "127.0.0.1"


def _sync_public_path(env_file: Path) -> str:
    """`sync_env_public_path` 만 떼어 돌린다 — 그것과 그것이 부르는 둘(`sed_escape` ·
    `env_file_set`)."""
    script = (DEPLOY / "deploy.sh").read_text(encoding="utf-8").splitlines()
    pieces: list[str] = []
    for name in ("sed_escape", "env_file_set", "sync_env_public_path"):
        start = next(i for i, line in enumerate(script) if line.startswith(f"{name}() {{"))
        end = start if script[start].rstrip().endswith("}") else script.index("}", start)
        pieces.extend(script[start : end + 1])
    program = "\n".join(
        ["set -euo pipefail", 'info() { echo "==> $*"; }', *pieces, "sync_env_public_path"]
    )
    got = subprocess.run(
        ["bash", "-c", program],
        env={
            "PATH": os.environ["PATH"],
            "ENV_FILE": str(env_file),
            "APP_SLUG": "testplatform",
            "APP_PORT": "8040",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return got.stdout


def test_단독_서버도_화면_주소를_slug_아래로(tmp_path: Path) -> None:
    """`http://<서버>:<포트>/<slug>/` — Standard Platform · CompCore 운영 · HWAX 포털
    (`/<id>/`)과 같은 모양. 단독 설치는 v0.14.0 까지 접두어 없이(`/`) 섰다. 이미 적힌 값은
    건드리지 않는다 — 빈 값은 일부러 루트에 둔 것이다."""
    env_file = tmp_path / ".env"
    shutil.copy(DEPLOY / ".env.production.example", env_file)
    shown = _sync_public_path(env_file)
    assert "PUBLIC_PATH=/testplatform" in shown
    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if line.startswith("PUBLIC_PATH=")] == [
        "PUBLIC_PATH=/testplatform"
    ]
    # 두 번째는 아무것도 안 한다.
    assert _sync_public_path(env_file) == ""

    for kept in ("PUBLIC_PATH=", "PUBLIC_PATH=/hwaxapp"):
        env_file.write_text(f"APP_SLUG=testplatform\n{kept}\n", encoding="utf-8")
        _sync_public_path(env_file)
        assert env_file.read_text(encoding="utf-8") == f"APP_SLUG=testplatform\n{kept}\n"


def test_이중화는_공용_폴더와_로컬을_가른다(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(bundle, etc, **HA_ENV)
    unit = (etc / "etc/systemd/system/testplatform.service").read_text(encoding="utf-8")
    assert "--bind /data/common/testplatform/.env:/opt/app/backend/.env:ro" in unit
    assert "--bind /data/common/testplatform/filestore:/data/filestore" in unit
    assert "--bind /opt/testplatform/logs:/data/logs" in unit
    assert "--bind /data/common/testplatform/backup:/data/backup \\" in unit
    lines = unit.splitlines()
    exec_start = lines.index(next(x for x in lines if x.startswith("ExecStart=")))
    # ExecStart 부터 app.sif 까지 빈 줄 없이 이어진다.
    tail = lines[exec_start:]
    end = tail.index(next(x for x in tail if x.strip().endswith("app.sif")))
    assert all(x.strip() for x in tail[: end + 1])

    backup = read(etc, "systemd/system/testplatform-backup.service")
    assert (
        "backup.sh -e /data/common/testplatform/.env -f /data/common/testplatform/filestore"
        " -o /data/common/testplatform/backup" in backup
    )


def test_메인_서버에_넘길_nginx_조각(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(bundle, etc, **HA_ENV)
    # A · B 에는 nginx 가 없다 — 메인 서버 쪽에 넣을 조각만.
    assert not (etc / "etc/nginx").exists()
    snippet = (etc / "main-server-nginx.conf").read_text(encoding="utf-8")
    assert "server 10.0.0.1:8040" in snippet and "server 10.0.0.2:8040" in snippet
    assert "server 10.0.0.1:8042" in snippet and "server 10.0.0.2:8042" in snippet
    # 접두어를 벗기는 것(끝의 '/')과 https 를 알리는 것 — 이 둘이 없으면 앱이 못 맞춘다.
    assert "location /testplatform/ {" in snippet
    assert "proxy_pass http://testplatform_app/;" in snippet
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in snippet
    assert "location /testplatform/mcp {" in snippet
    assert "proxy_pass http://testplatform_mcp/mcp;" in snippet
    assert "proxy_buffering off;" in snippet
    # keepalived 는 DB VIP 만.
    conf = read(etc, "keepalived/keepalived.conf")
    assert "VI_DB" in conf and "VI_WEB" not in conf and "chk_nginx" not in conf
    dropin = read(etc, "systemd/system/keepalived.service.d/platform-ha.conf")
    assert "After=postgresql.service\n" in dropin


def test_로컬_LB_는_접두어를_떼고_두_앱에_나눈다(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(bundle, etc, **LOCAL_ENV)
    upstream = read(etc, "nginx/conf.d/testplatform-upstream.conf")
    assert "server 10.0.0.1:8040" in upstream and "server 10.0.0.2:8040" in upstream
    assert "server 10.0.0.1:8042" in upstream and "server 10.0.0.2:8042" in upstream

    site = (etc / "etc/nginx/platforms.d/testplatform.conf").read_text(encoding="utf-8")
    # 접두어를 떼고 넘긴다 — 앱은 PUBLIC_PATH 로 화면 · 쿠키만 맞춘다(FastAPI root_path).
    assert "location /testplatform/ {" in site
    assert "proxy_pass http://testplatform_app/;" in site
    assert "location /testplatform/mcp {" in site
    assert "proxy_pass http://testplatform_mcp/mcp;" in site
    assert "proxy_buffering off;" in site
    assert "X-Forwarded-Proto $scheme" in site

    host = (etc / "etc/nginx/sites-available/platform-ha").read_text(encoding="utf-8")
    assert "server_name portal.example.local 10.0.0.10 10.0.0.1 10.0.0.2 _;" in host
    assert "return 301 https://$host$request_uri;" in host
    assert "include /etc/nginx/platforms.d/*.conf;" in host
    assert "listen 443 ssl http2 default_server;" in host
    assert (etc / "etc/nginx/sites-enabled/platform-ha").is_symlink()


def test_keepalived_는_주_DB_가_항상_이긴다(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(bundle, etc, **LOCAL_ENV)
    conf = (etc / "etc/keepalived/keepalived.conf").read_text(encoding="utf-8")
    assert "virtual_router_id 51" in conf and "virtual_ipaddress { 10.0.0.10 }" in conf
    assert "virtual_router_id 52" in conf and "virtual_ipaddress { 10.0.0.11 }" in conf
    assert "unicast_src_ip 10.0.0.1" in conf and "unicast_peer { 10.0.0.2 }" in conf
    # 웹 VIP 는 master 역할이 150, DB VIP 는 101 + 주(check-primary) 50.
    assert "priority 150" in conf and "priority 101" in conf
    assert 'script "/usr/local/sbin/pg-ha check-primary"' in conf and "weight 50" in conf
    assert 'notify_master "/usr/local/sbin/pg-ha on-master"' in conf
    # keepalived 는 DB · nginx 뒤에 뜬다 — 재부팅이 승격이 되지 않게.
    dropin = etc / "etc/systemd/system/keepalived.service.d/platform-ha.conf"
    assert "After=postgresql.service nginx.service" in dropin.read_text(encoding="utf-8")

    other = tmp_path / "etc-b"
    swapped = {**LOCAL_ENV, "HA_ROLE": "backup", "SELF_IP": "10.0.0.2", "PEER_IP": "10.0.0.1"}
    render(bundle, other, **swapped)
    conf_b = read(other, "keepalived/keepalived.conf")
    assert "state BACKUP" in conf_b and "priority 100" in conf_b
    assert "priority 150" not in conf_b


def test_DB_VIP_가_없으면_자동_승격_인스턴스가_없다(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(bundle, etc, **{**LOCAL_ENV, "DB_VIP": ""})
    conf = (etc / "etc/keepalived/keepalived.conf").read_text(encoding="utf-8")
    assert "VI_WEB" in conf and "VI_DB" not in conf and "on-master" not in conf
    # 메인 서버가 LB 이고 DB VIP 도 없으면 keepalived 자체가 없다.
    plain = tmp_path / "etc-plain"
    render(bundle, plain, **{**HA_ENV, "DB_VIP": ""})
    assert not (plain / "etc/keepalived").exists()
    assert (plain / "main-server-nginx.conf").exists()


def test_스크립트_문법(bundle: Path) -> None:
    for name in ["deploy.sh", "ha.sh", "pg-ha.sh", "backup.sh", "restore.sh"]:
        subprocess.run(["bash", "-n", str(bundle / name)], check=True)


def test_번들_하나로_인스턴스_여럿(bundle: Path, tmp_path: Path) -> None:
    """slug · 이름 · 포트 · 확장은 번들이 아니라 설치가 준다. 같은 번들에서 두 인스턴스를
    렌더하면 유닛 · 경로 · 포트 · 메인 서버 조각이 전부 갈리고, 준 값은 인스턴스 파일에 남아
    다음 배포가 기억한다."""
    etc = tmp_path / "etc"
    one = {**HA_ENV, "APP_SLUG": "plmhub", "APP_NAME": "PLM & 기준정보", "APP_PORT": "8050"}
    render(bundle, etc, **one, EXTENSIONS="sample")
    two = {**HA_ENV, "APP_SLUG": "simtools", "APP_NAME": "시뮬레이션", "APP_PORT": "8060"}
    render(bundle, etc, **{**two, "DATA_DIR": "/data/simtools"})

    units = etc / "etc/systemd/system"
    assert (units / "plmhub.service").exists() and (units / "simtools.service").exists()
    assert "/opt/testplatform/app.sif" in read(etc, "systemd/system/plmhub.service")
    snippet = (etc / "main-server-nginx.conf").read_text(encoding="utf-8")
    # 마지막에 렌더한 인스턴스의 조각 — 포트 +2 가 MCP.
    assert "server 10.0.0.1:8060" in snippet and "server 10.0.0.1:8062" in snippet
    assert "location /simtools/ {" in snippet

    saved = read(etc, "platform-instances/plmhub.conf")
    assert "APP_NAME=PLM & 기준정보" in saved and "APP_PORT=8050" in saved
    assert "EXTENSIONS=sample" in saved
    assert "DATA_DIR=/data/simtools" in read(etc, "platform-instances/simtools.conf")

    # 두 인스턴스가 있으면 slug 없이는 못 고른다.
    with pytest.raises(subprocess.CalledProcessError) as failed:
        render(bundle, etc)
    assert "APP_SLUG=<slug>" in failed.value.stderr


def test_setup_은_물어보고_계획을_보여준다(bundle: Path, tmp_path: Path) -> None:
    """운영자가 env 이름과 순서를 외우지 않게 — 답한 것으로 계획을 만들고, --plan 은
    거기서 멈춘다."""
    etc = tmp_path / "etc"
    env = {**os.environ, "OPERATOR": "ops", "ETC": str(etc), "SELF_IP": "10.0.0.1"}
    # 답: 역할 · slug · 이름 · 포트 · 확장 · CAD 폴더 · Ansys · 상대 IP · 호스트 · 공용 폴더
    answers = "A\nplmhub\nPLM 기준정보\n8050\nsample\n/mnt/exchange/cad\n\n10.0.0.2\n\n\n"
    out = subprocess.run(
        ["bash", str(bundle / "deploy.sh"), "setup", "--plan"],
        cwd=bundle,
        env=env,
        input=answers,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "PLM 기준정보 (plmhub) · 포트 8050 · 확장 sample" in out
    assert "주(A) 10.0.0.1 — 상대 B 10.0.0.2" in out
    assert "db-primary" in out and "B 에 넘길 파일" in out
    assert "CAD /mnt/exchange/cad · Ansys 안 함" in out
    # 대기는 이름 · 포트를 다시 묻지 않는다 — A 의 .env 를 그대로 받는다.
    # CAD 폴더 · Ansys 는 서버마다 마운트하는 자리라 B 도 묻는다.
    answers_b = "B\nplmhub\n/mnt/exchange/cad\n\n10.0.0.1\n\n\nops\n\n"
    out_b = subprocess.run(
        ["bash", str(bundle / "deploy.sh"), "setup", "--plan"],
        cwd=bundle,
        env={**env, "SELF_IP": "10.0.0.2"},
        input=answers_b,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "이름 · 포트 · 확장은 A 의 설정을 그대로" in out_b
    assert "대기(B) 10.0.0.2 — 주 A 10.0.0.1" in out_b and "db-standby" in out_b
    # 이상한 slug 는 계획 전에 막는다.
    bad = subprocess.run(
        ["bash", str(bundle / "deploy.sh"), "setup", "--plan"],
        cwd=bundle,
        env=env,
        input="A\nPLM Hub\n",
        capture_output=True,
        text=True,
    )
    assert bad.returncode != 0 and "소문자" in bad.stderr


def test_setup_yes_는_묻지_않고_env_로_간다(bundle: Path, tmp_path: Path) -> None:
    """**원격 자동 설치에는 TTY 가 없다.** `--yes` 는 env 로 준 값으로 같은 계획을 만든다 —
    운영 첫 설치에서 setup 이 TTY 를 요구해 prepare + install 로 돌아가야 했다(2026-10-05).
    역할만은 기본값이 없다: 단독 서버가 이중화 주(A)로 깔리면 안 된다."""
    env = {
        **os.environ,
        "OPERATOR": "ops",
        "ETC": str(tmp_path / "etc"),
        "SELF_IP": "10.0.0.1",
        "SETUP_ROLE": "1",
        "APP_SLUG": "plmhub",
        "APP_NAME": "PLM 기준정보",
        "APP_PORT": "8050",
        "DOE_ROOT_HOST_DIR": "/mnt/exchange/cad",
    }

    def setup(given: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(bundle / "deploy.sh"), "setup", "--yes", "--plan"],
            cwd=bundle,
            env=given,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )

    done = setup(env)
    assert done.returncode == 0, done.stderr
    assert "PLM 기준정보 (plmhub) · 포트 8050" in done.stdout
    assert "이 서버  : 단독" in done.stdout
    assert "CAD /mnt/exchange/cad" in done.stdout
    no_role = setup({key: value for key, value in env.items() if key != "SETUP_ROLE"})
    assert no_role.returncode != 0 and "SETUP_ROLE" in no_role.stderr


# --- HWAX 포털에 붙이기(`sync_env_portal`, ADR 0009) ----------------------------------


def _sync_portal(env_file: Path, **env: str) -> str:
    """`sync_env_portal` 만 떼어 돌린다 — install · update 는 root 와 SIF 가 있어야 해서.
    떼어 내는 것은 그 함수와 그것이 부르는 둘(`sed_escape` · `env_file_set`)."""
    script = (DEPLOY / "deploy.sh").read_text(encoding="utf-8").splitlines()
    pieces: list[str] = [next(line for line in script if line.startswith("PORTAL_ENV_KEYS="))]
    for name in ("sed_escape", "env_file_set", "sync_env_portal"):
        start = next(i for i, line in enumerate(script) if line.startswith(f"{name}() {{"))
        end = start if script[start].rstrip().endswith("}") else script.index("}", start)
        pieces.extend(script[start : end + 1])
    program = "\n".join(
        ["set -euo pipefail", 'info() { echo "==> $*"; }', *pieces, "sync_env_portal"]
    )
    got = subprocess.run(
        ["bash", "-c", program],
        env={
            "PATH": os.environ["PATH"],
            "ENV_FILE": str(env_file),
            "APP_SLUG": "testplatform",
            **env,
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return got.stdout


def _values(env_file: Path) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            found.setdefault(key, []).append(value)
    return found


def test_포털_설정은_준_것만_env_에_적고_접두어를_더한다(tmp_path: Path) -> None:
    """`sudo PORTAL_JWKS_URL=… PORTAL_LAUNCH_URL=… ./deploy.sh update` — 예시의 주석 선언을
    살려 그 자리에 적고, 포털 nginx 가 /<id>/ 를 벗겨 넘기므로 접두어 · 프록시 믿기를
    더한다."""
    env_file = tmp_path / ".env"
    shutil.copy(DEPLOY / ".env.production.example", env_file)
    jwks = "http://portal.example:8088/.well-known/jwks.json"
    launch = "https://portal.example/launch/testplatform"
    _sync_portal(env_file, PORTAL_JWKS_URL=jwks, PORTAL_LAUNCH_URL=launch)
    values = _values(env_file)
    assert values["PORTAL_JWKS_URL"] == [jwks]
    assert values["PORTAL_LAUNCH_URL"] == [launch]
    assert values["PUBLIC_PATH"] == ["/testplatform"]
    assert values["TRUST_PROXY"] == ["true"]
    assert "PORTAL_AUDIENCE" not in values  # 안 준 것은 안 적는다(비우면 slug)

    # 두 번 돌려도 한 줄씩이다.
    _sync_portal(env_file, PORTAL_JWKS_URL=jwks)
    assert _values(env_file)["PORTAL_JWKS_URL"] == [jwks]


def test_포털_설정을_안_주면_env_를_건드리지_않는다(tmp_path: Path) -> None:
    """손으로 고친 `.env` 를 다음 update 가 지우지 않는다 — 접두어도 포털 id 에 맞춰 고친
    그대로."""
    env_file = tmp_path / ".env"
    before = (
        "APP_SLUG=testplatform\nPORTAL_JWKS_URL=http://hand/.well-known/jwks.json\n"
        "PUBLIC_PATH=/hwaxapp"
    )
    env_file.write_text(before, encoding="utf-8")
    _sync_portal(env_file)
    assert env_file.read_text(encoding="utf-8") == before

    # 하나만 바꿔도 손으로 적은 접두어는 그대로다(끝 개행이 없던 파일에 이어 붙이지 않는다).
    _sync_portal(env_file, PORTAL_LAUNCH_URL="https://portal.example/launch/hwaxapp")
    values = _values(env_file)
    assert values["PUBLIC_PATH"] == ["/hwaxapp"]
    assert values["PORTAL_LAUNCH_URL"] == ["https://portal.example/launch/hwaxapp"]
    assert values["TRUST_PROXY"] == ["true"]


def test_빈_값을_주면_포털_로그인을_끈다(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("PORTAL_JWKS_URL=http://old/.well-known/jwks.json\n", encoding="utf-8")
    _sync_portal(env_file, PORTAL_JWKS_URL="")
    values = _values(env_file)
    assert values["PORTAL_JWKS_URL"] == [""]
    assert "PUBLIC_PATH" not in values  # 끄는 길에 접두어를 더하지 않는다


# --- HWAX 포털 연동 요청서(`deploy.sh hwax-request`, ADR 0010) --------------------------


def _hwax_request(
    bundle: Path, tmp_path: Path, slug: str, *, port: int, **env: str
) -> tuple[str, Path, Path]:
    """그 인스턴스의 요청서를 만든다 — (화면에 찍힌 것, 요청서, .env). 운영 계정으로 root
    없이."""
    install = tmp_path / slug
    install.mkdir(exist_ok=True)
    env_file = Path(env.get("DATA_DIR", str(install))) / ".env"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    if not env_file.exists():
        # 설치가 만든 .env 의 모양 — 예시의 주석 선언(`# HEAX_SSO_SECRET=`)이 그 자리에 있다.
        shutil.copy(DEPLOY / ".env.production.example", env_file)
    got = subprocess.run(
        ["bash", str(bundle / "deploy.sh"), "hwax-request"],
        cwd=bundle,
        env={
            **os.environ,
            "OPERATOR": getpass.getuser(),
            "INSTALL_DIR": str(install),
            "ETC": str(tmp_path / "etc"),
            "APP_SLUG": slug,
            "APP_PORT": str(port),
            **env,
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return got.stdout + got.stderr, install / "HWAX-연동요청서.md", env_file


def _secret(env_file: Path) -> str:
    return _values(env_file)["HEAX_SSO_SECRET"][-1]


def test_요청서는_인스턴스의_값으로_채우고_자리를_안_남긴다(
    bundle: Path, tmp_path: Path
) -> None:
    """같은 코드의 인스턴스 둘 — slug · 이름 · 포트 · 접두가 각자의 것으로 들어가고, 틀의 자리
    (`{{…}}`)와 틀 설명 상자는 남지 않는다."""
    shown, first, _ = _hwax_request(
        bundle, tmp_path, "vibrobay", port=8070, APP_NAME="Vibro Bay"
    )
    _, second, _ = _hwax_request(
        bundle,
        tmp_path,
        "thermalbay",
        port=8090,
        APP_NAME="Thermal Bay",
        APP_TAGLINE="열 & 유동 | 해석",
    )
    for doc, slug, prefix, app, mcp, other in (
        (first, "vibrobay", "VIBROBAY", 8070, 8072, "thermalbay"),
        (second, "thermalbay", "THERMALBAY", 8090, 8092, "vibrobay"),
    ):
        text = doc.read_text(encoding="utf-8")
        assert "{{" not in text and "}}" not in text, re.findall(r"\{\{\w*\}\}", text)
        assert "<!-- 틀" not in text and "이 파일은 틀" not in text
        assert f"{slug}=http://<A 주소>:{app}/" in text  # 화면 라우트(끝 / = STRIP)
        assert f'"url": "http://<A 주소>:{mcp}/mcp"' in text  # 게이트웨이 백엔드
        assert f"{slug}:{prefix}" in text and f"{prefix}_SSO_SECRET" in text
        assert f"{prefix}_SSO_URL=http://<A 주소>:{app}/api/auth/sso" in text
        assert f"audience: {slug}" in text and f"url: /{slug}/api/auth/portal-callback" in text
        assert f"gateway: [{slug}]" in text
        assert other not in text and str(app + 20) not in text
    # 이름 · 소개에 sed 가 뜻으로 읽는 글자(& |)가 있어도 그대로 들어간다.
    assert "tagline: 열 & 유동 | 해석" in second.read_text(encoding="utf-8")
    assert str(first) in shown


def test_위임_비밀은_env_에만_있고_요청서와_화면에_없다(bundle: Path, tmp_path: Path) -> None:
    """비밀이 없으면 만들어 `.env` 에 적는다(한 번만 — 이미 포털에 전한 값을 바꾸면 위임이 전부
    401 이다). 요청서는 메일 · 메신저로 돈다 — 비밀도 내부 주소도 거기 없다."""
    ha = {**HA_ENV, "DATA_DIR": str(tmp_path / "data" / "vibrobay")}
    shown, doc, env_file = _hwax_request(bundle, tmp_path, "vibrobay", port=8070, **ha)
    secret = _secret(env_file)
    assert re.fullmatch(r"[0-9a-f]{64}", secret)
    # 예시의 주석 선언을 살려 그 자리에 적었다 — 한 줄뿐이다.
    assert _values(env_file)["HEAX_SSO_SECRET"] == [secret]
    assert "restart" in shown  # 새 비밀은 앱이 다시 떠야 읽는다
    text = doc.read_text(encoding="utf-8")
    assert secret not in text and secret not in shown
    # 내부 주소는 파일에 없다(화면에는 따로 전할 것으로 찍힌다). 남는 것은 포털 박스 안의
    # 루프백뿐.
    assert "10.0.0.1" in shown and "10.0.0.2" in shown
    assert set(re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text)) <= {"127.0.0.1"}

    # 다시 만들어도 비밀은 그대로다.
    shown, _, _ = _hwax_request(bundle, tmp_path, "vibrobay", port=8070, **ha)
    assert _secret(env_file) == secret and _values(env_file)["HEAX_SSO_SECRET"] == [secret]
    assert "새로 만들어" not in shown


def test_요청서는_포털_호스트를_MCP_가_받을_Host_로_적는_명령을_보인다(
    bundle: Path, tmp_path: Path
) -> None:
    """포털 nginx 의 `<id>-mcp` 라우트(사용자 결정 2026-11-29 — SP ADR 0028 보강, 요청서
    3절)는 Host 에 포털 호스트를 싣는다 — 우리 MCP 가 받을 Host 에 없으면 421 · 403 이고,
    포털이 중계를 따로 둬야 한다. 요청서를 만들 때 이 설치에 맞는 명령(포털 호스트 ·
    게이트웨이가 부르는 서버 주소)을 보인다. **옛 호스트는 남긴다** — 포털이 그 길을 열기
    전에는 게이트웨이 · 직접 주소가 그것으로 붙는다."""
    ha = {**HA_ENV, "DATA_DIR": str(tmp_path / "data" / "vibrobay")}
    env_file = Path(ha["DATA_DIR"]) / ".env"
    env_file.parent.mkdir(parents=True)
    shutil.copy(DEPLOY / ".env.production.example", env_file)
    with env_file.open("a", encoding="utf-8") as out:
        out.write("PORTAL_LAUNCH_URL=https://portal.example/launch/vibrobay\n")
    want = "MCP_ALLOWED_HOSTS=portal.example,10.0.0.1:8072,10.0.0.2:8072"
    # 바깥에 열고 받을 Host 를 안 적었다 — 검사가 꺼져 있다고 말하고, 켜는 명령을 보인다.
    shown, _, _ = _hwax_request(
        bundle, tmp_path, "vibrobay", port=8070, MCP_HOST="0.0.0.0", **ha
    )
    assert "검사가 꺼져 있습니다" in shown and want in shown
    # 받을 Host 를 적었는데 포털 호스트가 없다 — 경고하고, 옛 것을 남긴 채 더하는 명령을
    # 보인다.
    shown, _, _ = _hwax_request(
        bundle,
        tmp_path,
        "vibrobay",
        port=8070,
        MCP_HOST="0.0.0.0",
        MCP_ALLOWED_HOSTS="10.0.0.1:8072",
        **ha,
    )
    assert "포털 호스트(portal.example)가 없습니다" in shown
    assert "MCP_ALLOWED_HOSTS=10.0.0.1:8072,portal.example" in shown
    # 이 서버 안에만 열렸으면 바인딩과 받을 Host 를 함께 고치는 명령이다.
    shown, _, _ = _hwax_request(
        bundle, tmp_path, "vibrobay", port=8070, MCP_HOST="127.0.0.1", **ha
    )
    assert f"MCP_HOST=0.0.0.0 {want}" in shown


def test_요청서의_위험_도구는_틀과_같다(bundle: Path, tmp_path: Path) -> None:
    """포털 담당이 `_INVOKE_DENY_EXACT` 에 넣을 목록이 채운 요청서에도 그대로 실린다(틀과
    서버의 목록이 같은지는 MCP 시험이 본다)."""
    _, doc, _ = _hwax_request(bundle, tmp_path, "vibrobay", port=8070)

    def listed(text: str) -> set[str]:
        start = text.index("<!-- 위험 도구: 시작 -->")
        end = text.index("<!-- 위험 도구: 끝 -->")
        return set(re.findall(r'"([a-z_]+)"', text[start:end]))

    template = listed(REQUEST_TEMPLATE.read_text(encoding="utf-8"))
    assert "job_cancel" in template
    assert listed(doc.read_text(encoding="utf-8")) == template


# --- 해석 워커 묶음(ADR 0012) — 그 서버를 재서 CPU · 메모리 상한 ------------------------


def test_워커는_한_묶음으로_서버를_재서_상한을_건다(bundle: Path, tmp_path: Path) -> None:
    """상한이 없던 때 운영 서버의 메모리가 바닥나 서버째 멈췄다(2026-10-23). 워커 전부가 한
    칸을 나눠 쓰고, 앱 · DB · 운영체제 몫(코어 max(2, 1/8) · 메모리 max(4 GB, 1/5))을 남긴다.
    스왑은 못 쓴다 — 스왑으로 버티는 동안 서버 전체가 멈춘 것과 같다."""
    etc = tmp_path / "etc"
    render(bundle, etc, HOST_CPUS="16", HOST_MEM_MB="65536")
    sliced = read(etc, "systemd/system/testplatform-workers.slice")
    assert "CPUQuota=1400%" in sliced
    assert "MemoryMax=52429M" in sliced  # 65536 - 13107(1/5)
    assert "MemorySwapMax=0" in sliced
    worker = read(etc, "systemd/system/testplatform-worker@.service")
    assert "Slice=testplatform-workers.slice" in worker and "Nice=10" in worker


def test_작은_서버에_워커가_많으면_권장_수를_말한다(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    done = render(bundle, etc, HOST_CPUS="4", HOST_MEM_MB="8192", WORKER_COUNT="4")
    said = done.stdout + done.stderr
    # 코어 4 - 2 = 2(한 해석 2코어 → 1개) · 메모리 8 - 4 GB(한 해석 4 GB → 1개).
    assert "권장 워커 수 1 개 이하" in said
    assert "WORKER_COUNT=1 ./deploy.sh update" in said


def _worker_env(install: Path, number: int, body: str) -> None:
    install.mkdir(parents=True, exist_ok=True)
    (install / f"worker-{number}.env").write_text(body, encoding="utf-8")


def test_STE_전용_워커는_권장_워커_수에_세지_않는다(bundle: Path, tmp_path: Path) -> None:
    """ADR 0020 — STE 만 집는 워커는 솔브 동안 STE 를 기다리기만 한다. 그 수를 한 줄로
    말한다."""
    install = tmp_path / "apps" / "testplatform"
    _worker_env(install, 1, "SIMULATION_SOLVERS=ansys\nSIMULATION_PLACES=local\n")
    for number in (2, 3, 4, 5):
        _worker_env(install, number, "SIMULATION_SOLVERS=calculix\nSIMULATION_PLACES=ste\n")
    etc = tmp_path / "etc"
    # 코어 4 · 메모리 8 GB 면 권장 1 개 — STE 전용 넷을 빼면 이 서버에서 푸는 워커는 하나다.
    quiet = render(
        bundle,
        etc,
        INSTALL_DIR=str(install),
        HOST_CPUS="4",
        HOST_MEM_MB="8192",
        WORKER_COUNT="5",
    )
    said = quiet.stdout + quiet.stderr
    assert "권장 워커 수 1 개 이하" in said
    assert "STE 전용 워커 4 개(worker-N.env 의 SIMULATION_PLACES=ste)는 권장 수에 세지" in said
    assert "이 서버에서 푸는 워커는 1 개입니다" in said
    assert "많습니다" not in said

    # 6 번은 파일이 없다 — 둘 다 집는 워커라 이 서버에서 푸는 워커로 센다.
    loud = render(
        bundle,
        etc,
        INSTALL_DIR=str(install),
        HOST_CPUS="4",
        HOST_MEM_MB="8192",
        WORKER_COUNT="6",
    )
    said = loud.stdout + loud.stderr
    assert "이 서버에서 푸는 워커 2 개는 이 서버에 많습니다" in said
    # 줄이면 번호가 큰 워커부터 내려간다 — STE 전용 워커를 뒤 번호에 두고 줄이라고 말한다.
    assert "worker-N.env 를 다시 나눠 STE 전용 워커를 뒤 번호에 둔 뒤 줄이세요" in said
    assert "WORKER_COUNT=5 ./deploy.sh update" in said


def test_STE_전용_워커가_없으면_권장_수의_말은_그대로다(bundle: Path, tmp_path: Path) -> None:
    """둘 다 집는 워커(`local,ste` · 빈 값)는 이 서버에서 푸는 워커다 — 옛 설치는 말이 같다."""
    install = tmp_path / "apps" / "testplatform"
    _worker_env(install, 1, "SIMULATION_PLACES=local,ste\n")
    _worker_env(install, 2, "SIMULATION_SOLVERS=calculix\n")
    etc = tmp_path / "etc"
    done = render(
        bundle,
        etc,
        INSTALL_DIR=str(install),
        HOST_CPUS="4",
        HOST_MEM_MB="8192",
        WORKER_COUNT="2",
    )
    said = done.stdout + done.stderr
    assert "STE 전용 워커" not in said
    assert "워커 2 개는 이 서버에 많습니다" in said
    assert "WORKER_COUNT=1 ./deploy.sh update" in said


def test_사람이_정한_상한은_기억한다(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(
        bundle,
        etc,
        HOST_CPUS="16",
        HOST_MEM_MB="65536",
        WORKER_MEMORY_MAX="40G",
        WORKER_CPU_PERCENT="1200",
    )
    sliced = read(etc, "systemd/system/testplatform-workers.slice")
    assert "MemoryMax=40G" in sliced and "CPUQuota=1200%" in sliced
    render(bundle, etc, HOST_CPUS="16", HOST_MEM_MB="65536")  # 다시 안 붙여도
    assert "MemoryMax=40G" in read(etc, "systemd/system/testplatform-workers.slice")


# --- 데이터 작업 워커 · 지표 타이머(온톨로지, ADR 0015) — 해석 묶음 밖의 제 칸 ---------


def test_데이터_워커는_해석_묶음_밖에서_제_칸을_쓴다(bundle: Path, tmp_path: Path) -> None:
    """묶음에 넣으면 솔버가 칸을 채운 동안 구독 · 일괄 입력이 기다리고, 이 워커가 메모리를
    늘리면 묶음 안의 솔버가 끊긴다. 그래서 앱 · DB · 운영체제 몫 안에서 코어 하나 · 그 몫의
    1/4 메모리."""
    etc = tmp_path / "etc"
    render(bundle, etc, HOST_CPUS="16", HOST_MEM_MB="65536")
    unit = read(etc, "systemd/system/testplatform-dataworker.service")
    assert "python -m app.data_worker" in unit
    assert "Slice=" not in unit
    assert "CPUQuota=100%" in unit
    assert "MemoryMax=3276M" in unit  # 13107(1/5) / 4
    assert "MemorySwapMax=0" in unit
    assert "@@" not in unit
    # 해석 워커의 묶음은 그대로 — 데이터 워커 몫을 빼지 않는다(남긴 몫 안에서 나눈다).
    assert "MemoryMax=52429M" in read(etc, "systemd/system/testplatform-workers.slice")


def _directives(unit: str) -> dict[str, str]:
    """유닛의 `키=값` 줄(주석 · 이어지는 ExecStart 줄은 뺀다) — 같은 키가 두 번이면 뒤의 것."""
    out: dict[str, str] = {}
    for line in unit.splitlines():
        if line.startswith(("#", " ")) or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key] = value
    return out


def test_웹도_메모리_상한을_유닛에_들고_넘쳐도_그_유닛만_죽는다(
    bundle: Path, tmp_path: Path
) -> None:
    """SP ADR 0105 §3.3 — 해석 워커(묶음) · 데이터 작업 워커(제 MemoryMax)는 이미 막혀 있었고
    웹만 상한이 없었다. 단독 운영은 PostgreSQL 이 같은 서버라, 웹 하나가 폭주하면 서버 전체의
    OOM killer 가 DB 를 고를 수 있었다. 유닛(cgroup) 안에서 넘치면 그 유닛 안의 것만 죽는다.
    비율(%)이라 서버 크기와 상관없이 렌더 그대로 쓰이고, 바꾸는 것은 드롭인
    (`systemctl edit`)이라 다음 배포가 되돌리지 않는다."""
    etc = tmp_path / "etc"
    render(bundle, etc, HOST_CPUS="16", HOST_MEM_MB="65536")
    app_text = read(etc, "systemd/system/testplatform.service")
    app = _directives(app_text)
    assert app.get("MemoryMax") == "50%"
    # 웹은 uvicorn 이 죽은 작업 프로세스 하나를 다시 띄운다 — 유닛째 멈추면 화면이 끊긴다.
    assert app.get("OOMPolicy") == "continue"
    assert "MemoryHigh" not in app  # 웹은 늦추지 않는다
    assert 0 < int(app.get("OOMScoreAdjust", "0")) < 500  # DB 보다 먼저, 해석 워커보다 나중
    # 바꾸는 길을 유닛이 스스로 말한다 — 유닛 파일을 고치면 다음 update 가 되돌린다.
    assert "systemctl edit" in app_text
    assert "@@" not in app_text
    # 해석 워커 · 데이터 작업 워커의 칸은 그대로다.
    worker = _directives(read(etc, "systemd/system/testplatform-worker@.service"))
    assert worker.get("Slice") == "testplatform-workers.slice"
    assert worker.get("OOMScoreAdjust") == "500"
    assert "MemoryMax=3276M" in read(etc, "systemd/system/testplatform-dataworker.service")


def test_작은_서버의_데이터_워커는_1G_를_받는다(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(bundle, etc, HOST_CPUS="4", HOST_MEM_MB="8192")
    unit = read(etc, "systemd/system/testplatform-dataworker.service")
    assert "MemoryMax=1024M" in unit  # 남긴 몫 4096 / 4


def test_사람이_정한_데이터_워커_상한은_기억한다(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(
        bundle,
        etc,
        HOST_CPUS="16",
        HOST_MEM_MB="65536",
        DATAWORKER_MEMORY_MAX="3G",
        DATAWORKER_CPU_PERCENT="200",
    )
    unit = read(etc, "systemd/system/testplatform-dataworker.service")
    assert "MemoryMax=3G" in unit and "CPUQuota=200%" in unit
    render(bundle, etc, HOST_CPUS="16", HOST_MEM_MB="65536")  # 다시 안 붙여도
    assert "MemoryMax=3G" in read(etc, "systemd/system/testplatform-dataworker.service")


def test_지표_타이머는_작업만_넣는다(bundle: Path, tmp_path: Path) -> None:
    etc = tmp_path / "etc"
    render(bundle, etc)
    unit = read(etc, "systemd/system/testplatform-metrics.service")
    assert "scripts/recompute_metrics.py --due" in unit
    assert "Type=oneshot" in unit and "@@" not in unit


def _check_secrets(env_file: Path, here: Path = DEPLOY) -> subprocess.CompletedProcess[str]:
    """`update_check_secrets` 만 떼어 돌린다 — update 는 root 와 SIF 가 있어야 해서. 그 함수는
    옆의 `env-check.sh --secrets` 를 부른다(규칙은 거기 하나)."""
    script = (DEPLOY / "deploy.sh").read_text(encoding="utf-8").splitlines()
    start = script.index("update_check_secrets() {")
    program = "\n".join(
        [
            "set -euo pipefail",
            'err()  { echo "오류: $*" >&2; exit 1; }',
            'warn() { echo "경고: $*" >&2; }',
            *script[start : script.index("}", start) + 1],
            "update_check_secrets",
        ]
    )
    return subprocess.run(
        [shutil.which("bash") or "bash", "-c", program],
        env={"PATH": os.environ["PATH"], "ENV_FILE": str(env_file), "HERE": str(here)},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_update_는_뜨지_않을_비밀이면_내리기_전에_멈추고_짧은_비밀은_경고만(
    tmp_path: Path,
) -> None:
    """누구나 아는 비밀(기본값 · 예시의 자리표)은 앱이 기동을 거부한다 — update 가 서비스를
    내리고 마이그레이션한 **뒤에** 알면 그동안 서비스가 내려가 있다. 짧은 값은 앱이 뜨므로
    경고만 한다(SP ADR 0105 §1.4)."""
    env_file = tmp_path / ".env"
    shutil.copy(DEPLOY / ".env.production.example", env_file)
    got = _check_secrets(env_file)
    assert got.returncode == 1, got.stderr
    assert "JWT_SECRET 이 예시의 자리표" in got.stderr
    assert "서비스는 그대로 돌고 있습니다" in got.stderr

    good = "x" * 64
    env_file.write_text(f"JWT_SECRET={good}\nHEAX_SSO_SECRET=REPLACE_ME\n", encoding="utf-8")
    got = _check_secrets(env_file)
    assert got.returncode == 1 and "HEAX_SSO_SECRET 이 예시의 자리표" in got.stderr

    env_file.write_text("JWT_SECRET=dev-only-insecure-secret-change-me\n", encoding="utf-8")
    got = _check_secrets(env_file)
    assert got.returncode == 1 and "JWT_SECRET 이 기본값" in got.stderr

    env_file.write_text("JWT_SECRET=secret\nHEAX_SSO_SECRET=short-gateway\n", encoding="utf-8")
    got = _check_secrets(env_file)
    assert got.returncode == 0, got.stderr
    assert "경고: JWT_SECRET 이 6자" in got.stderr and "HEAX_SSO_SECRET 이 13자" in got.stderr

    env_file.write_text(f"JWT_SECRET={good}\r\nHEAX_SSO_SECRET=\n", encoding="utf-8")
    got = _check_secrets(env_file)
    assert got.returncode == 0 and got.stderr == ""

    # 옆에 env-check.sh 가 없는 폴더에서 돌면 건너뛴다고 말하고 간다(앱의 기동 검사가 남는다).
    shutil.copy(DEPLOY / ".env.production.example", env_file)
    got = _check_secrets(env_file, here=tmp_path)
    assert got.returncode == 0 and "건너뜁니다" in got.stderr


def test_update_는_비밀을_서비스를_내리기_전에_본다() -> None:
    script = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    update = script[script.index("cmd_update() {") :]
    assert update.index("\n    update_check_secrets\n") < update.index(
        'systemctl stop "$SERVICE_NAME"'
    )
