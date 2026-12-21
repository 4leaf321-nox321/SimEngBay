"""배포 자산이 지키는 것들.

여기서 잡는 것은 전부 **돌려 보기 전에는 안 보인다.** 그리고 돌려 보는 자리는
대개 운영 서버다.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
DEPLOY = REPO / "deploy"


def _scripts() -> list[Path]:
    return sorted(DEPLOY.glob("*.sh")) if DEPLOY.exists() else []


def test_셸_스크립트는_실행_가능하고_shebang_이_있다() -> None:
    """**tar 는 실행 비트를 보존한다.** 번들을 푼 서버에서 `./deploy.sh` 가
    「Permission denied」 로 막히면, 그것은 배포를 시작하기도 전의 벽이다.
    """
    for path in _scripts():
        first = path.read_bytes().split(b"\n", 1)[0]
        assert first.startswith(b"#!"), f"{path.name} 에 shebang 이 없습니다"
        assert b"bash" in first, f"{path.name} 은 bash 로 실행돼야 합니다: {first!r}"
        if os.name != "nt":  # pragma: no cover - Windows 체크아웃에서는 못 본다
            mode = path.stat().st_mode
            assert mode & stat.S_IXUSR, f"{path.name} 에 실행 비트가 없습니다"


def test_셸_스크립트는_엄격_모드로_돈다() -> None:
    """`set -euo pipefail` 이 없으면 **중간 단계가 실패해도 다음 줄이 그냥 돈다.**

    배포에서 그것은 「마이그레이션은 실패했는데 서비스는 새 코드로 재시작된」
    상태를 만들고, 화면은 500 을 내면서 원인을 말하지 않는다.
    """
    for path in _scripts():
        head = path.read_text(encoding="utf-8")[:2000]
        assert "set -euo pipefail" in head, f"{path.name} 에 set -euo pipefail 이 없습니다"


def test_배포_스크립트가_번들에_함께_담긴다() -> None:
    """**서버가 tar 하나만 받는 환경이어도 그다음 배포가 돌아야 한다.**

    빠뜨리면 첫 배포에 저장소를 클론하는 수밖에 없고, 폐쇄망에는 그 길이 없다.
    """
    builder = DEPLOY / "build_bundle.sh"
    if not builder.exists():  # pragma: no cover - 배포 자산을 뺀 설치
        return
    text = builder.read_text(encoding="utf-8")
    # 백업·복구가 여기 있는 이유: README 가 번들 안에서 `./backup.sh` 를 시킨다.
    # 없으면 그 사실은 **백업이 필요해진 날**에야 드러나고, SSH 로만 닿는 서버에서
    # 「저장소에서 마저 가져오기」 는 성립하지 않는다.
    for name in (
        "deploy.sh",
        "backup.sh",
        "restore.sh",
        "app.service.template",
        ".env.production.example",
    ):
        assert name in text, f"{name} 이 번들에 안 담깁니다 (build_bundle.sh)"


def test_번들이_약속한_파일이_실제로_담긴다() -> None:
    """**README 가 번들 안에서 시키는 명령은 번들 안에 있어야 한다.**

    `README_OPERATOR.md` 는 번들에 함께 들어가 「`ls` 하면 이것들이 보인다」 고
    적는다. 그 목록과 `build_bundle.sh` 가 실제로 담는 것이 어긋나면, 운영자는
    **없는 스크립트를 치게 된다** — 그리고 그 자리는 대개 서버에 SSH 로 붙어 있는
    자리다.
    """
    builder = DEPLOY / "build_bundle.sh"
    readme = DEPLOY / "README_OPERATOR.md"
    if not builder.exists() or not readme.exists():  # pragma: no cover
        return

    built = builder.read_text(encoding="utf-8")
    promised = readme.read_text(encoding="utf-8").split("---", 1)[0]

    for name in (
        "deploy.sh",
        "backup.sh",
        "restore.sh",
        "app.sif",
        "BUILD_INFO",
    ):
        if name in promised:
            assert name in built or name == "app.sif", (
                f"README 는 번들에 {name} 이 있다고 적는데 build_bundle.sh 는 안 담습니다"
            )


def test_셸_스크립트에_CRLF_가_없다() -> None:
    """**줄바꿈 하나가 배포를 시작도 못 하게 만든다.**

    Windows 의 Git 은 `core.autocrlf=true` 가 기본이라, 그 기계에서 클론하면 셸
    스크립트가 CRLF 로 체크아웃된다. 그 파일이 리눅스 서버에 닿으면:

        -bash: ./deploy.sh: /usr/bin/env bash^M: bad interpreter: No such file or directory

    파일은 있고, 실행 비트도 있고, 눈으로 보면 멀쩡하다. `.gitattributes` 가
    막지만 **막혔는지 확인하는 자리**가 따로 있어야 한다 — 설정은 언젠가 빠진다.
    """
    for path in _scripts():
        assert b"\r\n" not in path.read_bytes(), (
            f"{path.name} 에 CRLF 가 있습니다. .gitattributes 를 확인하고 "
            "`dos2unix` 또는 재체크아웃 하세요 — 서버에서 bad interpreter 로 죽습니다"
        )


def test_줄바꿈을_저장소가_정한다() -> None:
    """`.gitattributes` 가 없으면 줄바꿈이 **클론한 사람의 설정**에서 정해진다.

    그러면 같은 커밋이 기계마다 다른 파일로 체크아웃되고, 그 차이는 리뷰에
    안 보인다.
    """
    attrs = REPO / ".gitattributes"
    assert attrs.exists(), ".gitattributes 가 없습니다 (Windows 클론에서 CRLF 가 섞입니다)"
    text = attrs.read_text(encoding="utf-8")
    assert "eol=lf" in text, ".gitattributes 가 LF 를 강제하지 않습니다"
    assert "*.sh" in text, ".gitattributes 가 셸 스크립트를 짚지 않습니다"


def test_태그를_밀면_번들이_나온다() -> None:
    """**번들을 만들 자리가 저장소 안에 있어야 한다.**

    `build_bundle.sh` 는 리눅스 · apptainer · npm 을 요구한다. 저장소를 받는
    기계가 Windows 라면 그 기계에서는 만들 수 없다 — Apptainer 는 Windows
    네이티브 빌드가 없다. 그 자리가 비어 있으면 **배포 경로가 통째로 끊긴다.**
    """
    release = REPO / ".github" / "workflows" / "release.yml"
    if not (REPO / ".github").exists():  # pragma: no cover - CI 자산을 뺀 포크
        return
    assert release.exists(), "태그 릴리스 워크플로가 없습니다 (.github/workflows/release.yml)"

    text = release.read_text(encoding="utf-8")
    assert "build_bundle.sh" in text, "릴리스가 번들을 안 만듭니다"
    assert "gh release create" in text, "릴리스가 산출물을 안 올립니다"
    # **검증을 통과해야 나간다.** 안 그러면 아무도 안 돌려 본 코드가 tar 로 나가고,
    # 깨졌다는 사실은 운영 서버에서 드러난다.
    assert "needs: verify" in text, "릴리스가 검증을 안 기다립니다"
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "workflow_call" in ci, "ci.yml 을 릴리스에서 불러 쓸 수 없습니다"


def test_번들이_자기가_무슨_플랫폼인지_말한다() -> None:
    """`deploy.sh` 가 DB 이름·포트·유닛 이름을 BUILD_INFO 에서 읽는다.

    배포 스크립트에 제품 이름을 박아 두면 포크할 때 바꿀 자리가 하나 더 늘고,
    **안 바꾸면 두 플랫폼이 같은 DB 와 같은 systemd 유닛을 쓴다** — 나중 배포가
    앞의 것을 그대로 지우고, 그 사실은 아무 데도 안 적힌다.
    """
    builder = DEPLOY / "build_bundle.sh"
    installer = DEPLOY / "deploy.sh"
    if not builder.exists() or not installer.exists():  # pragma: no cover
        return

    written = builder.read_text(encoding="utf-8")
    for key in ("app_name=", "app_slug=", "port=", "mcp_port=", "version="):
        assert key in written, f"build_bundle.sh 가 BUILD_INFO 에 {key} 를 안 씁니다"

    read = installer.read_text(encoding="utf-8")
    for key in ("app_name", "app_slug", "port", "mcp_port"):
        assert f"bundle {key}" in read, f"deploy.sh 가 {key} 를 안 읽습니다"


def test_배포_자산에_플랫폼_이름을_박지_않는다() -> None:
    """포크할 때 바꿀 자리를 늘리지 않는다.

    문서(`README_OPERATOR.md`)는 예외다 — 거기서는 `<slug>` 자리표시자를 쓴다.
    검사하는 것은 **동작에 쓰이는 스크립트와 유닛 템플릿**이다.
    """
    from app.branding import DEFAULT_APP_NAME, DEFAULT_APP_SLUG

    targets = [*_scripts(), *DEPLOY.glob("*.template")]
    offenders = []
    for path in targets:
        text = path.read_text(encoding="utf-8")
        if DEFAULT_APP_SLUG in text or DEFAULT_APP_NAME in text:
            offenders.append(path.name)
    assert not offenders, (
        "배포 자산에 플랫폼 이름이 박혔습니다(포크하면 두 플랫폼이 겹칩니다): "
        + ", ".join(offenders)
    )


def test_bind_mount_대상이_이미지에_있다() -> None:
    """**마운트 대상은 이미지 안에 미리 있어야 한다.**

    없으면 마운트가 조용히 엉뚱한 데 붙거나 실패하고, 그 사실은 **파일을 쓰는
    순간**에야 드러난다 — 그리고 그 오류는 그 기능을 쓰는 사람에게만 보인다.
    """
    definition = DEPLOY / "apptainer.def"
    unit = DEPLOY / "app.service.template"
    if not definition.exists() or not unit.exists():  # pragma: no cover
        return

    def_text = definition.read_text(encoding="utf-8")
    unit_text = unit.read_text(encoding="utf-8")

    # 유닛이 --bind 로 넣는 컨테이너 쪽 경로를 모은다.
    wanted = set()
    for line in unit_text.splitlines():
        if "--bind" not in line:
            continue
        spec = line.split("--bind", 1)[1].strip().rstrip("\\").strip()
        parts = spec.split(":")
        if len(parts) >= 2:
            wanted.add(parts[1])

    for target in sorted(wanted):
        if target.endswith(".env"):
            # 파일 마운트는 이미지 안의 파일을 덮으므로 mkdir 대상이 아니다.
            continue
        assert "mkdir -p" in def_text and target in def_text, (
            f"{target} 이 apptainer.def 의 %post 에서 안 만들어집니다"
        )


# --- apptainer 를 까는 길 ------------------------------------------------------------
#
# apptainer 는 우분투 기본 저장소에 없다. `prepare` 가 PPA 없이 `apt-get install apptainer`
# 를 부르던 v0.1.0 은 새 서버에서 「Unable to locate package」 로 멈췄다 — 그리고 그것은
# **운영 서버에 SSH 로 붙어 있는 자리**에서만 드러난다. 그래서 그 길을 가짜 명령으로 돌려 본다.


def _piece(text: str, name: str) -> str:
    """deploy.sh 에서 함수 하나를 꺼낸다 — 스크립트 전체는 root·BUILD_INFO 를 요구한다."""
    one_line = re.search(rf"^{name}\(\)\s*\{{[^\n]*\}}$", text, re.M)
    if one_line:
        return one_line.group(0)
    # 여는 괄호 뒤의 주석(`ensure_vector_package() {  # $1 = …`)도 받는다.
    block = re.search(rf"^{name}\(\)\s*\{{[^\n]*\n.*?^\}}$", text, re.M | re.S)
    assert block, f"deploy.sh 에 {name} 이 없습니다"
    return block.group(0)


def _stub(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


def _ensure_apptainer(
    tmp_path: Path,
    *,
    installed: bool = False,
    candidate: str = "(none)",
    os_id: str = "ubuntu",
    ppa_reachable: bool = True,
    bundled: bool = False,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    constants = [
        line
        for line in text.splitlines()
        if line.startswith(("APPTAINER_PPA=", "APPTAINER_DOCS=", "APPTAINER_DEBS="))
    ]
    pieces = [
        _piece(text, name) for name in ("err", "info", "warn", "os_id", "ensure_apptainer")
    ]

    bin_dir = tmp_path / "bin"
    tools = tmp_path / "tools"
    bin_dir.mkdir()
    tools.mkdir()
    # **진짜 apptainer 가 PATH 에 섞이면 안 된다**(이 PC·CI 에는 깔려 있다).
    # 쓰는 도구만 옮긴다.
    for tool in ("sed", "grep", "tr", "chmod", "cat"):
        found = shutil.which(tool)
        assert found, f"{tool} 이 없습니다"
        (tools / tool).symlink_to(found)
    log = tmp_path / "calls.log"
    fake_apptainer = "#!/bin/sh\necho apptainer version 1.5.3\n"
    if installed:
        _stub(bin_dir / "apptainer", "echo apptainer version 1.5.3\n")
    _stub(
        bin_dir / "apt-cache",
        f'printf "apptainer:\\n  Installed: (none)\\n  Candidate: {candidate}\\n"\n',
    )
    # apt-get install ... apptainer 가 불리면 「깔린」 것으로 만든다.
    _stub(
        bin_dir / "apt-get",
        f'echo "apt-get $*" >> "{log}"\n'
        f'case "$*" in *" apptainer"*|*apptainer_*.deb*) '
        f"printf '{fake_apptainer}' > \"{bin_dir}/apptainer\"; "
        f'chmod +x "{bin_dir}/apptainer";; esac\n',
    )
    # 번들에 동봉한 .deb — 있으면 ensure_apptainer 가 이것을 1순위로 깐다.
    here = tmp_path / "bundle"
    here.mkdir()
    if bundled:
        (here / "apptainer_debs").mkdir()
        (here / "apptainer_debs" / "apptainer_1.5.3-1~noble_amd64.deb").write_bytes(b"deb")
    _stub(
        bin_dir / "add-apt-repository",
        f'echo "add-apt-repository $*" >> "{log}"\nexit {0 if ppa_reachable else 1}\n',
    )
    os_release = tmp_path / "os-release"
    os_release.write_text(
        f'NAME="Test"\nID={os_id}\nVERSION="99 (os-release)"\n', encoding="utf-8"
    )

    script = "set -euo pipefail\n" + "\n".join([*constants, *pieces]) + "\nensure_apptainer\n"
    done = subprocess.run(
        # PATH 를 가짜 명령 자리로 좁히므로 bash 자신은 절대 경로로 부른다.
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:{tools}", "OS_RELEASE": str(os_release), "HERE": str(here)},
        capture_output=True,
        text=True,
        timeout=30,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls


_no_bash = pytest.mark.skipif(
    shutil.which("bash") is None or os.name == "nt", reason="bash 가 있는 리눅스에서만"
)


@_no_bash
def test_STE_전용_워커는_worker_env_의_풀_곳으로_센다(tmp_path: Path) -> None:
    """권장 워커 수에서 빼는 워커(ADR 0020) — `SIMULATION_PLACES` 가 `ste` 뿐인 워커.
    systemd 가 읽는 대로 읽는다: 같은 이름이면 마지막 줄, 따옴표 · 빈칸 · CR(Windows 에서 쓴
    파일)은 빼고, `#` 줄은 주석이다. 파일이 없거나 비었으면 둘 다 집는 워커다."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    pieces = [_piece(text, name) for name in ("worker_env_get", "ste_only_workers")]
    install = tmp_path / "install"
    install.mkdir()
    files = {
        1: "SIMULATION_PLACES=ste\n",  # 센다
        2: 'SIMULATION_SOLVERS=calculix\r\nSIMULATION_PLACES = "ste"\r\n',  # 센다
        3: "SIMULATION_PLACES=local,ste\n",
        4: "SIMULATION_PLACES=ste\nSIMULATION_PLACES=local\n",
        5: "# SIMULATION_PLACES=ste\nSIMULATION_SOLVERS=calculix\n",
        6: "SIMULATION_PLACES=ste,\n",  # 센다
        8: "SIMULATION_PLACES='ste'\n",  # 센다 — 7 번은 파일이 없다
        9: "SIMULATION_PLACES=\n",
    }
    for number, body in files.items():
        (install / f"worker-{number}.env").write_text(body, encoding="utf-8")
    script = "set -euo pipefail\n" + "\n".join(pieces) + "\nste_only_workers\n"
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env={
            "PATH": os.environ.get("PATH", ""),
            "INSTALL_DIR": str(install),
            "WORKER_COUNT": "9",
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "4"


def test_워커_유닛_템플릿이_STE_전용_워커를_보여_준다() -> None:
    """운영자가 템플릿 주석을 보고 쓴다 — STE 로 푸는 작업은 CalculiX 뿐이라 둘을 함께
    적는다."""
    template = (DEPLOY / "worker.service.template").read_text(encoding="utf-8")
    assert "SIMULATION_SOLVERS=calculix\\nSIMULATION_PLACES=ste" in template
    assert "SIMULATION_PLACES=local" in template
    guide = (DEPLOY / "README_OPERATOR.md").read_text(encoding="utf-8")
    assert "#### STE 전용 워커" in guide


def test_prepare_는_apptainer_를_기본_저장소에서_바로_찾지_않는다() -> None:
    """패키지 목록에 apptainer 를 넣으면 새 우분투 서버에서 apt 가 통째로 실패한다."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    prepare = _piece(text, "cmd_prepare")
    installs = [line for line in prepare.splitlines() if "postgresql-contrib" in line]
    assert installs and all("apptainer" not in line for line in installs)
    assert "ensure_apptainer" in prepare
    assert "ppa:apptainer/ppa" in text


@_no_bash
def test_이미_깔려_있으면_아무것도_안_한다(tmp_path: Path) -> None:
    done, calls = _ensure_apptainer(tmp_path, installed=True)
    assert done.returncode == 0, done.stderr
    assert calls == []


@_no_bash
def test_번들에_deb_가_있으면_그것을_먼저_깐다(tmp_path: Path) -> None:
    """폐쇄망 — PPA 도 저장소도 안 닿는다. 사람이 .deb 를 구해 오지 않게 번들이 들고 간다."""
    done, calls = _ensure_apptainer(tmp_path, bundled=True, ppa_reachable=False)
    assert done.returncode == 0, done.stderr
    assert any("install" in one and "apptainer_debs/" in one for one in calls)
    assert not any(one.startswith("add-apt-repository") for one in calls)
    assert "apptainer version" in done.stdout


def test_번들이_apptainer_deb_를_동봉한다() -> None:
    """build_bundle.sh 가 빌드 머신에서 받아 넣고(PPA 가 잠깐 멎어도 세 번까지 — SP v0.4.96 의
    번들이 그 한 번에 .deb 없이 섰다), deploy.sh 가 그 폴더를 본다."""
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    installer = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    assert 'fetch_debs "$STAGE/apptainer_debs" apptainer' in builder
    assert "for attempt in 1 2 3" in _piece(builder, "fetch_debs")
    assert 'apt-get download "$@"' in _piece(builder, "fetch_debs")
    assert "apptainer_debs" in _piece(installer, "ensure_apptainer")


@_no_bash
def test_우분투면_공식_PPA_를_더해_깐다(tmp_path: Path) -> None:
    done, calls = _ensure_apptainer(tmp_path)
    assert done.returncode == 0, done.stderr
    ppa = next(i for i, one in enumerate(calls) if one.startswith("add-apt-repository"))
    assert "ppa:apptainer/ppa" in calls[ppa]
    # PPA 를 더한 **뒤에** 깐다.
    assert any("install" in one and " apptainer" in one for one in calls[ppa + 1 :])
    assert "apptainer version" in done.stdout


@_no_bash
def test_닿는_저장소에_있으면_PPA_를_더하지_않는다(tmp_path: Path) -> None:
    """사내 미러에 이미 있는 것을 굳이 바깥 PPA 로 받으러 가지 않는다."""
    done, calls = _ensure_apptainer(tmp_path, candidate="1.5.3-1~noble")
    assert done.returncode == 0, done.stderr
    assert not any(one.startswith("add-apt-repository") for one in calls)
    assert any("install" in one and " apptainer" in one for one in calls)


@_no_bash
def test_PPA_에_닿지_않으면_할_일을_말하고_멈춘다(tmp_path: Path) -> None:
    """폐쇄망 — **조용히 넘어가지 않고**, 무엇을 먼저 깔아야 하는지 말한다."""
    done, calls = _ensure_apptainer(tmp_path, ppa_reachable=False)
    assert done.returncode != 0
    assert ".deb" in done.stderr and "prepare" in done.stderr
    assert not any("install" in one and " apptainer" in one for one in calls)


@_no_bash
def test_우분투가_아니면_PPA_를_쓰지_않고_설치_안내를_준다(tmp_path: Path) -> None:
    done, calls = _ensure_apptainer(tmp_path, os_id="debian")
    assert done.returncode != 0
    assert "apptainer.org" in done.stderr
    assert not any(one.startswith("add-apt-repository") for one in calls)


def test_유닛_템플릿의_자리표시를_전부_채운다() -> None:
    """**안 채워진 자리표시는 systemd 유닛에 그대로 남는다.**

    `@@DOE_BIND@@` 같은 줄이 남으면 유닛이 아예 안 뜨고, journal 에는 「그런 명령이 없다」 만
    찍힌다 — 템플릿에 자리를 더하고 `deploy.sh` 를 안 고쳤다는 사실은 거기 안 적힌다.
    """
    script = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    for template in sorted(DEPLOY.glob("*.template")):
        for marker in set(re.findall(r"@@[A-Z_0-9]+@@", template.read_text(encoding="utf-8"))):
            name = marker.strip("@")
            assert name in script, (
                f"{template.name} 의 {marker} 를 deploy.sh 가 채우지 않습니다 — "
                f"그 줄이 유닛에 그대로 남아 서비스가 안 뜹니다"
            )


def test_apptainer_exec_는_backend_폴더에서_띄운다() -> None:
    """**`apptainer exec` 는 호스트의 작업 폴더에서 시작한다** — `run` 과 달리 이미지
    %runscript 의 `cd /opt/app/backend` 를 거치지 않는다. 그대로 `python -m app.…` 을 하면
    `app` 을 못 찾고 죽는다. v0.5.0 첫 운영 설치에서 워커가 그렇게 10초마다 다시 떴고,
    설치는 「완료」 였다.
    """
    for template in sorted(DEPLOY.glob("*.template")):
        text = template.read_text(encoding="utf-8")
        for block in re.findall(
            r"ExecStart=/usr/bin/apptainer exec.*?(?:\n\s*\n|\Z)", text, re.S
        ):
            assert "cd /opt/app/backend &&" in block or "--pwd /opt/app/backend" in block, (
                f"{template.name} 의 apptainer exec 가 /opt/app/backend 로 옮기지 않습니다"
            )
    script = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    for line in re.findall(r"^\s*in_container .*$", script, re.M):
        assert "cd /opt/app/backend &&" in line, line


@_no_bash
def test_한_번_준_CAD_폴더와_Ansys_는_다음_배포가_기억한다(tmp_path: Path) -> None:
    """**`update` 때 env 를 빠뜨려도 연결이 남아야 한다.**

    전에는 `DOE_ROOT_HOST_DIR` · `ANSYS_HOST_DIR` · `WORKER_COUNT` 를 기억하지 않아서, 그것을
    빠뜨린 `update` 가 유닛을 다시 그리며 bind 를 **조용히** 뺐다(워커는 1 개로 줄었다).
    증상은 며칠 뒤 「CAD 폴더에서 선택」 이 막히는 것이고 배포 로그에는 아무것도 안 남는다 —
    CompCore 가 같은 일을 겪고 instance 설정 파일에 기억하는 식으로 고쳤다(2026-10-04).
    """
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    for path in [DEPLOY / "deploy.sh", DEPLOY / "ha.sh", *DEPLOY.glob("*.template")]:
        shutil.copy(path, bundle / path.name)
    (bundle / "BUILD_INFO").write_text(
        "version=test\napp_name=SimEngBay\napp_slug=simengbay\n", encoding="utf-8"
    )
    etc = tmp_path / "etc"
    units = etc / "etc/systemd/system"
    base = {
        key: value
        for key, value in os.environ.items()
        if key not in {"DOE_ROOT_HOST_DIR", "ANSYS_HOST_DIR", "ANSYS_VERSION", "WORKER_COUNT"}
    }
    base |= {"OPERATOR": "seb", "ETC": str(etc), "APP_SLUG": "sebtest"}

    def render(**given: str) -> tuple[str, str, str]:
        shutil.rmtree(units, ignore_errors=True)
        subprocess.run(
            ["bash", "deploy.sh", "render"],
            cwd=bundle,
            env={**base, **given},
            check=True,
            capture_output=True,
            timeout=60,
        )
        return (
            (etc / "etc/platform-instances/sebtest.conf").read_text(encoding="utf-8"),
            (units / "sebtest.service").read_text(encoding="utf-8"),
            (units / "sebtest-worker@.service").read_text(encoding="utf-8"),
        )

    render(
        DOE_ROOT_HOST_DIR="/mnt/exchange/cad",
        ANSYS_HOST_DIR="/opt/ansys_inc",
        WORKER_COUNT="4",
    )
    conf, app, worker = render()  # update 처럼 — 아무것도 안 붙인다
    assert "DOE_ROOT_HOST_DIR=/mnt/exchange/cad" in conf
    assert "WORKER_COUNT=4" in conf
    assert "--bind /mnt/exchange/cad:/data/doe:ro" in app
    assert "--bind /mnt/exchange/cad:/data/doe:ro" in worker
    assert "--bind /opt/ansys_inc:/ansys_inc" in worker
    assert "AWP_ROOT252=" in worker

    # 바꿀 때는 새 값을 붙인다 — env 가 기억한 값을 이긴다.
    conf, app, _ = render(DOE_ROOT_HOST_DIR="/mnt/nas2/cad")
    assert "DOE_ROOT_HOST_DIR=/mnt/nas2/cad" in conf
    assert "--bind /mnt/nas2/cad:/data/doe:ro" in app


def test_문서는_env_를_sudo_뒤에_쓴다() -> None:
    """**`X=… sudo ./deploy.sh` 는 값이 버려진다** — 우분투 기본 sudo(`env_reset`)가 sudo
    앞의 env 를 지운다. 문서 · 안내 문구가 그 모양이면 운영자가 그대로 쳐도 스크립트에는
    「안 줬다」 로 보여, 기억한 값이나 기본값으로 **조용히** 진행한다(24.04 운영 서버에서
    확인, 2026-10-05). 잘못된 모양을 일부러 보여 주는 줄은 「조용히 버」 를 곁에 둔다.
    """
    assign = r"""[A-Z][A-Z0-9_]*=(?:"[^"\n]*"|'[^'\n]*'|<[^>\n]*>|[^\s`'"|;&\\]+)?"""
    before_sudo = re.compile(rf"(?<![\w$=/.-])(?:{assign}[ \t]+)+sudo(?=[ \t])")
    listed = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "*.md", "deploy/*"],
        capture_output=True,
        text=True,
        check=False,
    )
    if listed.returncode != 0:  # pragma: no cover - git 이 없는 체크아웃
        pytest.skip("git ls-files 를 못 읽었습니다")
    found = []
    for name in listed.stdout.splitlines():
        path = REPO / name
        if (
            path.suffix not in {".md", ".sh", ".template", ".bat", ".ps1"}
            or not path.is_file()
        ):
            continue
        text = re.sub(r"\\\n[ \t]*", " ", path.read_text(encoding="utf-8"))
        for match in before_sudo.finditer(text):
            if "조용히 버" in text[match.start() : match.end() + 200]:
                continue
            found.append(f"{name}: {match.group(0)} … → sudo {match.group(0)[:-4].strip()} …")
    assert not found, "env 를 sudo 뒤로 옮깁니다:\n" + "\n".join(found)


# --- pgvector — 온톨로지의 뜻 칸(0015 의 object_embeddings) ------------------------------
#
# 확장은 superuser 만 만든다 — 그래서 마이그레이션이 아니라 deploy.sh 가 postgres 계정으로
# 만든다. 대기 서버는 만들 수 없고(이중화의 갱신은 B 먼저), 폐쇄망은 번들의 .deb 로 깐다.
# 못 갖추면 마이그레이션 앞에서 멈춘다(갱신은 서비스를 내리기 전 — 옛 판이 그대로 돈다).
# SP 의 시험을 옮겼다.


def _vector_sql(text: str) -> str:
    found = re.search(r'^VECTOR_SQL=".*?"$', text, re.M | re.S)
    assert found, "deploy.sh 에 VECTOR_SQL 이 없습니다"
    return found.group(0)


def _ensure_vector(
    tmp_path: Path,
    *,
    package: bool = True,
    bundled: bool = False,
    apt_ok: bool = True,
    recovery: bool = False,
    primary_has: bool = True,
    version: str | None = "160004",
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    ha = (DEPLOY / "ha.sh").read_text(encoding="utf-8")
    pieces = [
        _piece(text, name)
        for name in (
            "err",
            "info",
            "warn",
            "apt_quiet",
            "ensure_vector_package",
            "ensure_vector",
        )
    ]
    pieces.append(_piece(ha, "pg_in_recovery"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    share = tmp_path / "share"
    control = share / "16" / "extension" / "vector.control"
    control.parent.mkdir(parents=True)
    if package:
        control.write_text("", encoding="utf-8")
    here = tmp_path / "bundle"
    (here / "pgvector_debs").mkdir(parents=True)
    if bundled:
        (here / "pgvector_debs" / "postgresql-16-pgvector_0.6.0-1_amd64.deb").write_bytes(
            b"deb"
        )
    log = tmp_path / "calls.log"
    answer_version = f"echo {version}" if version else "exit 2"
    has = "echo 0.6.0" if primary_has or not recovery else ":"
    _stub(
        bin_dir / "sudo",
        # SQL 이 여러 줄이라 한 줄로 적는다.
        f'echo "sudo $*" | tr "\\n" " " >> "{log}"; echo >> "{log}"\n'
        'case "$*" in\n'
        f"  *pg_is_in_recovery*) echo {'t' if recovery else 'f'} ;;\n"
        f"  *server_version_num*) {answer_version} ;;\n"
        f"  *extversion*) {has} ;;\n"
        "esac\n",
    )
    # 저장소 — 닿으면 깔린다. 번들의 .deb 는 apt 가 못 닿아도 dpkg 가 깐다.
    _stub(
        bin_dir / "apt-get",
        # 묻지 않게 불렸는지도 적는다.
        f'echo "apt-get $DEBIAN_FRONTEND:$NEEDRESTART_SUSPEND $*" >> "{log}"\n'
        + (f'touch "{control}"\n' if apt_ok else "exit 100\n"),
    )
    _stub(bin_dir / "dpkg", f'echo "dpkg $*" >> "{log}"\ntouch "{control}"\n')
    script = (
        "set -euo pipefail\nDB_NAME=appdb\n"
        f'HERE="{here}"\nPG_SHARE="{share}"\n{_vector_sql(text)}\n'
        + "\n".join(pieces)
        + "\nensure_vector\n"
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls


@_no_bash
def test_주_DB_에_pgvector_를_extensions_스키마로_만든다(tmp_path: Path) -> None:
    done, calls = _ensure_vector(tmp_path)
    assert done.returncode == 0, done.stderr
    made = [one for one in calls if "CREATE EXTENSION vector SCHEMA extensions" in one]
    assert made and "-d appdb" in made[0]
    assert "GRANT USAGE ON SCHEMA extensions TO PUBLIC" in made[0]
    assert not any(one.startswith("apt-get") for one in calls)
    assert "pgvector: 0.6.0" in done.stdout


@_no_bash
def test_폐쇄망이면_번들의_deb_로_깐다(tmp_path: Path) -> None:
    done, calls = _ensure_vector(tmp_path, package=False, bundled=True, apt_ok=False)
    assert done.returncode == 0, done.stderr
    assert any(
        one.startswith("dpkg -i") and "pgvector_debs/postgresql-16-pgvector_" in one
        for one in calls
    )


@_no_bash
def test_apt_는_묻지_않고_다른_서비스를_다시_띄우지_않는다(tmp_path: Path) -> None:
    """우분투 24.04 의 needrestart 는 패키지를 깔면 「어느 서비스를 다시 띄울까」 를 묻는다 —
    스크립트로 도는 갱신이 거기서 선다. 고르는 쪽(자동)은 그 서버의 PostgreSQL 을 다시 띄울 수
    있다."""
    done, calls = _ensure_vector(tmp_path, package=False)
    assert done.returncode == 0, done.stderr
    installs = [one for one in calls if one.startswith("apt-get")]
    assert installs and all(one.startswith("apt-get noninteractive:1 ") for one in installs)
    body = _piece((DEPLOY / "deploy.sh").read_text(encoding="utf-8"), "ensure_vector_package")
    assert "apt_quiet install" in body and "apt-get install" not in body


@_no_bash
def test_번들도_저장소도_없으면_할_일을_말하고_실패를_알린다(tmp_path: Path) -> None:
    """할 일을 말하고 1 — 갱신 · 설치는 `require_vector` 가 거기서 멈춘다."""
    done, calls = _ensure_vector(tmp_path, package=False, apt_ok=False)
    assert done.returncode != 0
    assert "apt-get download postgresql-16-pgvector" in done.stderr
    assert "sudo ./deploy.sh pgvector" in done.stderr
    assert not any("CREATE EXTENSION" in one for one in calls)


@_no_bash
def test_대기_서버는_패키지만_깔고_확장은_주의_갱신에_맡긴다(tmp_path: Path) -> None:
    """이중화의 갱신은 B(대기) 먼저다 — 대기는 확장을 못 만든다. 주에 아직 없어도 B 의 갱신은
    지나가고, A 의 갱신이 만들어 복제로 온다. 스크립트가 돌리는 갱신에 사람 손이 끼지
    않는다."""
    for primary_has, said in ((True, "복제로 왔다"), (False, "주 서버의 갱신이 만들어")):
        (tmp_path / str(primary_has)).mkdir()
        done, calls = _ensure_vector(
            tmp_path / str(primary_has), package=False, recovery=True, primary_has=primary_has
        )
        assert done.returncode == 0, done.stderr
        assert any(one.startswith("apt-get") and "pgvector" in one for one in calls)
        assert not any("CREATE EXTENSION vector" in one for one in calls)
        assert said in done.stdout


@_no_bash
def test_PostgreSQL_에_못_붙으면_거기서_할_일을_말한다(tmp_path: Path) -> None:
    """DB 가 다른 서버 — 그 서버에서 칠 한 줄을 주고 2(「이 서버에서는 모른다」 — 있는지는
    마이그레이션이 본다)."""
    done, calls = _ensure_vector(tmp_path, version=None)
    assert done.returncode == 2
    assert "CREATE EXTENSION IF NOT EXISTS vector SCHEMA extensions" in done.stderr
    assert not any(one.startswith(("apt-get", "dpkg")) for one in calls)


def test_갱신은_pgvector_를_못_갖추면_내리기_전에_멈춘다() -> None:
    """뜻 칸 표(0015)가 확장을 쓴다 — 내린 뒤 마이그레이션에서 멈추면 서비스가 꺼진 채 남는다.
    그래서 update 는 서비스를 **내리기 전에**, install · reset 은 마이그레이션 앞에서
    `require_vector`(못 갖추면 멈춤). prepare 는 경고하고 이어 간다(뒤의 apptainer)."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    update = _piece(text, "cmd_update")
    assert update.index("require_vector") < update.index('systemctl stop "$SERVICE_NAME"')
    for command in ("cmd_install", "cmd_reset"):
        body = _piece(text, command)
        assert body.index("require_vector") < body.index("run_migrations"), command
    for command in ("cmd_install", "cmd_update", "cmd_reset"):
        assert "ensure_vector ||" not in _piece(text, command), command
    prepare = _piece(text, "cmd_prepare")
    assert prepare.count('ensure_vector || warn "') == 1
    standby = prepare[: prepare.index("        ensure_apptainer\n")]
    assert 'ensure_vector_package "$PG_VERSION" || true' in standby
    # 따로 부를 때는 실패가 실패다.
    assert '    pgvector)       ensure_vector || err "' in text


@_no_bash
@pytest.mark.parametrize(
    ("rc", "stops", "said"),
    [(0, False, ""), (1, True, "멈춥니다"), (2, False, "확인하지 못했습니다")],
)
def test_require_vector_는_못_갖추면_멈추고_모르면_마이그레이션에_맡긴다(
    rc: int, stops: bool, said: str
) -> None:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    pieces = [_piece(text, name) for name in ("err", "info", "warn", "require_vector")]
    script = (
        "set -euo pipefail\n"
        + "\n".join(pieces)
        + f"\nensure_vector() {{ return {rc}; }}\nrequire_vector\necho 이어감\n"
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert (done.returncode != 0) is stops, done.stderr
    assert ("이어감" in done.stdout) is not stops
    assert said in done.stderr


def test_번들이_pgvector_deb_를_우분투_판으로_동봉한다() -> None:
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    assert "pgvector_debs" in builder
    # PGDG 만 뺀다 — 러너는 우분투 저장소를 미러 목록으로 가리켜 주소로는 못 고른다.
    assert "apt-cache madison" in builder and "$3 !~ /pgdg/" in builder
    assert "pgvector_debs" in _piece(
        (DEPLOY / "deploy.sh").read_text(encoding="utf-8"), "ensure_vector_package"
    )


def test_번들은_서버와_같은_우분투에서_만들고_deb_가_빠지면_멈춘다() -> None:
    """`ubuntu-latest` 가 26.04 로 바뀌자 서버(24.04)용 .deb 를 못 받아, 빌드는 경고만 하고
    .deb 없는 번들이 나갔다(v0.40.1 에 apptainer .deb 가 없다) — 폐쇄망 서버는 그것으로
    apptainer · pgvector 를 깐다."""
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    # 일 하나씩(들여쓰기 두 칸의 `<이름>:` 줄에서 자른다).
    jobs = re.split(r"\n  (?=[\w-]+:\s*\n)", release)
    build = next(job for job in jobs if "./deploy/build_bundle.sh" in job)
    assert "runs-on: ubuntu-24.04" in build
    assert "apptainer_debs/apptainer_" in build
    assert "pgvector_debs/postgresql-16-pgvector_" in build


def test_갱신은_데이터_워커도_내리고_마이그레이션한다() -> None:
    """옛 코드가 새 마이그레이션 위에서 작업을 집으면 안 된다 — 앱과 함께 내리고, 앱이 뜬 뒤
    다시 렌더해 띄운다. 초기화는 DB 를 지우기 전에 내린다(붙어 있으면 DROP DATABASE 가
    멈춘다)."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    update = _piece(text, "cmd_update")
    stop = update.index('systemctl stop "$DATAWORKER_SERVICE_NAME"')
    assert (
        update.index('systemctl stop "$SERVICE_NAME"') < stop < update.index("run_migrations")
    )
    assert update.index("health_check") < update.index("setup_dataworker")
    reset = _piece(text, "cmd_reset")
    drop = reset.index("DROP DATABASE IF EXISTS")
    assert reset.index('systemctl stop "${WORKER_SERVICE_NAME}@*"') < drop
    assert drop < reset.index("start_workers_again")
    assert reset.index('systemctl stop "$DATAWORKER_SERVICE_NAME"') < reset.index(
        "DROP DATABASE IF EXISTS"
    )
    assert "setup_dataworker" in _piece(text, "cmd_install")
    for command in ("cmd_install", "cmd_update"):
        assert "setup_metrics_timer" in _piece(text, command), command


def test_꺼_둔_데이터_워커는_갱신이_다시_켜지_않는다() -> None:
    """운영자가 끈(disable) 까닭(지도 계산이 서버를 버겁게 했다 등)이 갱신으로 되살아나면
    안 된다(SP ADR 0049). 처음 설치(유닛이 없던 때)만 켠다."""
    body = _piece((DEPLOY / "deploy.sh").read_text(encoding="utf-8"), "setup_dataworker")
    assert body.index('== "disabled"') < body.index(
        'systemctl enable "$DATAWORKER_SERVICE_NAME"'
    )
    assert "had_unit" in body


def test_유닛이_부르는_스크립트와_모듈이_있다() -> None:
    """옛 온톨로지 수신(`scripts/sync_ontology.py`)을 0015 와 함께 지웠는데 동기화 유닛이
    그것을 부르고 있었다 — 갱신 뒤 타이머가 5분마다 실패하고, 그것은 `journalctl` 에만
    남는다."""
    backend = REPO / "backend"
    missing = []
    for template in sorted(DEPLOY.glob("*.service.template")):
        text = template.read_text(encoding="utf-8")
        for script in re.findall(r"python (scripts/[\w/]+\.py)", text):
            if not (backend / script).is_file():
                missing.append(f"{template.name}: {script}")
        for module in re.findall(r"python -m (app(?:\.\w+)+)", text):
            path = backend / Path(*module.split("."))
            if not (path.with_suffix(".py").is_file() or (path / "__main__.py").is_file()):
                missing.append(f"{template.name}: -m {module}")
    assert not missing, "유닛이 없는 것을 부릅니다:\n" + "\n".join(missing)


def test_릴리스_본문은_번들의_판_기록이고_게시된_마지막_릴리스부터_센다() -> None:
    """판 기록(`CHANGES.md`)이 번들과 릴리스 본문에 같은 글로 간다. 출발점은 **게시된** 마지막
    릴리스다 — CI 가 떨어져 게시하지 못한 태그(v0.38.0)를 앞 판으로 세면 그 판의 변경이
    빠진다. 이력이 없으면(얕은 체크아웃) 「앞 릴리스를 몰라」 로 비므로 이력 전부를 받는다."""
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    jobs = re.split(r"\n  (?=[\w-]+:\s*\n)", release)
    build = next(job for job in jobs if "./deploy/build_bundle.sh" in job)
    assert "fetch-depth: 0" in build
    assert "gh release list" in build and "select(.isDraft | not)" in build
    assert "RELEASE_SINCE: ${{ steps.since.outputs.since }}" in build
    assert 'cat "$changes"' in build and " CHANGES.md " in build
    # 옮길 때 체크섬도 함께 — 본문의 scp 가 tar 만 옮기면 서버의 `sha256sum -c` 가 파일이 없다.
    assert "scp %s %s.sha256 " in build
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    assert 'release_notes.py notes --since "$since"' in builder
    assert '"$STAGE/CHANGES.md"' in builder


def test_정제_키트는_번들보다_먼저_만들어_이미지와_릴리스에_같은_파일로_간다() -> None:
    """서버 화면 「내 정보」 가 내려주는 키트와 릴리스의 zip 이 같은 파일이어야 한다 — 사내망은
    GitHub 에 못 닿아 서버에서 받는 길이 정본이다. 없으면 화면의 키트 단추가 안 선다."""
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    jobs = re.split(r"\n  (?=[\w-]+:\s*\n)", release)
    build = next(job for job in jobs if "./deploy/build_bundle.sh" in job)
    assert build.index("./deploy/build_pipeline_kit.sh") < build.index(
        "./deploy/build_bundle.sh"
    )
    assert '"$kit" "$kit.sha256"' in build
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    assert builder.index('cp "$KIT" deploy/pipeline-kit.zip') < builder.index(
        "apptainer build"
    )
    definition = (DEPLOY / "apptainer.def").read_text(encoding="utf-8")
    assert "deploy/pipeline-kit.zip /opt/app/deploy/pipeline-kit.zip" in definition
    # 앱이 찾는 자리와 같다(`config.pipeline_kit` = <저장소>/deploy/pipeline-kit.zip,
    # 이미지는 /opt/app).
    config = (REPO / "backend" / "app" / "config.py").read_text(encoding="utf-8")
    assert 'pipeline_kit: Path = REPO_DIR / "deploy" / "pipeline-kit.zip"' in config
    ignored = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "deploy/pipeline-kit.zip" in ignored


# --- update 의 안전장치(SP 판 + 해석 워커) ------------------------------------------------
#
# 내리기 전에 보고(판 · DB · 마이그레이션 · 타이머 · 도는 해석), 내린 뒤에 실패하면 되돌리고,
# 준비됨을 본 뒤에야 끝났다고 말한다. 가짜 apptainer · systemctl · curl 로 update 를 통째로
# 돌린다(SP 시험을 옮기고 더했다).


def _update_world(
    tmp_path: Path,
    *,
    installed: str,
    bundle: str,
    db_known: bool = True,
    allow_downgrade: bool = False,
    prev: str | None = None,
    tail: str = "update_preflight\necho PREFLIGHT_OK\n",
    pending: str = "pending=0 drops=0",
    running: tuple[str, ...] = (),
    backup_rc: int | None = None,
    extra_env: dict[str, str] | None = None,
    systemctl: str | None = None,
    curl: str | None = None,
    sleep: str | None = None,
) -> tuple[subprocess.CompletedProcess[str], list[str], Path]:
    """deploy.sh 의 update 조각을 가짜 apptainer · systemctl 로 돌린다. SIF 는 `version=` 한
    줄을 든 글 파일이다 — 가짜 apptainer 가 그 줄을 BUILD_INFO 로 읽고, `unknown_db` 가 든
    이미지는 `alembic current` 에서 실패한다. 새 이미지 안의 `release_notes.py pending` 은
    `pending` 을, `running_simulations.py` 는 `running` 을 차례로(부를 때마다 하나 — `fail`
    이면 실패) 답한다.
    `backup_rc` 를 주면 번들에 가짜 backup.sh 를 둔다(그 값으로 끝난다)."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    constants = [line for line in text.splitlines() if re.match(r"^UPDATE_[A-Z_]+=", line)]
    names = (
        "err",
        "info",
        "warn",
        "in_container",
        "installed_version",
        "is_downgrade",
        "update_preflight",
        "latest_backup",
        "update_migration_notice",
        "update_backup_now",
        "swap_sif",
        "update_rollback",
        "start_workers_again",
        "health_check",
        "update_timer_names",
        "update_pause_timers",
        "update_resume_timers",
        "update_wait_jobs",
        "update_running_solves",
        "stop_solve_workers",
        "update_on_exit",
        "update_arm_exit",
    )
    pieces = [_piece(text, name) for name in names]
    bin_dir, tools, install_dir, here, units = (
        tmp_path / n for n in ("bin", "tools", "inst", "here", "units")
    )
    for one in (bin_dir, tools, install_dir, here, units):
        one.mkdir()
    for tool in (
        "sed",
        "grep",
        "tr",
        "chmod",
        "cat",
        "sort",
        "tail",
        "head",
        "install",
        "mv",
        "rm",
        "seq",
        "find",
        "env",
        "bash",
    ):
        found = shutil.which(tool)
        assert found, f"{tool} 이 없습니다"
        (tools / tool).symlink_to(found)
    log = tmp_path / "calls.log"
    (tmp_path / "pending.txt").write_text(pending + "\n", encoding="utf-8")
    seq = tmp_path / "running.seq"
    seq.write_text("".join(f"{one}\n" for one in running), encoding="utf-8")
    _stub(
        bin_dir / "apptainer",
        f"""shift
while [ "$1" = "--bind" ]; do shift 2; done
sif="$1"; shift
echo "apptainer $(basename "$sif") $*" >> "{log}"
case "$*" in
  *BUILD_INFO*) sed -n 's|^version=||p' "$sif" ;;
  *alembic*) if grep -q unknown_db "$sif"; then
      echo "FAILED: Can't locate revision identified by '0099_future'" >&2; exit 255; fi
    echo "0015_sp_ontology (head)" ;;
  *release_notes*) cat "{tmp_path / "pending.txt"}" ;;
  *running_simulations*)
    n=0
    if [ -s "{seq}" ]; then n=$(head -n1 "{seq}"); sed -i '1d' "{seq}"; fi
    if [ "$n" = "fail" ]; then echo "DB 에 붙지 못했습니다" >&2; exit 1; fi
    echo "running=$n queued=3"
    if [ "$n" != "0" ]; then echo "  - abcd1234 modal · solving 단계 · 시작 10:00"; fi ;;
esac
""",
    )
    _stub(bin_dir / "systemctl", systemctl or f'echo "systemctl $*" >> "{log}"\n')
    _stub(bin_dir / "curl", curl or 'echo \'{"status":"ok"}\'\n')
    _stub(bin_dir / "sleep", sleep or "exit 0\n")
    if backup_rc is not None:
        _stub(
            here / "backup.sh",
            f'echo "backup SKIP_IF_FRESH_HOURS=$SKIP_IF_FRESH_HOURS $*" >> "{log}"\n'
            f"exit {backup_rc}\n",
        )
    (install_dir / "app.sif").write_text(f"version={installed}\n", encoding="utf-8")
    if prev is not None:
        (install_dir / "app.sif.prev").write_text(f"version={prev}\n", encoding="utf-8")
    (here / "app.sif").write_text(
        f"version={bundle}\n" + ("" if db_known else "unknown_db\n"), encoding="utf-8"
    )
    worker_unit = units / "testapp-worker@.service"
    worker_unit.write_text("[Service]\n", encoding="utf-8")
    env = {
        "PATH": f"{bin_dir}:{tools}",
        "INSTALL_DIR": str(install_dir),
        "HERE": str(here),
        "VERSION": bundle,
        "OPERATOR": os.environ.get("USER") or "nobody",
        "APP_SLUG": "testapp",
        "APP_PORT": "8070",
        "ENV_FILE": str(tmp_path / ".env"),
        "FILESTORE_HOST_DIR": str(tmp_path),
        "LOG_HOST_DIR": str(tmp_path),
        "BACKUP_HOST_DIR": "",
        "SERVICE_NAME": "testapp",
        "WORKER_SERVICE_NAME": "testapp-worker",
        "WORKER_SERVICE_UNIT": str(worker_unit),
        "WORKER_COUNT": "2",
        "DATAWORKER_SERVICE_NAME": "testapp-dataworker",
        "SYNC_SERVICE_NAME": "testapp-sync",
        "METRICS_SERVICE_NAME": "testapp-metrics",
        "BACKUP_SERVICE_NAME": "testapp-backup",
        **({"ALLOW_DOWNGRADE": "1"} if allow_downgrade else {}),
        **(extra_env or {}),
    }
    script = (
        'set -euo pipefail\nas_op() { "$@"; }\n'
        + "\n".join([*constants, *pieces])
        + "\n"
        + tail
    )
    done = subprocess.run(
        [shutil.which("bash") or "bash", "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls, install_dir


def _version_of(path: Path) -> str:
    return path.read_text(encoding="utf-8").splitlines()[0].removeprefix("version=")


@_no_bash
@pytest.mark.parametrize(
    ("now", "bundle", "down"),
    [
        ("v0.40.1", "v0.40.0", True),
        ("v0.40.1", "v0.40.1", False),  # 다시 깐다
        ("v0.40.0", "v0.40.1", False),
        ("v0.9.0", "v0.10.0", False),  # 글자 차례가 아니라 판 차례
        ("", "v0.40.1", False),  # 모르면 막지 않는다
    ],
)
def test_판이_내려가나는_판_차례로_본다(now: str, bundle: str, down: bool) -> None:
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    script = f'{_piece(text, "is_downgrade")}\nis_downgrade "{now}" "{bundle}"\n'
    done = subprocess.run([shutil.which("bash") or "bash", "-c", script], timeout=10)
    assert (done.returncode == 0) is down


@_no_bash
def test_옛_번들로_치면_서비스를_내리기_전에_멈춘다(tmp_path: Path) -> None:
    done, calls, inst = _update_world(tmp_path, installed="v0.41.0", bundle="v0.40.1")
    assert done.returncode != 0
    assert "판이 내려갑니다: 지금 v0.41.0 → 이 번들 v0.40.1" in done.stderr
    assert not any(one.startswith("systemctl") for one in calls)  # 서비스는 그대로
    assert not (inst / "app.sif.new").exists()


@_no_bash
def test_ALLOW_DOWNGRADE_면_내리되_DB_를_모르면_멈춘다(tmp_path: Path) -> None:
    (tmp_path / "ok").mkdir()
    done, _, inst = _update_world(
        tmp_path / "ok", installed="v0.41.0", bundle="v0.40.1", allow_downgrade=True
    )
    assert done.returncode == 0 and "PREFLIGHT_OK" in done.stdout, done.stderr
    assert _version_of(inst / "app.sif.new") == "v0.40.1"

    (tmp_path / "ahead").mkdir()
    done, calls, inst = _update_world(
        tmp_path / "ahead",
        installed="v0.41.0",
        bundle="v0.40.1",
        allow_downgrade=True,
        db_known=False,
    )
    assert done.returncode != 0 and "지금 DB 를 열 수 없습니다" in done.stderr
    assert "Can't locate revision" in done.stderr and "서비스는 그대로" in done.stderr
    assert not (inst / "app.sif.new").exists() and _version_of(inst / "app.sif") == "v0.41.0"
    assert not any(one.startswith("systemctl") for one in calls)


@_no_bash
def test_내린_뒤에_실패하면_직전_판으로_되돌리고_워커까지_다시_켠다(tmp_path: Path) -> None:
    tail = (
        "update_preflight\n"
        "UPDATE_DOWN=1\ntrap update_rollback EXIT\n"
        "swap_sif\n"
        "false  # 마이그레이션이 실패했다\n"
    )
    done, calls, inst = _update_world(
        tmp_path, installed="v0.40.1", bundle="v0.41.0", tail=tail
    )
    assert done.returncode != 0
    assert "직전 판(v0.40.1)으로 되돌리고 다시 켭니다" in done.stderr
    assert _version_of(inst / "app.sif") == "v0.40.1"
    assert not (inst / "app.sif.new").exists()
    assert "systemctl start testapp" in calls
    assert (
        "systemctl start testapp-worker@1" in calls
        and "systemctl start testapp-worker@2" in calls
    )


@_no_bash
def test_같은_판을_다시_깔면_직전_판_보관을_덮지_않는다(tmp_path: Path) -> None:
    tail = "update_preflight\nswap_sif\n"
    done, _, inst = _update_world(
        tmp_path, installed="v0.41.0", bundle="v0.41.0", prev="v0.40.1", tail=tail
    )
    assert done.returncode == 0, done.stderr
    assert _version_of(inst / "app.sif.prev") == "v0.40.1"  # 그 앞 판이 남는다
    assert _version_of(inst / "app.sif") == "v0.41.0" and not (inst / "app.sif.new").exists()


DROPPING = (
    "pending=1 drops=5\n"
    "  0015_sp_ontology — SP 의 온톨로지 모듈을 들인다\n"
    "    ⚠ 칸 지우기 workspaces.restricted"
)


@_no_bash
def test_지우는_마이그레이션이고_백업_길이_없으면_내리기_전에_최근_백업을_보이고_멈춘다(
    tmp_path: Path,
) -> None:
    """되돌려도 지운 값은 안 돌아온다 — 번들에 backup.sh 가 없거나 백업 폴더를 모르면 묻는다.
    터미널이 아니면(여기) 멈추고, 서비스는 그대로 돈다. **지금 DB 부터** 센 것이다."""
    backups = tmp_path / "backup"
    (backups / "db").mkdir(parents=True)
    (backups / "db" / "db-20261128-030000.dump").write_text("", encoding="utf-8")
    (backups / "db" / "db-20261129-030000.dump").write_text("", encoding="utf-8")
    done, calls, inst = _update_world(
        tmp_path,
        installed="v0.40.1",
        bundle="v0.41.0",
        pending=DROPPING,
        extra_env={"BACKUP_HOST_DIR": str(backups)},
    )
    assert done.returncode != 0
    assert "DB 마이그레이션 1개(지금 0015_sp_ontology 부터)" in done.stdout
    assert "⚠ 칸 지우기 workspaces.restricted" in done.stdout
    assert "데이터를 지우는 마이그레이션이 5개" in done.stderr
    assert f"최근 백업: {backups}/db/db-20261129-030000.dump" in done.stderr
    assert (
        "갱신을 멈췄습니다 — 서비스는 그대로" in done.stderr
        and "CONFIRM_DROPS=1" in done.stderr
    )
    assert not any(one.startswith("systemctl") for one in calls)
    assert not (inst / "app.sif.new").exists() and _version_of(inst / "app.sif") == "v0.40.1"
    assert any("release_notes.py pending --from 0015_sp_ontology" in one for one in calls), (
        calls
    )


@_no_bash
def test_CONFIRM_DROPS_면_묻지_않고_가고_지우는_것이_없으면_세기만_한다(
    tmp_path: Path,
) -> None:
    (tmp_path / "confirm").mkdir()
    done, _, inst = _update_world(
        tmp_path / "confirm",
        installed="v0.40.1",
        bundle="v0.41.0",
        pending=DROPPING,
        extra_env={"CONFIRM_DROPS": "1"},
    )
    assert done.returncode == 0 and "PREFLIGHT_OK" in done.stdout, done.stderr
    assert "최근 백업: 백업 폴더를 모릅니다" in done.stderr
    assert "묻지 않고 갑니다" in done.stderr
    assert (inst / "app.sif.new").exists()

    (tmp_path / "adds").mkdir()
    done, _, _ = _update_world(
        tmp_path / "adds",
        installed="v0.40.1",
        bundle="v0.41.0",
        pending="pending=1 drops=0\n  0016_add_rank — 순위 칸",
    )
    assert done.returncode == 0 and "PREFLIGHT_OK" in done.stdout, done.stderr
    assert "DB 마이그레이션 1개" in done.stdout and "0016_add_rank — 순위 칸" in done.stdout
    assert "데이터를 지우는" not in done.stderr

    (tmp_path / "none").mkdir()
    done, _, _ = _update_world(tmp_path / "none", installed="v0.40.1", bundle="v0.41.0")
    assert done.returncode == 0 and "DB 마이그레이션: 없음" in done.stdout, done.stderr


#: `cmd_update` 를 통째로 돌릴 때 비워 두는 단계 — 각자 따로 시험한다(root · SIF ·
#: 네트워크가 든다).
_UPDATE_NOOPS = (
    "ensure_dirs",
    "sync_env_identity",
    "sync_env_public_path",
    "sync_env_portal",
    "sync_env_paths",
    "require_vector",
    "update_check_secrets",
    "grant_temp_limit",
    "render_service_unit",
    "run_notices",
    "setup_worker",
    "setup_dataworker",
    "setup_mcp",
    "setup_sync_timer",
    "setup_metrics_timer",
    "setup_backup_timer",
    "setup_lb",
    "check_doe_dir",
)

_STATEFUL_SYSTEMCTL = r"""echo "systemctl $*" >> "$CALLS"
unit="${2:-}"; base="${unit%.*}"
timer="$STATE/timer-$base"; busy="$STATE/busy-$base"
case "$1" in
  is-active)
    case "$unit" in
      *.timer)
        if [ -f "$timer" ]; then echo active; else echo inactive; exit 3; fi ;;
      *.service)
        if [ -f "$busy" ]; then
          n=$(cat "$busy")
          if [ "$n" = "0" ]; then rm -f "$busy"; echo inactive; exit 3; fi
          [ "$n" -gt 0 ] && echo $((n - 1)) > "$busy"
          echo activating; exit 0
        fi
        echo inactive; exit 3 ;;
    esac ;;
  is-enabled)
    if [ -f "$STATE/enabled-$base" ]; then echo enabled; else echo disabled; exit 1; fi ;;
  stop) case "$unit" in *.timer) rm -f "$timer" ;; esac ;;
  start) case "$unit" in *.timer) : > "$timer" ;; esac ;;
esac
if [ -f "$STATE/kill-on-$1-$unit" ]; then
  rm -f "$STATE/kill-on-$1-$unit"; kill -TERM "$PPID"
fi
exit 0
"""

#: 가짜 sleep — `kill-on-sleep` 이 있으면 처음 한 번 update 에 SIGTERM 을 보낸다(기다리는
#: 중에 끊김).
_KILLING_SLEEP = r"""echo "sleep $*" >> "$CALLS"
if [ -f "$STATE/kill-on-sleep" ]; then
  rm -f "$STATE/kill-on-sleep"; kill -TERM "$PPID"
fi
exit 0
"""

_READY_CURL = r"""code="$(cat "$STATE/ready")"
printf '{"status":"x"}\n%s' "$code"
"""


def _full_update(
    tmp_path: Path,
    *,
    ready: str = "200",
    pending: str = "pending=1 drops=0\n  0016_add_note — 메모 칸",
    timers: tuple[str, ...] = (),
    busy: dict[str, int] | None = None,
    running: tuple[str, ...] = (),
    backup_rc: int | None = None,
    extra_env: dict[str, str] | None = None,
    kill_on: tuple[str, ...] = (),
    failing: tuple[str, ...] = (),
) -> tuple[subprocess.CompletedProcess[str], list[str], Path]:
    """`cmd_update` 를 **통째로** 가짜 systemctl · curl · apptainer 로 돌린다.

    - `kill_on` — 그 명령이 처음 불릴 때 update 에 SIGTERM 을 보낸다(`sleep` · `stop-<유닛>`).
    - `failing` — 실패하는 단계(`_UPDATE_NOOPS` 가운데).
    - `ready` — 준비됨(/api/health/ready)이 답할 상태 코드.
    - `timers` — 켜져 있는 타이머의 꼬리(`backup` → `testapp-backup.timer`).
    - `busy` — 지금 도는 oneshot 서비스(꼬리 → 「activating」 으로 답할 횟수, -1 이면 끝없이).
    """
    state = tmp_path / "state"
    state.mkdir()
    for one in timers:
        (state / f"timer-testapp-{one}").write_text("", encoding="utf-8")
        (state / f"enabled-testapp-{one}").write_text("", encoding="utf-8")
    for one, times in (busy or {}).items():
        (state / f"busy-testapp-{one}").write_text(str(times), encoding="utf-8")
    (state / "ready").write_text(ready, encoding="utf-8")
    for one in kill_on:
        (state / f"kill-on-{one}").write_text("", encoding="utf-8")
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    noops = "\n".join(
        f"{name}() {{ {'return 1' if name in failing else ':'}; }}" for name in _UPDATE_NOOPS
    )
    tail = (
        f"{noops}\n"
        'run_migrations() { echo "MIGRATE" >> "$CALLS"; }\n'
        f"{_piece(text, 'cmd_update')}\ncmd_update\n"
    )
    (tmp_path / ".env").write_text("APP_SLUG=testapp\n", encoding="utf-8")
    return _update_world(
        tmp_path,
        installed="v0.40.1",
        bundle="v0.41.0",
        tail=tail,
        pending=pending,
        running=running,
        backup_rc=backup_rc,
        extra_env={
            "APP_NAME": "시험 플랫폼",
            "CALLS": str(tmp_path / "calls.log"),
            "STATE": str(state),
            **(extra_env or {}),
        },
        systemctl=_STATEFUL_SYSTEMCTL,
        curl=_READY_CURL,
        sleep=_KILLING_SLEEP,
    )


@_no_bash
def test_update_는_준비되지_않은_새_판을_되돌리고_실패로_끝난다(tmp_path: Path) -> None:
    """예전에는 켜자마자 `health_check || true` 라 — 503 · 기동하다 죽는 판도 「[OK] 갱신
    완료」 를 찍고 그대로 남았다."""
    done, calls, inst = _full_update(tmp_path, ready="503")
    assert done.returncode != 0
    assert "[OK] 갱신 완료" not in done.stdout
    assert "새 판(v0.41.0)이 준비되지 않았습니다" in done.stderr
    assert "직전 판(v0.40.1)으로 되돌리고 다시 켭니다" in done.stderr
    assert "마이그레이션은 적용된 채입니다" in done.stderr
    assert _version_of(inst / "app.sif") == "v0.40.1"
    restarted = calls[calls.index("MIGRATE") :]
    down = restarted.index("systemctl stop testapp")
    assert "systemctl start testapp" in restarted[down:]
    assert "systemctl start testapp-worker@1" in restarted[down:]


@_no_bash
def test_update_는_준비됨을_본_뒤에야_끝났다고_말한다(tmp_path: Path) -> None:
    done, calls, inst = _full_update(tmp_path, ready="200")
    assert done.returncode == 0, done.stderr
    assert "[OK] 갱신 완료" in done.stdout
    assert _version_of(inst / "app.sif") == "v0.41.0"
    assert "준비됨(/api/health/ready)을 기다립니다" in done.stdout
    assert "되돌리고" not in done.stderr and "MIGRATE" in calls


@_no_bash
def test_update_는_데이터_워커와_해석_워커를_마이그레이션_전에_멈춘다(tmp_path: Path) -> None:
    """옛 코드가 새 DB 구조 위에서 작업을 집거나 끝내면 안 된다 — 해석 워커는 한꺼번에(@*)."""
    done, calls, _ = _full_update(tmp_path)
    assert done.returncode == 0, done.stderr
    migrate = calls.index("MIGRATE")
    assert calls.index("systemctl stop testapp") < migrate
    assert calls.index("systemctl stop testapp-dataworker") < migrate
    assert calls.index("systemctl stop testapp-worker@*") < migrate


@_no_bash
def test_update_는_타이머를_멈추고_도는_백업이_끝나기를_기다린_뒤_내린다(
    tmp_path: Path,
) -> None:
    """03:00 백업의 pg_dump 가 표마다 AccessShareLock 을 쥔 채 돌면 마이그레이션의 ALTER TABLE
    이 그 뒤에서 서비스를 내린 채 기다린다. 타이머를 멈추고, 도는 것은 끝나기를 기다린 뒤
    내리고, 다 켠 뒤 멈췄던 타이머를 되살린다."""
    done, calls, _ = _full_update(tmp_path, timers=("backup", "sync"), busy={"backup": 2})
    assert done.returncode == 0, done.stderr
    down = calls.index("systemctl stop testapp")
    assert calls.index("systemctl stop testapp-backup.timer") < down
    assert calls.index("systemctl stop testapp-sync.timer") < down
    asked = [
        i for i, one in enumerate(calls) if one == "systemctl is-active testapp-backup.service"
    ]
    assert len(asked) >= 3 and asked[-1] < down
    assert calls.index("MIGRATE") > down
    assert calls.index("systemctl start testapp-backup.timer") > calls.index("MIGRATE")
    assert calls.index("systemctl start testapp-sync.timer") > calls.index("MIGRATE")
    assert "systemctl start testapp-metrics.timer" not in calls  # 켜 있지 않던 것


@_no_bash
def test_update_는_도는_일이_안_끝나면_내리기_전에_멈추고_타이머를_되살린다(
    tmp_path: Path,
) -> None:
    done, calls, inst = _full_update(
        tmp_path,
        timers=("sync",),
        busy={"sync": -1},
        extra_env={"UPDATE_WAIT_SECONDS": "10"},
    )
    assert done.returncode != 0
    assert "지금 testapp-sync 이(가) 돌고 있습니다" in done.stderr
    assert "서비스는 그대로 돌고 있습니다" in done.stderr
    assert "systemctl stop testapp" not in calls and "MIGRATE" not in calls
    assert "systemctl start testapp-sync.timer" in calls
    assert not (inst / "app.sif.new").exists() and _version_of(inst / "app.sif") == "v0.40.1"


@_no_bash
def test_update_는_마이그레이션이_없으면_도는_일을_기다리지_않는다(tmp_path: Path) -> None:
    done, calls, _ = _full_update(
        tmp_path, pending="pending=0 drops=0", timers=("sync",), busy={"sync": -1}
    )
    assert done.returncode == 0, done.stderr
    assert "systemctl is-active testapp-sync.service" not in calls
    assert "systemctl stop testapp-sync.timer" in calls
    assert "systemctl start testapp-sync.timer" in calls


def test_update_는_내리기_전에_보고_내린_뒤에만_되돌리기를_건다() -> None:
    """덫(`update_on_exit`)은 타이머를 멈추기 **전에** 걸고 끝까지 둔다 — 되돌리기는
    `UPDATE_DOWN` 이 정한다(내리기 직전에 세우고 준비됨을 보면 내린다). 갱신 전 백업 · 도는
    해석 점검은 타이머를 멈춘 **뒤**, 내리기 **전**이다."""
    body = _piece((DEPLOY / "deploy.sh").read_text(encoding="utf-8"), "cmd_update")
    arm = body.index("update_arm_exit")
    down = body.index("UPDATE_DOWN=1")
    stop = body.index('systemctl stop "$SERVICE_NAME"')
    assert (
        body.index("update_preflight") < arm < body.index("update_pause_timers") < down < stop
    )
    wait = body.index("update_wait_jobs")
    assert wait < body.index("update_backup_now") < down
    assert wait < body.index("update_running_solves") < down
    assert stop < body.index("stop_solve_workers") < body.index("swap_sif")
    gate = body.index('health_check "${UPDATE_READY_SECONDS:-120}"')
    assert body.index('systemctl start "$SERVICE_NAME"') < gate < body.index("UPDATE_DOWN=0")
    assert "trap - EXIT" not in body
    assert "place_sif" not in body


@_no_bash
def test_update_가_기다리는_중에_끊겨도_타이머를_되살린다(tmp_path: Path) -> None:
    done, calls, inst = _full_update(
        tmp_path, timers=("backup", "sync"), busy={"backup": -1}, kill_on=("sleep",)
    )
    assert done.returncode == 143, done.stderr
    assert "systemctl stop testapp" not in calls and "MIGRATE" not in calls
    assert "systemctl start testapp-backup.timer" in calls
    assert "systemctl start testapp-sync.timer" in calls
    assert _version_of(inst / "app.sif") == "v0.40.1"


@_no_bash
def test_update_가_워커를_멈추는_중에_끊기면_되돌리고_타이머를_되살린다(
    tmp_path: Path,
) -> None:
    done, calls, inst = _full_update(
        tmp_path, timers=("metrics",), kill_on=("stop-testapp-dataworker",)
    )
    assert done.returncode == 143, done.stderr
    assert "MIGRATE" not in calls
    after = calls[calls.index("systemctl stop testapp-dataworker") :]
    assert "systemctl start testapp" in after and "systemctl start testapp-worker@1" in after
    assert "systemctl start testapp-metrics.timer" in after
    assert _version_of(inst / "app.sif") == "v0.40.1"


@_no_bash
def test_update_가_다시_켠_뒤의_단계에서_실패해도_타이머를_되살린다(tmp_path: Path) -> None:
    # 해석 워커 설정은 실패해도 경고만 하는 단계다 — 데이터 작업 워커는 멈춘다(번들이 깨졌다).
    done, calls, inst = _full_update(tmp_path, timers=("sync",), failing=("setup_dataworker",))
    assert done.returncode != 0
    assert "[OK] 갱신 완료" not in done.stdout and "되돌리고" not in done.stderr
    assert calls.index("systemctl start testapp-sync.timer") > calls.index("MIGRATE")
    assert _version_of(inst / "app.sif") == "v0.41.0"


# --- 갱신 전 백업 · 도는 해석(이 플랫폼 몫) --------------------------------------------------


@_no_bash
def test_지우는_마이그레이션이면_내리기_전에_옛_판이_도는_동안_백업을_받는다(
    tmp_path: Path,
) -> None:
    """0015 는 표 넷 · 칸 하나를 지운다 — 되돌릴 길은 백업뿐이다. 묻지 않고 받는다(밤 백업
    뒤에 바뀐 것까지 — 같은 시각 덤프 건너뛰기를 끈다). 타이머를 멈춘 뒤, 내리기 전이다."""
    backups = tmp_path / "backup"
    done, calls, _ = _full_update(
        tmp_path,
        pending=DROPPING,
        backup_rc=0,
        timers=("backup",),
        extra_env={"BACKUP_HOST_DIR": str(backups)},
    )
    assert done.returncode == 0, done.stderr
    took = next(i for i, one in enumerate(calls) if one.startswith("backup "))
    assert "SKIP_IF_FRESH_HOURS=0" in calls[took] and f"-o {backups}" in calls[took]
    assert calls.index("systemctl stop testapp-backup.timer") < took
    assert took < calls.index("systemctl stop testapp") < calls.index("MIGRATE")
    assert "갱신을 멈췄습니다" not in done.stderr


@_no_bash
def test_갱신_전_백업이_실패하면_내리기_전에_멈추고_타이머를_되살린다(tmp_path: Path) -> None:
    done, calls, inst = _full_update(
        tmp_path,
        pending=DROPPING,
        backup_rc=1,
        timers=("backup",),
        extra_env={"BACKUP_HOST_DIR": str(tmp_path / "backup")},
    )
    assert done.returncode != 0
    assert "갱신 전 백업을 받지 못해 멈춥니다 — 서비스는 그대로" in done.stderr
    assert "systemctl stop testapp" not in calls and "MIGRATE" not in calls
    assert "systemctl start testapp-backup.timer" in calls
    assert not (inst / "app.sif.new").exists() and _version_of(inst / "app.sif") == "v0.40.1"


@_no_bash
def test_도는_해석이_있고_고르지_않았으면_내리기_전에_멈추고_고를_길을_말한다(
    tmp_path: Path,
) -> None:
    """갱신은 해석 워커를 다시 띄운다 — 몇 시간짜리 솔브를 사람 모르게 끊지 않는다."""
    done, calls, inst = _full_update(tmp_path, running=("2",), timers=("sync",))
    assert done.returncode != 0
    assert "도는 해석이 2개 있습니다" in done.stderr and "abcd1234 modal" in done.stdout
    assert "UPDATE_RUNNING=wait" in done.stderr and "UPDATE_RUNNING=requeue" in done.stderr
    assert "서비스는 그대로" in done.stderr
    assert "systemctl stop testapp" not in calls and "MIGRATE" not in calls
    assert "systemctl start testapp-sync.timer" in calls
    assert not (inst / "app.sif.new").exists()


@_no_bash
def test_UPDATE_RUNNING_requeue_면_멈추고_다시_대기로_돌린다는_것을_말하고_간다(
    tmp_path: Path,
) -> None:
    done, calls, _ = _full_update(
        tmp_path, running=("1",), extra_env={"UPDATE_RUNNING": "requeue"}
    )
    assert done.returncode == 0, done.stderr
    assert "다시 대기로 돌아가" in done.stderr
    assert calls.index("systemctl stop testapp-worker@*") < calls.index("MIGRATE")


@_no_bash
def test_UPDATE_RUNNING_wait_면_도는_해석이_끝날_때까지_기다린_뒤_내린다(
    tmp_path: Path,
) -> None:
    done, calls, _ = _full_update(
        tmp_path, running=("2", "1", "0"), extra_env={"UPDATE_RUNNING": "wait"}
    )
    assert done.returncode == 0, done.stderr
    asked = [i for i, one in enumerate(calls) if "running_simulations.py" in one]
    assert len(asked) == 3 and asked[-1] < calls.index("systemctl stop testapp")
    assert "도는 해석 2개가 끝나기를 기다립니다" in done.stdout
    assert "sleep 15" in calls


@_no_bash
def test_도는_해석을_못_세면_말하고_지나간다(tmp_path: Path) -> None:
    done, calls, _ = _full_update(tmp_path, running=("fail",))
    assert done.returncode == 0, done.stderr
    assert "도는 해석을 세지 못했습니다" in done.stderr and "워커 · 솔버" in done.stderr
    assert "MIGRATE" in calls


def test_해석_워커는_새_유닛을_먼저_렌더해_TERM_이_워커에만_가게_멈춘다() -> None:
    """옛 유닛(KillMode 기본값)으로 멈추면 systemd 가 솔버까지 TERM 을 보내 도는 해석이
    실패한다 — 새 유닛(KillMode=mixed)을 먼저 렌더하고 다시 읽힌 뒤 멈춘다."""
    text = (DEPLOY / "deploy.sh").read_text(encoding="utf-8")
    body = _piece(text, "stop_solve_workers")
    render = body.index('render_unit_paths "$HERE/worker.service.template"')
    assert (
        render
        < body.index("systemctl daemon-reload")
        < body.index('systemctl stop "${WORKER_SERVICE_NAME}@*"')
    )
    unit = (DEPLOY / "worker.service.template").read_text(encoding="utf-8")
    assert "\nKillMode=mixed\n" in unit and "\nKillSignal=SIGTERM\n" in unit


# --- .env 점검(env-check.sh, SP 판 + 해석 키) ----------------------------------------


def _env_check(tmp_path: Path, text: str | bytes) -> subprocess.CompletedProcess[str]:
    env_file = tmp_path / ".env"
    if isinstance(text, bytes):
        env_file.write_bytes(text)
    else:
        env_file.write_text(text, encoding="utf-8")
    return subprocess.run(
        [shutil.which("bash") or "bash", str(DEPLOY / "env-check.sh"), str(env_file)],
        env={**os.environ, "ETC": str(tmp_path / "etc")},
        capture_output=True,
        text=True,
        timeout=30,
    )


_GOOD_ENV = (
    "APP_ENV=production\nAPP_SLUG=testapp\nAPP_NAME=시험\nPORT=8070\n"
    "DATABASE_URL=postgresql+psycopg://testapp:pw@localhost:5432/testapp\n"
    f"JWT_SECRET={'x' * 64}\nSIMULATION_EXECUTOR=local\n"
)


@_no_bash
def test_env_check_는_멀쩡한_env_를_통과시킨다(tmp_path: Path) -> None:
    done = _env_check(tmp_path, _GOOD_ENV)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "오류 없음" in done.stdout


@_no_bash
def test_env_check_는_틀린_값을_오류로_옛_수신_키와_가짜_실행기를_경고로(
    tmp_path: Path,
) -> None:
    text = (
        _GOOD_ENV.replace("SIMULATION_EXECUTOR=local", "SIMULATION_EXECUTOR=fake")
        + "EMBEDDING_BACKEND=on\nONTOLOGY_SOURCE_URL=https://sp.example/api\n"
    )
    done = _env_check(tmp_path, text)
    assert done.returncode == 1
    assert "EMBEDDING_BACKEND=on — ollama|off 만 된다" in done.stdout
    assert "ONTOLOGY_SOURCE_URL — 더 읽지 않는다" in done.stdout and "코어 구독" in done.stdout
    assert "SIMULATION_EXECUTOR=fake" in done.stdout


@_no_bash
def test_env_check_는_BOM_과_CRLF_를_잡는다(tmp_path: Path) -> None:
    done = _env_check(tmp_path, b"\xef\xbb\xbf" + _GOOD_ENV.replace("\n", "\r\n").encode())
    assert done.returncode == 1
    assert "BOM" in done.stdout and "CRLF" in done.stdout


@_no_bash
def test_env_check_는_자리표_비밀을_오류로_짧은_비밀을_경고로(tmp_path: Path) -> None:
    """앱의 기동 검사와 같은 규칙(SP ADR 0105 §1.4) — 누구나 아는 값은 앱이 안 뜨고, 짧은 값은
    뜬다. `--secrets` 는 그 둘만 본다(deploy.sh update 가 내리기 전에 부른다)."""
    placeholder = _GOOD_ENV.replace(f"JWT_SECRET={'x' * 64}", "JWT_SECRET=REPLACE_SECRET_X")
    done = _env_check(tmp_path, placeholder + "HEAX_SSO_SECRET=REPLACE_SSO\n")
    assert done.returncode == 1
    assert "JWT_SECRET 이 예시의 자리표" in done.stdout
    assert "HEAX_SSO_SECRET 이 예시의 자리표" in done.stdout

    short = _GOOD_ENV.replace(f"JWT_SECRET={'x' * 64}", "JWT_SECRET=secret")
    done = _env_check(tmp_path, short + "HEAX_SSO_SECRET=short-gateway\n")
    assert done.returncode == 0, done.stdout
    assert "경고 JWT_SECRET 이 6자" in " ".join(done.stdout.split())
    assert "HEAX_SSO_SECRET 이 13자" in done.stdout

    env_file = tmp_path / "only-secrets.env"
    env_file.write_text("JWT_SECRET=REPLACE_X\n", encoding="utf-8")  # 다른 키가 없어도 비밀만
    secrets_only = subprocess.run(
        [
            shutil.which("bash") or "bash",
            str(DEPLOY / "env-check.sh"),
            "--secrets",
            str(env_file),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert secrets_only.returncode == 1
    assert "JWT_SECRET 이 예시의 자리표" in secrets_only.stdout
    assert "APP_SLUG" not in secrets_only.stdout


@_no_bash
def test_env_check_는_env_에_적은_MCP_TRUST_PROXY_를_경고한다(tmp_path: Path) -> None:
    """MCP 프로세스는 .env 를 읽지 않는다 — 적어 두고 켜졌다고 믿지 않게(SP ADR 0105 §1.1)."""
    done = _env_check(tmp_path, _GOOD_ENV + "MCP_TRUST_PROXY=1\n")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "MCP_TRUST_PROXY 는 .env 에서 읽지 않는다" in done.stdout
    assert "MCP_TRUST_PROXY" not in _env_check(tmp_path, _GOOD_ENV).stdout


def test_env_check_는_번들에_든다() -> None:
    builder = (DEPLOY / "build_bundle.sh").read_text(encoding="utf-8")
    assert 'cp deploy/env-check.sh               "$STAGE/"' in builder
    release = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert " env-check.sh " in release
