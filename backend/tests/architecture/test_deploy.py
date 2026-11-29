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
