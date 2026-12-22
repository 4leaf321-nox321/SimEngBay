# 운영 배포 가이드

**이 문서는 릴리스 번들 안에 함께 담긴다.** 서버가 tar 하나만 받는 환경이어도
설치하는 자리에서 이것을 볼 수 있어야 한다.

---

## 0. 받아서 옮기고 푼다

번들은 **GitHub Actions 가 태그에서 만든다.** 저장소를 받는 PC 에서는 만들 수
없다 — Apptainer 는 리눅스 전용이다. 받는 것은 만들어진 `tar.gz` 하나다.

```bash
# 받는 PC 에서 — 저장소의 deploy/pc/fetch-release.{bat,sh} 가 최신 버전을 골라 받고 체크섬까지 본다.
# 손으로 받으면 (Windows PowerShell 의 curl 도 같은 줄로 된다):
curl -LO https://github.com/<소유자>/<저장소>/releases/download/<태그>/<slug>-<태그>.tar.gz
curl -LO https://github.com/<소유자>/<저장소>/releases/download/<태그>/<slug>-<태그>.tar.gz.sha256

scp <slug>-<태그>.tar.gz <계정>@<서버>:~/
```

서버에 붙어서:

```bash
ssh <계정>@<서버>

# **푸는 것보다 먼저 맞춰 본다.** 절반만 받아진 tar 는 푸는 순간에야 드러나고,
# 그때는 이미 배포하려고 서버에 붙어 있는 자리다.
sha256sum -c <slug>-<태그>.tar.gz.sha256    # sha256 파일도 함께 옮겼을 때

tar xzf <slug>-<태그>.tar.gz
cd <slug>-<태그>
ls
#  app.sif  deploy.sh  ha.sh  pg-ha.sh  backup.sh  restore.sh  env-check.sh
#  app.service.template  worker.service.template  dataworker.service.template  mcp.service.template
#  sync.service.template  sync.timer.template  metrics.service.template  metrics.timer.template
#  backup.service.template  backup.timer.template
#  .env.example  BUILD_INFO  README.md  CHANGES.md(판 기록 — 갱신 전에 읽는다)  쉬운-설치.md
#  HWAX-연동요청서.template.md(9절 — hwax-request 가 채운다)
#  mcp_server/   (Claude 연동 MCP 서버 + 오프라인 설치용 휠 — 5b)
#  apptainer_debs/  (폐쇄망용 apptainer .deb — prepare 가 먼저 본다)
#  pgvector_debs/   (폐쇄망용 pgvector .deb — 온톨로지의 뜻 칸 확장, 1절)
```

> `/home` 에서 실행이 막히는 서버가 있다(noexec 마운트). 그때는 `/tmp` 에 풀어
> 실행한다 — 설치 **대상** 폴더는 그대로 `/home/<계정>/apps/<slug>` 다.

**번들 하나로 여러 플랫폼(인스턴스)을 설치한다.** 어느 플랫폼인지는 설치할 때 주는
`APP_SLUG` 가 정한다 — DB 이름 · systemd 유닛 · 설치 경로 · 주소 접두어가 전부 거기서 나온다.
`BUILD_INFO` 에는 버전과 **아무것도 안 줬을 때의 기본값**(틀의 이름 · 기본 포트)만 있다.

```bash
# 처음 한 번 — 이름 · 포트 · 확장을 준다. /etc/platform-instances/<slug>.conf 에 남는다
sudo APP_SLUG=plmhub APP_NAME="PLM 기준정보" APP_PORT=8040 EXTENSIONS=hub ./deploy.sh prepare
sudo APP_SLUG=plmhub ./deploy.sh install
# 그다음부터 — 이 서버에 인스턴스가 하나면 APP_SLUG 를 안 줘도 그것이다
sudo ./deploy.sh update
```

> **env 는 `sudo` 뒤에 붙인다** — `sudo APP_NAME=… ./deploy.sh update`. `APP_NAME=… sudo ./deploy.sh`
> 처럼 앞에 두면 우분투 기본 설정(`env_reset`)이 그 값을 **조용히 버린다**(24.04 운영 서버에서
> 확인, 2026-10-05). 스크립트에는 「안 줬다」 로 보여 기억한 값이나 기본값으로 그대로 진행한다.

| 설치 때 주는 것 | 뜻 | 나중에 |
| --- | --- | --- |
| `APP_SLUG` | 기계가 읽는 이름. 소문자·숫자 한 덩어리, 32자 이내 | **바꾸지 않는다** — DB · 쿠키 · 토큰 · 유닛이 다 걸린다 |
| `APP_NAME` · `APP_TAGLINE` | 화면에 보이는 이름 · 한 줄 설명 | `sudo APP_NAME=… ./deploy.sh update` 로 바꿀 수 있다 |
| `APP_PORT` | 앱 포트. 같은 서버의 인스턴스마다 10씩 벌린다 | 바꾸면 메인 서버 조각도 다시 넣어야 한다 |
| `EXTENSIONS` | 이 인스턴스가 켜는 확장 모듈, 쉼표로 | `sudo EXTENSIONS=hub,bom ./deploy.sh update` |
| `DOE_ROOT_HOST_DIR` | CAD(CompCore) 공용 폴더 — 아래 「DOE 공용 폴더」 | `sudo DOE_ROOT_HOST_DIR=… ./deploy.sh update` |
| `ANSYS_HOST_DIR` · `ANSYS_VERSION` | 리눅스 Ansys 설치 폴더 · 버전(기본 252) | 같은 방식 |
| `WORKER_COUNT` | 해석 작업 워커 수(기본 1) | 같은 방식 |

**이 표의 값은 전부 그 파일이 기억한다** — 한 번 주면 `update` 때 다시 안 붙여도 된다. 바꿀 때만
새 값을 붙인다. (v0.4.0 까지는 위의 새 세 줄을 기억하지 않아서 `update` 때 빠뜨리면 공용 폴더 · Ansys
연결이 **조용히 빠지고** 워커가 1 개로 줄었다.) 기억한 값은 `cat /etc/platform-instances/<slug>.conf`
로 본다. 연결을 **끊을** 때는 그 파일의 줄을 비우고 `sudo ./deploy.sh update` — 빈 env 는
「안 줬다」 와 구별되지 않아 기억한 값이 남는다.

같은 서버에 두 번째 인스턴스는 다른 `APP_SLUG` · `APP_PORT` 로 같은 명령을 한 번 더. 인스턴스가
여럿이면 `update` · `status` 에도 붙인다 — `sudo APP_SLUG=<slug> ./deploy.sh update`(안 붙이면 어느 것인지 묻는다).

### SSH 로만 붙는 서버라면 — 미리 알아 둘 다섯

이 스크립트들은 **서버 콘솔 앞에 앉아 있든 SSH 로 붙든 똑같이 돈다.** 다만 원격일
때만 걸리는 것이 다섯 있다.

| | |
| --- | --- |
| **`root` 로 바로 ssh 했다면** | 운영 계정을 알 수 없어 멈춘다(`sudo` 를 거치지 않아 `SUDO_USER` 가 없다). `OPERATOR=<계정> ./deploy.sh install` 로 준다 |
| **임시 비밀번호는 한 번만 찍힌다** | 세션이 끊기면 잃는다. `sudo ./deploy.sh install 2>&1 \| tee ~/install-<태그>.log` 로 받아 둔다 |
| **`setup` 은 묻는다 — TTY 가 없으면 멈춘다** | 원격 자동 설치는 값을 env 로 주고 `--yes`: `sudo SETUP_ROLE=1 APP_SLUG=simengbay DOE_ROOT_HOST_DIR=/mnt/exchange/CompCore ./deploy.sh setup --yes`. 묻는 대신 env(없으면 기본값)를 쓰고 무엇을 썼는지 찍는다. **역할(`SETUP_ROLE=A\|B\|1`)은 꼭 준다** — 기본값이 없다. 먼저 `setup --yes --plan` 으로 계획만 본다. 대기(B)가 A 에서 파일을 받는 단계는 ssh 키로만 된다(비밀번호를 칠 사람이 없다) — A 의 계정 이름이 이 서버와 다르면 `PEER_ACCOUNT=` 로 준다 |
| **`reset` 은 되묻는다** | `ssh <서버> 'sudo ./deploy.sh reset'` 은 TTY 가 없어 그 물음에서 실패한다. `ssh -t` 로 붙는다 |
| **`prepare` 는 apt 를 쓴다** | 서버가 우분투 저장소(또는 사내 미러)에 닿아야 한다. apptainer 는 번들에 동봉한 `.deb` 로 깔리므로 PPA 에 닿을 필요는 없다. 그래도 못 깔면 `prepare` 가 DB·폴더까지 만든 뒤 **무엇을 먼저 깔지 말하고 멈춘다** — 해결 뒤 `prepare` 를 다시 돌린다(앞 단계는 멱등하다) |

번들 전체를 한 줄로 밀어 넣는 것도 된다:

```bash
scp <slug>-<태그>.tar.gz <계정>@<서버>:~/ && \
  ssh -t <계정>@<서버> "tar xzf <slug>-<태그>.tar.gz && cd <slug>-<태그> && sudo ./deploy.sh"
```

인자 없는 `./deploy.sh` 는 **설치된 흔적을 보고 스스로 고른다** — 처음이면
`install`, 있으면 `update`. **처음이고 리눅스가 낯설면 `sudo ./deploy.sh setup`** — 물어보며
전부 한다([쉬운-설치.md](쉬운-설치.md)).

---

## 1. (최초 1회) 서버 준비

```bash
sudo ./deploy.sh prepare
```

apt 패키지(postgresql·python3-venv), **apptainer**, DB 역할과 데이터베이스, 설치 폴더를 만든다.
**멱등하다** — 다시 돌려도 이미 있는 것은 건드리지 않는다.

**apptainer 는 우분투 기본 저장소에 없다.** 그래서 `prepare` 는 이 순서로 찾는다:

1. 이미 깔려 있으면 그대로 쓴다.
2. **번들에 동봉한 `.deb`**(`apptainer_debs/` — 빌드가 받아 넣는다)가 있으면 그것을 깐다. **폐쇄망은 여기서 끝난다.**
3. 닿는 저장소(사내 미러 등)에 있으면 거기서 받는다.
4. 우분투면 **공식 PPA(`ppa:apptainer/ppa`)를 더해** 받는다 — CI 가 번들을 만들 때 쓰는 것과 같은 곳이다.

2 가 없는 옛 번들(v0.4.4 이전)이고 PPA 에도 닿지 않는 서버라면 `prepare` 가 **DB·폴더까지 만든 뒤** 멈추고
할 일을 말한다. 새 번들을 쓰거나, 닿는 PC 에서 `.deb` 를 받아 옮겨 깔고 다시 돌린다:

```bash
# 닿는 PC 에서: https://github.com/apptainer/apptainer/releases 의 amd64 .deb 를 받아
scp apptainer_*.deb <계정>@<서버>:~/

# 서버에서
sudo apt install ./apptainer_*.deb
sudo ./deploy.sh prepare      # 앞 단계는 이미 서 있어 건너뛴다
```

우분투가 아니면 PPA 를 쓸 수 없다 — https://apptainer.org/docs/admin/main/installation.html 대로
먼저 깔고 `prepare` 를 돌린다.

**pgvector** — 온톨로지의 뜻 칸 표(마이그레이션 0015 의 `object_embeddings`)가 쓰는 PostgreSQL 확장이다.
superuser 만 만들 수 있어 마이그레이션이 아니라 `deploy.sh` 가 postgres 계정으로 만든다(`extensions` 스키마).
`prepare` 가 함께 갖춘다 — 패키지(`postgresql-16-pgvector`)는 **번들의 `pgvector_debs/` 가 1순위**(빌드 머신 =
서버와 같은 우분투 24.04 에서 받은 것 — 폐쇄망은 여기서 끝난다), 없으면 닿는 저장소.

- 못 갖추면 `prepare` 는 경고하고 이어 가지만, **`install` · `update` 는 마이그레이션 앞에서 멈춘다**(`update` 는
  서비스를 내리기 **전에** — 옛 판이 그대로 돈다). 고친 뒤 이것만 다시: `sudo ./deploy.sh pgvector`.
- 번들에도 저장소에도 없으면 닿는 PC 에서 `apt-get download postgresql-16-pgvector` 로 받아 옮기고
  `sudo dpkg -i postgresql-16-pgvector_*.deb` 뒤 `sudo ./deploy.sh pgvector`.
- DB 가 다른 서버면 그 서버에서 패키지를 깔고 `sudo -u postgres psql -d <slug> -c 'CREATE SCHEMA IF NOT EXISTS
  extensions; GRANT USAGE ON SCHEMA extensions TO PUBLIC; CREATE EXTENSION IF NOT EXISTS vector SCHEMA extensions'`
  — 이 서버의 `deploy.sh` 는 그 줄을 찍고 지나간다(없으면 마이그레이션이 할 일을 말하며 멈춘다).

---

## 2. 설치

```bash
sudo ./deploy.sh install
```

하는 일:

1. `~/apps/<slug>/{filestore,logs}` 생성 (공용 스토리지 `DATA_DIR` 를 주면 첨부 · `.env` · 백업은 거기 — 「8. 이중화」)
2. `.env` 생성 — **JWT 비밀키를 난수로 만들고 DB 비밀번호를 돌린다**
   (이미 있으면 손대지 않는다. 덮으면 전원이 다시 로그인한다)
3. `app.sif` 배치
4. pgvector 확인(1절 — 못 갖추면 여기서 멈춘다) → 마이그레이션 → 설치 시드 → 업데이트 안내(공지 초안)
5. systemd 유닛 렌더 → `enable` → `start`
6. 준비됨(`/api/health/ready`) 확인
7. 워커 · 타이머 — 해석 워커(`<slug>-worker@N`) · 데이터 작업 워커(`<slug>-dataworker`, 아래 「데이터 작업
   워커」) · 동기화(`<slug>-sync.timer`) · 지표(`<slug>-metrics.timer`) · 백업(백업 폴더를 알 때) 타이머
8. MCP 서버 설치(별도 venv + `<slug>-mcp` 유닛) — 아래 「5b. MCP 서버」. 실패해도 백엔드 배포는 그대로다

> 관리자 **임시 비밀번호가 화면에 한 번만** 찍힌다. 받아 적어 전달한다.
> 첫 로그인에서 변경이 강제된다.
>
> **SSH 로 붙어 있다면** 세션이 끊기는 것만으로 잃는다. 그때는 되찾을 길이
> `reset`(파괴적)뿐이다 — 그 계정이 유일한 관리자이기 때문이다.
> `sudo ./deploy.sh install 2>&1 | tee ~/install.log` 로 받아 두고, 전달한 뒤 지운다.

확인:

```bash
curl http://127.0.0.1:<포트>/api/health
sudo journalctl -u <slug> -f
# 화면: http://<서버>:<포트>/<slug>/ — 단독이든 이중화든 slug 아래다(Standard Platform · CompCore 와 같은 모양,
# HWAX 포털의 /<id>/ 와도 같다). 접두어 없이(http://<서버>:<포트>/) 들어와도 앱이 받는다.
# 해석 작업 워커 — 이것이 안 돌면 작업이 「대기」 에서 움직이지 않는다.
systemctl status '<slug>-worker@1'
# 데이터 작업 워커 — 온톨로지의 일괄 입력 · 내보내기 · 코어 구독이 여기서 돈다.
systemctl status <slug>-dataworker
```

**워커가 살아 있는지는 화면에서 본다** — 관리 → 서버의 「워커 · 솔버」 카드(v0.3.0). 워커마다
상태(기다림 · 작업 중 · 응답 없음) · 집는 솔버 · 깔린 도구(ccx · gmsh · Ansys · Exudyn 판) · 지금 하는 일,
솔버마다 대기 · 실행 중 · 집을 워커 수, 그리고 Ansys 라이선스를 쥔 작업이 보인다. **기다리는
작업이 있는데 그 솔버를 집는 워커가 없으면 맨 위에 빨갛게** 적힌다. 워커는 15초마다 신호를
적고, 2분 끊기면 「응답 없음」 이 되며 그 워커가 잡고 있던 작업은 다른 워커가 곧바로 되살린다
(신호를 안 적는 옛 워커의 작업은 전처럼 3시간 뒤).

### 솔버를 갈라 띄우기 — CalculiX 로 설계점을 동시에 풀려면

**Ansys 는 노드락 라이선스가 하나라 워커도 하나여야 한다.** CalculiX(오픈소스)와 Exudyn(다물체
동역학, 오픈소스)은 라이선스가 없어 코어 수만큼 띄울 수 있다. 섞어 띄우면 CalculiX 를 늘리려다
**Ansys 작업이 라이선스 오류로 실패한다** — 그래서 워커마다 집을 솔버를 정한다:

```bash
cd ~/apps/<slug>
echo SIMULATION_SOLVERS=ansys    > worker-1.env     # 하나만
for i in 2 3 4; do echo SIMULATION_SOLVERS=calculix,exudyn > worker-$i.env; done
sudo systemctl restart '<slug>-worker@*'
journalctl -u '<slug>-worker@2' -n 5    # 「솔버 calculix,exudyn」 이 찍힌다
```

파일이 없는 워커는 **전부** 집는다(설정을 안 건드린 설치는 그대로 돈다). 워커 수 자체는
`WORKER_COUNT` 로 정한다(한 번 주면 기억한다). **STE 클러스터를 켰다면** 집을 풀 곳도 워커마다
정한다(`SIMULATION_PLACES`) — STE 작업은 솔브 동안 워커 자리를 쥔 채 기다리므로 STE 만 집는 워커를
따로 둔다(9.4 「STE 전용 워커」).

**다물체 동역학(Exudyn)을 받는 판으로 올렸다면 `calculix` 만 적힌 `worker-N.env` 에 `,exudyn` 을
더한다** — `deploy.sh` 는 이 파일을 쓰지 않는다(운영자의 파일이다). 안 더하면 다물체 작업이 대기에
남고 「워커 · 솔버」 카드가 「집을 워커가 없다」 고 빨갛게 적는다. Exudyn 은 이미지에 들어 있고
(`requirements-multibody.txt` · 판 고정), 워커는 **그 판일 때만** 다물체를 집는다 — 카드의 「깔린
도구」 에 Exudyn 판이 보인다.

**여러 사람이 함께 쓰면 워커 수가 곧 동시에 도는 해석 수다.** 기본 `WORKER_COUNT=1` 이면 모든
해석이 한 줄로 선다. 줄은 **사람마다 번갈아** 선다(ADR 0011 — 같은 솔버 안에서 도는 작업이 적은
사람 · 오래 못 받은 사람부터 집는다. DOE 수백 점을 건 사람 뒤에서 한 건을 건 사람이 다 기다리지
않는다). 그래도 줄 자체는 워커 수만큼만 움직이므로 워커 수를 서버에 맞춘다 — **`deploy.sh` 가 그
서버를 재서 권장 수를 말한다**(아래 「워커 묶음」). 한 해석이 코어 2개 남짓(CalculiX `OMP_NUM_THREADS`
· Ansys `SOLVER_PROCESSES`) · 큰 해석이면 메모리 몇 GB 를 쓰므로, 코어로도 메모리로도 넘지 않게 —
**앱 · DB 몫을 남긴다.** 서버 화면의 「워커 · 솔버」 는 CalculiX 워커가 하나면 그렇다고 말하고, 작업
상세(와 MCP `job_get`)는 대기 중인 작업이 줄의 어디쯤인지 보여 준다.

```bash
# 예: 16코어 · 64 GB 서버 — 묶음 상한이 코어 14 · 메모리 51 GB 라 권장은 7 개(코어 2개씩)
sudo APP_SLUG=<slug> WORKER_COUNT=6 ./deploy.sh update     # 끝에 「권장 워커 수 N 개 이하」 가 찍힌다
cd ~/apps/<slug>
echo SIMULATION_SOLVERS=ansys > worker-1.env
for i in 2 3 4 5 6; do echo SIMULATION_SOLVERS=calculix,exudyn > worker-$i.env; done
sudo systemctl restart '<slug>-worker@*'
```

### 워커 묶음 — 해석이 서버를 다 먹지 않게(ADR 0012)

**워커 전부가 한 칸의 CPU · 메모리를 나눠 쓴다**(systemd slice `<slug>-workers.slice`). `deploy.sh` 가
설치 · 업데이트 때 **그 서버를 재서**(코어 수 · 메모리) 앱 · DB · 운영체제 몫 — 코어 max(2, 1/8) · 메모리
max(4 GB, 1/5) — 을 남기고 나머지를 묶음 상한으로 쓴다. 상한이 없던 때 운영 서버의 메모리가 바닥나 서버째
멈췄다(2026-10-23).

- **메모리를 넘으면** 운영체제가 **묶음 안의** 가장 큰 솔버 하나를 끊는다 — 그 작업은 「메모리 부족」 으로
  실패하고(화면 · MCP 가 「요소 크기를 키우거나 워커 수를 줄이라」 고 말한다) 서버와 다른 작업은 산다.
  스왑은 못 쓴다 — 스왑으로 버티는 동안 서버 전체가 느려져 멈춘 것과 같다.
- **CPU** 는 묶음이 다 써도 앱 · DB 가 먼저다(우선순위가 낮다 — `CPUWeight` · `Nice`).
- 지금 상한 · 쓰는 양: `sudo ./deploy.sh status` 의 「워커 묶음」 줄, `systemctl status <slug>-workers.slice`.
- 사람이 정하려면(기억한다): `sudo WORKER_CPU_PERCENT=1200 WORKER_MEMORY_MAX=40G ./deploy.sh update`.
  비우려면 `/etc/platform-instances/<slug>.conf` 의 그 줄을 비우고 update.
- **웹(앱 유닛 `<slug>`)도 메모리 상한을 든다**(v0.47.0, SP ADR 0105 §3.3) — `MemoryMax=50%`(서버 물리 메모리의
  절반) · `OOMPolicy=continue` · `OOMScoreAdjust=200`. 해석 워커(묶음) · 데이터 작업 워커(제 `MemoryMax`)는 이미
  막혀 있었고 웹만 없었다 — 웹 하나가 폭주하면 서버 전체의 OOM killer 가 같은 서버의 **PostgreSQL** 을 고를 수
  있었다. 이제 넘치면 uvicorn 작업 프로세스 하나만 죽고 uvicorn 이 다시 띄운다(나머지 요청은 계속 받는다). 평소 웹이
  쓰는 양보다 한참 위라 정상 동작은 닿지 않는다. 바꾸려면 유닛 파일이 아니라 드롭인으로(update 가 유닛 파일을 다시
  쓴다): `sudo systemctl edit <slug>` → `[Service]` 아래 `MemoryMax=8G`(끄기 `MemoryMax=infinity`) →
  `sudo systemctl restart <slug>`. 확인 `systemctl show <slug> -p MemoryMax -p OOMPolicy`, 걸린 흔적
  `journalctl -u <slug> | grep -i oom`. cgroup v2(우분투 22.04 이상)에서 먹는다.

**취소한 작업의 솔버가 남아 돌던 것**(v0.15.0 까지) — 작업을 멈추면 단계 실행기만 멈추고 그것이 띄운
CalculiX · gmsh 가 고아로 남아 계속 돌았다(메모리를 먹는다). 이제 그룹째 멈춘다. 옛 판에서 남은 것은
워커를 다시 띄우면 함께 정리된다(워커가 띄운 것은 워커의 묶음 안에 있다):

```bash
pgrep -a ccx                                  # 도는 CalculiX — 도는 작업 수보다 많으면 고아가 있다
sudo systemctl restart '<slug>-worker@*'      # 워커와 그 묶음의 고아가 함께 끝난다(도던 작업은 다시 줄에 선다)
```

**CalculiX 가 이미지에 있는지**는 서버 화면의 「워커 · 솔버」 카드(깔린 도구 — 워커가 기동 때
찾은 것)에서 보고, 셸에서는 이렇게 본다:

```bash
apptainer exec ~/apps/<slug>/app.sif ccx -v
apptainer exec ~/apps/<slug>/app.sif gmsh -info | head -3
```

없으면 그 서버에서는 CalculiX 를 고른 작업이 「솔버를 못 찾았다」 로 **즉시** 실패한다 —
조용히 다른 솔버로 풀지 않는다(`deploy/NOTICE`).

### DOE 공용 폴더 — CAD 가 내보낸 것을 읽으려면

CAD 플랫폼(CompCore)이 설계점 묶음(DOE) · 설계 하나를 폴더로 내보내고, 이 서버가 **그 폴더를
읽어** 해석을 건다 — 「새 해석 작업」 의 「CAD 폴더에서 선택」(설계 하나든 DOE 든)이 여기를 본다.
컨테이너는 걸어 준 폴더만 보므로 **한 번** 알려 준다(그 뒤로는 기억한다 — 위 표):

```bash
sudo DOE_ROOT_HOST_DIR=/mnt/exchange/CompCore ./deploy.sh update   # 설치 때라면 install
```

`install` · `update` 는 끝에 그 폴더를 **운영 계정으로 읽어 본다** — 읽히면 「CAD 공용 폴더 읽기
확인 … (폴더 N 개)」, 아니면 경고가 찍힌다. 나중에는 `sudo ./deploy.sh status` 의 「CAD 공용 폴더」
칸에서 같은 것을 본다.

**공유 스토리지(NAS)는 재부팅 뒤에도 붙어 있어야 한다** — `/etc/fstab` 에 `_netdev` 로 넣는다.
빠지면 증상은 「CAD 폴더에서 선택」 이 폴더를 못 읽는 것이고, 원인은 배포가 아니라 마운트다:

```bash
mount | grep exchange          # 아무것도 안 나오면 안 붙어 있다
# /etc/fstab 예 (NFS) — _netdev: 네트워크가 올라온 뒤에 붙인다
# nas01:/exchange  /mnt/exchange  nfs  defaults,_netdev  0  0
sudo mount -a && mount | grep exchange
```

| | |
| --- | --- |
| 무엇을 거나 | 호스트의 그 폴더 → 컨테이너의 `/data/doe`, **읽기 전용** |
| `.env` | `DOE_ROOTS=/data/doe` 를 자동으로 채운다(컨테이너 안에서 보는 경로) |
| 안 주면 | 「새 해석 작업」 의 「CAD 폴더에서 선택」 이 「공용 폴더가 설정돼 있지 않습니다」 라고 말한다. 「파일 직접 업로드」 는 그대로 된다 |
| 권한 | **읽기만 하면 된다.** 가져올 때 STEP 을 작업 폴더로 복사하므로 원본은 손대지 않는다 |
| CAD 쪽과의 관계 | CompCore 의 `DOE_EXPORT_ROOT` 와 **같은 실제 폴더**여야 한다. 두 서버가 다른 기계면 공유 스토리지(NFS · SMB)를 양쪽에 마운트한다 — 경로 이름은 서로 달라도 된다 |

> **공유 스토리지가 없는 배치라면** 폴더로는 주고받을 수 없다. 그때는 CAD 쪽에 번들 내려받기
> API 를 두고 이 서버가 받아 오는 방식이 필요하다 — 아직 없다(정해지면 이 자리에 설정이 는다).

### 온톨로지 — Standard Platform 허브를 코어 구독으로 받는다

이 판(마이그레이션 0015)부터 온톨로지는 **Standard Platform(SP)의 온톨로지 모듈 그대로다**(ADR 0015) — 타입 ·
객체 · 관계를 여기서도 만들고 고칠 수 있고, SP 허브가 **코어로 공개한** 타입은 **코어 구독**(SP ADR 0085)으로
받는다. **`.env` 에 적지 않는다** — 화면에서 한 번 넣는다.

1. SP 시스템 관리자에게 **이 서버 전용** 개인 접근 토큰을 받는다 — 범위는 `core:read`.
   (토큰은 시스템마다 따로 — 한 곳을 끊어도 나머지가 산다.)
2. 시스템 관리자로 **관리 › 데이터 소스 › 「코어 구독」** 에서 허브 주소와 토큰을 넣는다.
3. 동기화 타이머(`<slug>-sync.timer`, 5분마다 — 돌리는 것은 아래 데이터 작업 워커)가 차례가 된 구독을 **먼저
   확인한다** — 허브의 공개 타입 정의를 맞추고(새 타입 · 새 칸은 자동, 저장값을 잃을 수 있는 변경은 화면의
   「정의 검토 대기」 로), 공개 타입마다 소스를 두고 받는다. 허브에 공개 타입이 늘어도 토큰을 다시 넣지 않는다.
4. 첫 받기가 끝나면 **건수 · 표본을 SP 화면과 대조한다.**

- 확인이 실패하면(허브에 닿지 못함 · 토큰 거절) 그 구독에 「확인 실패」 와 까닭이 남고 다음 차례에 다시 본다.
- **0015 는 옛 수신 표 넷(`ontology_*`)을 지운다** — 구독으로 다시 받기 전까지 받던 기준정보(DOE 의 차종 이름
  등)가 빈다. **갱신한 날 구독을 걸고 첫 받기까지 끝낸다.**
- **옛 수신 설정은 이제 읽지 않는다** — `.env` 의 `ONTOLOGY_SOURCE_URL` · `ONTOLOGY_SOURCE_TOKEN` ·
  `ONTOLOGY_SYNC_MINUTES` · `ONTOLOGY_FULL_DAYS` 는 지워도 되고 남겨도 된다(앱이 무시한다). 그 토큰이 `core:read`
  면 코어 구독에 그대로 넣어도 된다.
- 상태 `systemctl list-timers <slug>-sync.timer` · 로그 `journalctl -u <slug>-sync` · 끄기
  `sudo SYNC_ENABLED=0 ./deploy.sh update` · 손으로 한 번 `sudo systemctl start <slug>-sync`(차례가 된 것만).
  결과는 화면 「작업」 과 소스의 「최근 동기화」 에 남는다.
- **뜻으로 찾기 · 리랭커는 기본으로 끈다**(`EMBEDDING_BACKEND=off` · `RERANK_BACKEND=off` — 이 배포는 Ollama ·
  리랭커를 깔지 않는다). 켜려면 서버에 Ollama 를 따로 세워 임베딩 모델(`bge-m3`, 1,024차원)을 받고 `.env` 에
  `EMBEDDING_BACKEND=ollama` · `OLLAMA_BASE_URL` 을 적은 뒤 `sudo systemctl restart <slug> <slug>-dataworker`.
  서버 화면의 「뜻으로 찾기」 가 닿는지 · 모델 · 차원을 보인다.

### 데이터 작업 워커 — 일괄 입력 · 내보내기 · 코어 구독 · 지표 세기

`<slug>-dataworker` 하나가 온톨로지의 오래 걸리는 일(일괄 입력 · 내보내기 · 코어 구독 · 지표 세기 · 지식 그래프
지도 · 오래된 것 정리)을 돌린다 — **해석 워커와 다른 프로세스 · 다른 표**다. 안 돌면 그 일들이 화면 「작업」 에서
「대기」 에 머문다. 두 서버에 하나씩 떠도 같은 작업을 두 번 안 집는다.

- **해석 묶음 밖에서 제 칸을 쓴다** — 앱 · DB · 운영체제 몫 안에서 코어 하나(CPU 100%)와 그 몫의 1/4 메모리(최소
  1G — 64 GB 서버면 약 3.2G, 8 GB 면 1G), 스왑 없음. 묶음 안에 두면 솔버가 칸을 채운 동안 구독 · 일괄 입력이
  기다리고, 이 워커가 메모리를 늘리면 묶음 안의 **솔버**가 끊긴다. 넘으면 운영체제가 이 워커만 끊는다 — 하던
  작업은 다시 뜬 워커가 되살린다.
- **큰 일괄 입력 · 내보내기가 상한에 닿으면 올린다**(한 번 주면 기억한다):
  `sudo DATAWORKER_MEMORY_MAX=<값> ./deploy.sh update` — 서버 메모리에 맞게 — 앱 · DB · 운영체제 몫(메모리의 1/5, 최소 4 GB) 안에서(예: 64 GB 서버면 6G) · CPU 는 `DATAWORKER_CPU_PERCENT=200`(코어 둘).
  지금 값은 `sudo ./deploy.sh status` 의 「데이터 워커」 줄.
- **꺼 둘 수 있다** — `sudo systemctl disable --now <slug>-dataworker`. `update` 는 꺼 둔 워커를 다시 켜지 않는다
  (켜기: `sudo systemctl enable --now <slug>-dataworker`).
- 상태 · 로그: `systemctl status <slug>-dataworker` · `journalctl -u <slug>-dataworker -n 50`.
- **알림 · 웹훅 전송 기록도 한 시간마다 치운다**(v0.47.0 전에는 지우지 않아 쌓이기만 했다, SP ADR 0105 §3.1).
  알림은 **읽은 것 90일 · 안 읽은 것 180일**(`NOTIFICATION_READ_RETENTION_DAYS` · `NOTIFICATION_UNREAD_RETENTION_DAYS`,
  만든 때로 잰다), 웹훅 전송 기록(본문을 통째로 든다)은 **보낸 것 30일 · 포기한 것 90일**
  (`WEBHOOK_DELIVERY_OK_RETENTION_DAYS` · `WEBHOOK_DELIVERY_FAILED_RETENTION_DAYS`, 보낸 때 — 없으면 만든 때로 잰다) —
  보낼 것(pending)은 아무리 오래돼도 안 지운다. 어느 것이든 0 이면 안 지운다. 감사 기록(변경 이력)은 상관없이 안
  지운다. 처음 올린 날의 첫 정리가 그동안 쌓인 것을 지운다 — 한 번에 다 지우지 않고 덩어리마다 커밋하며(알림 5만 ·
  전송 기록 2만 줄씩, 한 차례에 스무 덩어리), 넘는 것은 한 시간마다 이어서. 포기한 전송이 지워지면 홈의 「보내기를
  포기한 웹훅 전송」 수도 준다.
- **예상보다 오래 실행 중인 데이터 작업은 시스템 관리자에게 알린다**(v0.47.0, SP ADR 0105 §3.2). 박동은 살아 있는데
  끝나지 않는 작업(잠금을 기다리며 멈춘 질의 · 끝나지 않는 외부 읽기)은 「멎은 작업 복구」 가 거두지 않는다 — 살아 있는
  워커의 것은 일부러 안 빼앗는다. 그래서 종류마다 예상 최대 소요(지도 · 밤 그래프 계산 12시간 · 일괄 입력 · 묶음 같은
  파일 · 두 단계 6시간 · 타이머 3시간 · 웹훅 보내기 30분 · 데이터 소스 동기화 · 지표 다시 계산 6시간 · 뜻 찾기 계산
  12시간 · 별칭 후보 셈 1시간)를 두고, 넘긴 작업은 **작업마다 한 번** 알린다(「작업 「…」 이(가) 예상보다 오래 실행
  중입니다」 — 알림을 누르면 그 작업). **작업을 죽이지는 않는다** — 진행(단계 · 수)이 멈춰 있으면 사람이 취소하거나
  `sudo systemctl restart <slug>-dataworker`. 지금 몇 개인지는 서버 화면 「쌓인 것」 의 「예상보다 오래 실행 중인 작업」.
  큰 설치에서 정상적으로 오래 걸리면 `.env` 의 `JOB_OVERRUN_FACTOR`(기본 1 — 모든 문턱에 곱한다, 0 이면 안 알림)를
  올린다. **해석 작업(해석 워커)은 상관없다** — 솔버 시간 제한이 따로 끊는다.
- **지표 타이머**(`<slug>-metrics.timer`) — 매시간(:30) 차례가 된 지표마다 작업을 넣는다(세는 것은 이 워커).
  「매일 밤」 지표는 `.env` 의 `METRICS_NIGHT_HOUR`(기본 2시, 서버 현지 시각)에만 센다. 상태
  `systemctl list-timers <slug>-metrics.timer` · 끄기 `sudo METRICS_ENABLED=0 ./deploy.sh update`.

> **워커 수는 한 번 정하면 기억한다** — `sudo WORKER_COUNT=4 ./deploy.sh update`(기본 1).
> 워커 하나가 한 번에 작업 하나를 돌린다. 1.5단계에서 진짜 Mechanical 이 붙으면
> **라이선스 수를 넘기지 않는다** — 넘긴 워커는 라이선스 오류로 실패한다.
> 줄여서 다시 깔면 남는 인스턴스는 `deploy.sh` 가 내린다.

---

## 3. 갱신

```bash
# 새 번들을 풀고 그 안에서
cat CHANGES.md          # 판 기록 — 먼저 읽는다
sudo ./deploy.sh update
```

**먼저 번들의 `CHANGES.md`(판 기록)를 읽고, `sudo ./env-check.sh` 로 운영 `.env` 를 본다**(읽기만 한다 — 이 서버의
설치 전부를, 문제마다 한 줄). 판 기록에는 앞 릴리스 이후 바뀐 것, DB 마이그레이션(⚠ 는 데이터를 지우는 것), 새로 생긴
`.env` 값, 되돌리기가 되는지가 있다. 릴리스 본문도 같은 글이다. 서버가 판을 건너뛰어 왔으면 그 사이 판의
것은 각 릴리스의 기록에 있고, update 가 **지금 DB 기준으로** 다시 센다(아래 4).

**스크립트도 새 번들의 것을 쓴다** — 옛 `deploy.sh` 로 새 SIF 를 깔면 그 릴리스가
기대하는 단계가 통째로 안 돌고, 안 돌았다는 사실은 아무 데도 안 적힌다. 번들
안에서 실행하면 저절로 그렇게 된다.

**서비스를 내리기 전에 이것들을 본다** — 여기서 멈추면 서비스는 그대로 돈다.

1. pgvector(1절) — 못 갖추면 멈춘다.
   새 판이 뜰 비밀인가 — `JWT_SECRET` 이 기본값 · 예시의 자리표(`REPLACE_…`)이거나 적어 둔 `HEAX_SSO_SECRET` 이
   자리표면 앱이 기동을 거부하므로 여기서 멈춘다(누구나 아는 값이라 토큰을 위조할 수 있다). 32자 미만은 경고만 찍고
   간다 — 앱은 뜬다. 규칙은 번들의 `env-check.sh --secrets` 하나다(SP ADR 0105 §1.4).
2. 판이 내려가지 않나 — 깔린 이미지의 판보다 이 번들이 옛 판이면 멈춘다(옛 번들 폴더에서 친 것). 정말 내리려면
   `sudo ALLOW_DOWNGRADE=1 APP_SLUG=<slug> ./deploy.sh update`.
3. 새 이미지를 설치 폴더 옆(`app.sif.new`)에 놓고, 그 이미지가 지금 DB 를 아는지(`alembic current`) 본다 — DB 가
   이 번들보다 앞선 판이면 멈춘다.
4. 이번 갱신의 DB 마이그레이션 — **지금 DB 부터** 끝까지를 세어 보인다(「DB 마이그레이션 n개(지금 … 부터)」).
   데이터를 지우는 것(⚠ 표 · 칸 지우기)이 있으면:
   - 백업 폴더를 알면(`DATA_DIR` · `BACKUP_HOST_DIR`) **옛 판이 도는 동안 백업을 한 번 받는다**(번들의 `backup.sh`,
     밤 백업 뒤에 바뀐 것까지). 못 받으면 멈춘다. 받지 않고 가려면 `SKIP_UPDATE_BACKUP=1`.
   - 백업 폴더를 모르면 최근 백업을 보이고 「계속할까요? [y/N]」 을 묻는다 — 터미널이 아니면 멈춘다. 백업을
     확인했고 묻지 않고 가려면 `sudo CONFIRM_DROPS=1 APP_SLUG=<slug> ./deploy.sh update`.
5. 이 설치의 타이머(동기화 · 지표 · 백업)를 **잠시 멈추고**, 그중 지금 도는 것이 있으면 끝나기를 기다린다(기본
   300초 — `UPDATE_WAIT_SECONDS=<초>`). 백업의 `pg_dump` 는 표마다 읽기 잠금을 쥐어 그 사이 마이그레이션이 서비스를
   내린 채 기다린다. 멈춘 타이머는 update 가 **끝나는 모든 길에서** 다시 켠다(성공 · 실패 · Ctrl-C · ssh 끊김).
6. **도는 해석** — 갱신은 해석 워커를 다시 띄운다. 도는 것이 있으면 목록을 보이고 고르게 한다:
   - `sudo UPDATE_RUNNING=wait APP_SLUG=<slug> ./deploy.sh update` — **도는 해석이 끝날 때까지 기다린 뒤** 갱신한다
     (기다리는 동안 워커가 대기 작업을 새로 집을 수 있다. 상한은 `UPDATE_WAIT_SOLVES=<초>`, 기본 끝까지).
   - `sudo UPDATE_RUNNING=requeue APP_SLUG=<slug> ./deploy.sh update` — 지금 멈춘다. 워커가 그 해석을 **다시 대기**로
     돌리고(실패가 아니다, 시도로 세지 않는다) 다시 켠 뒤 처음부터 다시 푼다(ADR 0016). **지금 깔린 판이 이 기능
     앞의 판이면**(이 기능이 든 판으로 올리는 첫 갱신) 옛 워커가 하던 해석을 끝내려다 5분 뒤 끊기고, 다른 워커가
     되살린다(시도 한 번으로 센다) — 그때는 `wait` 가 낫다.
   - 고르지 않으면 터미널에서는 묻고, 스크립트로 돌면 **멈춘다**(서비스는 그대로).

그다음 앱 · 데이터 작업 워커 · 해석 워커를 내리고(해석 워커는 새 유닛으로 한꺼번에), 이미지를 갈고, 마이그레이션 →
업데이트 안내(공지 초안)를 넣고 다시 켠다.

**마이그레이션은 잠금을 60초까지만 기다린다**(`lock_timeout`) — 넘으면 실패하고 아래처럼 되돌린다. 남이 표를 쥐고
있던 것이다(백업 · 긴 작업) — 그것이 끝난 뒤 다시 친다.

**내린 뒤에 실패하면**(마이그레이션 오류 등) 직전 이미지로 되돌리고 워커까지 다시 켠다 — 마이그레이션은 한
트랜잭션이라 실패했으면 DB 는 그대로다. 같은 판을 다시 칠 때는 `app.sif.prev` 를 덮지 않는다.

**다시 켠 뒤 준비됨(`/api/health/ready`)이 설 때까지** 되돌리기를 쥔다(기본 약 120초 — `UPDATE_READY_SECONDS=<초>`).
기동하다 죽거나 503 이면 「새 판(…)이 준비되지 않았습니다」 를 찍고 직전 이미지로 되돌려 다시 켠 뒤 **0 이 아닌 값으로
끝난다.** 이때 마이그레이션은 이미 적용돼 있다(옛 판이 새 DB 구조 위에서 돈다). 원인은 `journalctl -u <slug> -n 80`.

**배포 뒤 공지 화면에서 업데이트 안내를 읽고 발행한다.** 판마다의 안내 글이 번들에
실려 와 공지 **초안**으로 들어온다(`run_notices` — 마이그레이션 뒤, 실패해도 배포는
계속). 초안은 시스템 관리자만 본다 — 읽어 보고 그 서버에 안 맞는 말을 고친 뒤
「발행」(하나) 또는 「배포 안내 초안 모두 발행」(손으로 쓴 초안은 빠진다). 발행한 안내는 그 판의 날짜에 선다. 같은 판은
두 번 안 들어오고, 지운 초안도 다음 배포에 되살아나지 않는다. 처음 이 판으로 올리면
지난 판들의 안내가 한꺼번에 초안으로 들어온다.

직전 이미지는 `app.sif.prev` 로 남는다. 갱신은 끝났는데 새 판에 문제가 있어 손으로 되돌릴 때:

```bash
sudo systemctl stop <slug> <slug>-dataworker '<slug>-worker@*'
sudo mv ~/apps/<slug>/app.sif.prev ~/apps/<slug>/app.sif
sudo systemctl start <slug> <slug>-dataworker <slug>-worker@1   # 워커 수만큼(@1 @2 …)
```

**파일만 되돌아간다 — 마이그레이션은 취소되지 않는다.** 파괴적 마이그레이션
(표 · 칸 지우기 · 이름 바꾸기)을 적용했다면 DB 는 갱신 전 백업에서 따로 복구해야 한다(4절 「실제로 되돌릴 때」).
이번 판이 그런 판인지는 `CHANGES.md` 의 「갱신 전에 볼 것」 과 update 의 「DB 마이그레이션」 줄이 말한다.

---

## 4. 백업

```bash
./backup.sh -i ~/apps/<slug> -o ~/backup/<slug>
```

**DB 와 첨부를 같은 시각에 함께 받는다.** 둘 중 하나만 받으면 복구되지 않는다.

첨부는 미러 한 벌(`<백업>/filestore/`)이지만 **미러에서 바로 지우지 않는다** — 원본에서 사라진 파일(첨부 정리 ·
실수로 지움 · 빈 폴더로 다시 마운트)은 그날 밤 `<백업>/filestore-deleted/<YYYYmmdd>/` 로 **같은 경로 그대로** 옮기고
14일(`KEEP_DELETED_DAYS`) 뒤에 지운다. 데이터 작업의 파일(`_jobs/`) · 받다 만 업로드(`_incoming/`) · 작업 파일의
내용(DB 의 `job_files.data`)은 담지 않는다(임시물이다).

**한 번에 미러의 절반 넘게(그리고 100개 넘게) 지우게 되면 그날은 안 지운다** — 새 파일만 복사하고 `LAST_BACKUP.txt` 에
「경고 : 첨부 미러의 삭제를 건너뜀 …」 을 남긴다(`sudo ./deploy.sh status` 가 보인다). 원본(`FILESTORE_DIR`)이 비었거나
다른 곳을 가리키는지 먼저 본다. 정말 지운 것(대량 정리)이면 한 번만 허락한다 — 지운 것은 그 칸으로 간다:

```bash
sudo -u <계정> ALLOW_MASS_DELETE=1 ~/apps/<slug>/backup.sh -e <.env> -f <첨부 폴더> -o <백업 폴더>
```

매일 받게 하려면 systemd 타이머로 건다 — `deploy.sh` 가 백업 폴더를 알면(`DATA_DIR`, 또는
`sudo BACKUP_HOST_DIR=<폴더> ./deploy.sh update`) `<slug>-backup.timer` 를 스스로 건다(매일 03:00,
이중화의 대기 서버는 03:30 — 그날 것이 이미 있으면 건너뛴다). 같은 백업 폴더에는 한 번에 한 곳만
받는다(v0.47.0, SP ADR 0123 M5) — 다른 곳이 받는 중이면(백업 폴더의 `.backup.lock`) 끝나기를 기다렸다가, 그쪽이
받았으면 건너뛰고 실패했으면 이어서 받는다(기다리는 상한 `LOCK_WAIT_SECONDS`, 기본 6시간 — 넘으면 실패 없이
건너뛴다). 백업 폴더의 저장소가 잠금을 받지 않으면(lockd 가 막힌 NFSv3 등) 「경고: 백업 폴더를 잠그지
못했습니다 …」 를 남기고 잠그지 않고 받는다. **단독 서버는 달라지는 것이 없다** — 백업 폴더에 `.backup.lock`
파일 하나가 생길 뿐이다. 손으로 걸려면 `backup.sh` 머리말에 유닛 예시가 있다. **앱 프로세스에 넣지 않는다** —
앱이 죽은 날 백업도 조용히 죽는다.

- **손으로 받을 때는 운영 계정으로 받는다** — 위 예처럼 `sudo -u <계정> …/backup.sh`. root 로 처음 받으면
  `.backup.lock` 이 root 것이 되어, 운영 계정으로 도는 타이머 · 갱신 전 백업이 그 파일을 열지 못하고 「경고: 백업
  폴더를 잠그지 못했습니다(…)」 를 남긴 채 잠그지 않고 받는다(받기는 된다). 이미 그렇게 됐으면
  `sudo chown <계정>: <백업 폴더>/.backup.lock`.
- **받다 만 덤프**(`db/db-<시각>.dump.part`)는 이름의 시각이 `STALE_PART_HOURS`(기본 12시간) 지난 것만 지운다(로그
  「받다 만 오래된 덤프 삭제: …」) — 그보다 젊은 것은 다른 서버가 쓰는 중일 수 있다. 자기 덤프가 실패하면 그 `.part` 는
  스스로 치운다. 예전에는 받다 만 덤프를 모두 지워, 이중화에서 늦게 끝난 서버가 날마다 실패했다.
- 이중화에서 **대기 서버의 백업 유닛이 오래 activating 이면** 주 서버가 끝나기를 기다리는 중이다(최대
  `LOCK_WAIT_SECONDS`) — 로그(`journalctl -u <slug>-backup`)의 「같은 백업 폴더에 다른 곳이 받는 중입니다 — 끝나기를
  기다립니다(최대 21600초).」 가 그 표시다. 잠금이 서버 사이로 전해지지 않는 저장소(NFSv3 `nolock` · 일부 SMB)면 두
  서버가 함께 받을 수 있다(서로의 받다 만 덤프는 지우지 않아 실패는 없다) — 그날은 덤프가 두 벌이고, `KEEP_DAILY` 는
  벌 수로 세므로 남는 날수가 준다.

그리고 `.env` 에 적어 둔다:

```
BACKUP_DIR=/home/<계정>/backup/<slug>
```

적어 두면 앱이 마지막 덤프 시각을 읽어 **36시간이 넘으면 홈의 「남은 일」 에
올린다.** 안 적으면 백업이 멈춘 것을 **복구가 필요한 날**에야 알게 된다.

### 한 번은 실제로 복구해 본다

```bash
sudo ./restore.sh -b ~/backup/<slug> -d <slug>_restore_check
```

**DB 가 있는 서버에서 `sudo` 로** 돌린다 — DB 를 만들고 이름을 바꾸는 일과 pgvector 확장은 그 서버의
postgres 계정이 한다(앱 계정에 `CREATEDB` 를 주지 않는다). 그 전에 그 postgres 가 앱이 쓰는 바로 그
클러스터인지 견주고, 다르거나 DB 가 대기(복제본)면 아무것도 안 바꾸고 멈춘다. 표를 푸는 것(pg_restore)은
앱 계정이다.

받아만 두고 복구를 해 본 적이 없는 백업은 백업이 아니다. `restore.sh` 는 되돌린 뒤
**DB 가 가리키는 파일이 실제로 있는지 세어 본다** — 하나라도 없으면 거기서 멈춘다.
확인용에 `-i` · `-F` 는 붙이지 않는다 — 첨부는 백업 안의 것으로 견준다.

### 실제로 되돌릴 때

```bash
# DB 에 붙는 것을 먼저 멈춘다(타이머도) — 붙어 있으면 이름을 못 바꾼다
sudo systemctl stop <slug> '<slug>-worker@*' <slug>-dataworker <slug>-mcp <slug>-sync.timer <slug>-metrics.timer
sudo ./restore.sh -b ~/backup/<slug> -d <slug> -i ~/apps/<slug> -f
sudo systemctl start <slug> <slug>-dataworker <slug>-mcp <slug>-sync.timer <slug>-metrics.timer <slug>-worker@1   # 워커 수만큼
```

**지워진 첨부 몇 개만 되살릴 때**(DB 는 그대로) — 그 파일이 미러에서 빠진 날의 칸에서 같은 경로로 되돌린다.
14일 안이어야 한다:

```bash
ls ~/backup/<slug>/filestore-deleted/                  # 날짜마다 그날 미러에서 빠진 것
sudo -u <계정> rsync -a ~/backup/<slug>/filestore-deleted/<YYYYmmdd>/ ~/apps/<slug>/filestore/
```

운영 DB 를 먼저 지우지 않는다. 순서는 이렇다:

1. 덤프를 읽어 본다(`pg_restore -l`) — 못 읽거나 표의 행이 없으면 **아무것도 안 바꾸고** 멈춘다.
2. 임시 DB `<slug>__restoring` 에 푼다 — 정렬(LC_COLLATE · LC_CTYPE · ICU)은 지금 DB 와 같게 만든다. 덤프가 pgvector 를
   들고 있으면 그 확장을 먼저 만든다(postgres 계정). 중간에 멈췄거나 표 · 행 · 색인 · 제약을 못 넣었으면 임시 DB 를
   지우고 멈춘다. 운영 DB 는 그대로다.
3. 그때서야 이름을 바꾼다 — 지금 DB 는 `<slug>__before_restore_<시각>` 으로 **남기고** 임시 DB 를 `<slug>` 로. 끝에 옛
   DB 를 지우는 `dropdb` 와 되돌리는 명령이 찍힌다 — 앱을 띄워 확인한 뒤에 지운다(디스크를 운영 DB 한 벌만큼 더 쓴다).

DB 에 접속이 남아 있으면 이름을 못 바꾼다 — 풀기 전에 멈추고 누가 붙어 있는지 적는다(끊지 않는다). 첨부는 백업의
것을 더하고 덮을 뿐 **백업 뒤에 올린 파일을 지우지 않는다**.

---

## 5. 초기화 (파괴적)

```bash
sudo ./deploy.sh reset
```

DB 를 지우고 다시 만들며 첨부도 지운다. `.env`·DB 역할·systemd 유닛은 남는다.
**DB 이름을 그대로 입력해야 진행된다.**

되묻는 자리가 있으므로 **원격에서는 `ssh -t`** 로 붙는다. 아니면 그 물음에서
읽기가 실패하고, 아무것도 안 지운 채 오류로 끝난다.

---

## 5b. MCP 서버 (Claude 연동)

`deploy.sh install`/`update` 가 **MCP 서버까지 설치**한다 — 별도 venv + (번들에 동봉된 휠로) **오프라인 pip
설치** + `<slug>-mcp` systemd 서비스. 사용자는 Claude 에서 해석을 걸고, 결과를 읽고, 설계점 · 실측과 견준다
(도구 20개 — 저장소의 `mcp_server/README.md`, 결정은 `docs/adr/0010-해석용-MCP.md`).

- **상태**: `sudo systemctl status <slug>-mcp` / 로그 `journalctl -u <slug>-mcp -f`
- **끄기**: `sudo MCP_ENABLED=0 ./deploy.sh update` (유닛은 별도 `systemctl disable --now <slug>-mcp`)
- **주소**: `http://<서버>:<앱포트+2>/mcp` — **`<slug>` 접두어가 붙지 않는다.** 접두어가 붙는 형태
  (`https://<도메인>/<slug>/mcp`)는 **메인 서버 nginx 뒤에서만** 성립한다(조각이 그 길을 MCP 로 넘긴다).
  화면(「내 정보 › AI 도구 연결」)이 보여 주는 주소는 **들어온 주소로 판단한다**: 표준 포트(80 · 443)면 접두어
  형태, 앱 포트로 직접이면 `+2` 형태. 그 둘로 안 되는 구성(표준이 아닌 포트의 프록시, **HWAX 포털 뒤**)은
  `.env` 에 `MCP_PUBLIC_URL=http://<서버>:<MCP 포트>/mcp` 를 적어 정본을 준다.
- **포트**: `BUILD_INFO` 의 `mcp_port` — **앱 포트 +2**(8072). 바꾸려면 `sudo MCP_PORT=<포트> ./deploy.sh update`.
- **사진 업로드 안내의 주소**(`attachment_upload_prepare` 의 curl 줄): `MCP_PUBLIC_URL` 이 있으면 그것, 없으면
  들어온 `Host`(호스트 이름[:포트] 모양만 — 모양이 아니면 curl 을 주지 않고 `MCP_PUBLIC_URL` 을 적으라고 말한다).
  `X-Forwarded-Host` 는 **`MCP_TRUST_PROXY=1`** 인 설치에서만 본다 — `.env` 가 아니라 MCP 유닛 드롭인이다
  (`sudo systemctl edit <slug>-mcp` 에 `[Service]` · `Environment=MCP_TRUST_PROXY=1`, 갱신이 유닛을 다시 써도
  남는다). **`Host` 를 바꿔 넘기는 프록시 뒤에서만** 켠다 — 켰는데 프록시가 아니면 아무나 그 머리로 업로드 안내의
  주소를 남의 호스트로 바꾼다. 포털 nginx 는 `Host` 를 그대로 넘기므로 켤 일이 없다(SP ADR 0105 §1.1).
- **살아 있나 보기**: `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:<mcp포트>/mcp` → **406 · 400 이면
  정상**(스트리밍 규약이라 평범한 GET 에는 그렇게 답한다), `404` 면 앱에 물은 것, 연결 실패면 서비스가 안 떴다.
- **외부 노출**: 기본 `0.0.0.0` — 사람들의 Claude · HWAX 게이트웨이가 밖에서 부르라고 있다(단독 · 이중화 모두,
  Standard Platform · CompCore 운영과 같은 모양). 인증은 백엔드가 토큰으로 하고 앱 포트와 드러나는 면이 같다.
  이 서버 안에서만 쓰려면 `sudo MCP_HOST=127.0.0.1 ./deploy.sh update` — 고른 값은 설치 기록
  (`/etc/platform-instances/<slug>.conf` 의 `MCP_HOST`)에 남아 다음 `update` 가 지킨다. v0.14.0 까지는 단독 서버의
  기본이 `127.0.0.1` 이었다 — 그렇게 깔린 서버는 다음 `update` 가 연다(사람이 고른 값이 아니라서).
- **Host 보호**: 비-localhost 로 열면 DNS rebinding 보호를 끈다(사내망 가정 — 인증은 백엔드가 토큰으로 한다).
  더 단단히 하려면 `MCP_ALLOWED_HOSTS="<서버호스트>:<mcp포트>,<서버IP>:<mcp포트>"` — 지정한 Host 만 받고 나머지는
  421 이다(이 값도 유닛에 남는다).
- **사용자 등록(각자)** — 토큰은 화면의 「내 정보」 에서 발급(해석을 걸게 하려면 `simulations:write` 범위도).
  「AI 도구 연결」 이 Claude Code · Desktop · Gemini · Codex 용 명령을 그 토큰으로 채워 준다.
- **오프라인 휠이 없던 빌드**라면 MCP 만 설치가 건너뛰어진다(백엔드는 정상). 그땐 호스트에서
  `cd <INSTALL_DIR>/mcp_server && ./venv/bin/pip install -r requirements.txt` 후 서비스 재기동.

---

## 6. 한 서버에 여러 플랫폼

같은 번들의 인스턴스든 다른 제품군이든 **slug 하나로 전부 갈린다**:

| | 값 |
| --- | --- |
| 설치 경로 | `~/apps/<slug>` |
| 데이터베이스 · 역할 | `<slug>` |
| systemd 유닛 | `<slug>.service` · `<slug>-backup.timer` |
| 포트 | 설치 때 준 `APP_PORT` (없으면 `BUILD_INFO` 의 `port`) (플랫폼마다 10씩 벌린다) |

**slug 가 겹치면 서로를 덮어쓴다.** 유닛 이름이 같으면 나중 배포가 앞의 것을
그대로 지우고, 그 사실은 아무 데도 안 적힌다. 설치된 인스턴스는 `/etc/platform-instances/` 에
한 파일씩 있다 — 어느 것이 있는지는 `ls` 로 본다.

---

## 7. 겪게 될 것들

전부 **증상이 원인을 안 가리키는** 부류다.

| 증상 | 원인과 해결 |
| --- | --- |
| `apptainer: command not found` | `sudo ./deploy.sh prepare` — 공식 PPA 를 더해 깐다. 폐쇄망이면 `.deb` 로 먼저(1. 서버 준비) |
| `prepare` 가 `Unable to locate package apptainer` 로 멈춘다 | **v0.1.0 번들이다** — PPA 없이 apt 에서 찾았다. 새 번들로 다시 돌리거나 `sudo add-apt-repository -y ppa:apptainer/ppa && sudo apt-get update` 후 `prepare` 를 다시 |
| 서비스가 `failed` | `journalctl -u <slug> -n 50` |
| **파일 업로드에서 `Read-only file system`** | `.env` 의 `FILESTORE_DIR` 가 bind-mount 밖을 가리킨다. `/data/filestore` 여야 한다 |
| 모든 페이지가 JSON 404 | SIF 에 `frontend/dist` 가 없다. 라우팅 버그처럼 보이지만 아니다 |
| 운영이 development 로 뜬다 | `.env` 에 BOM 이 붙어 **첫 줄 키만 조용히 무시**됐다 |
| 기동 거부: `JWT_SECRET` | 기본값 그대로다. 그것이 의도다 — `.env` 에 난수를 넣는다 |
| `connection refused` (DB) | `systemctl status postgresql`, `.env` 의 포트 확인 |
| `install` · `update` 가 「pgvector 를 갖추지 못해 멈춥니다」 | 1절 「pgvector」 — 번들의 `pgvector_debs/` 나 저장소에서 패키지를 깔고 `sudo ./deploy.sh pgvector`. `update` 는 서비스를 내리기 전에 멈춘 것이라 옛 판이 그대로 돈다 |
| `update` 가 「도는 해석이 N개 있어 멈춥니다」 | 스크립트로 돌린 갱신이라 묻지 못했다 — 3절 6: 끝날 때까지 기다리려면 `UPDATE_RUNNING=wait`, 지금 멈추고 다시 대기로 돌리려면 `UPDATE_RUNNING=requeue` |
| 해석 단계에 「워커가 멈춰(갱신 · 다시 띄움) 이 단계에서 내렸습니다 — 다시 대기합니다」 | 실패가 아니다 — 갱신 · `systemctl restart` 때 워커가 그 해석을 다시 대기로 돌렸다(ADR 0016). 다음 워커가 처음부터 다시 푼다 |
| **일괄 입력 · 내보내기 · 코어 구독이 「대기」 에서 안 움직인다** | 데이터 작업 워커가 안 돈다 — `systemctl status <slug>-dataworker`(꺼 둔 것이면 `is-enabled` 가 `disabled` — `sudo systemctl enable --now <slug>-dataworker`). 큰 작업에서 되풀이해 끊기면 메모리 상한이다(`journalctl -u <slug>-dataworker` 에 oom) — `sudo DATAWORKER_MEMORY_MAX=<값> ./deploy.sh update`(서버 메모리에 맞게 — 2절 「데이터 작업 워커」) |
| 갱신 뒤 온톨로지의 기준정보(DOE 의 차종 이름 등)가 비었다 | 0015 가 옛 수신 표를 지웠다 — 2절 「온톨로지」 대로 코어 구독을 걸고 첫 받기를 한다. `.env` 의 옛 `ONTOLOGY_SOURCE_*` 는 더 읽지 않는다 |
| 서버 화면의 「뜻으로 찾기」 가 꺼짐 | 기본이다(이 배포는 Ollama 를 깔지 않는다) — 켜려면 2절 「온톨로지」 의 마지막 줄 |
| 화면이 500, 로그에 "없는 컬럼" | 마이그레이션이 안 돌았다. `sudo ./deploy.sh update` |
| **해석 작업이 「대기」 에서 안 움직인다** | 먼저 서버 화면의 「워커 · 솔버」 카드 — **그 솔버를 집는 워커가 있나**(CalculiX 작업인데 워커가 전부 `SIMULATION_SOLVERS=ansys` 면 영원히 대기한다), **그 풀 곳을 집는 워커가 있나**(STE 작업인데 워커가 전부 `SIMULATION_PLACES=local` 이면 — 카드 맨 위와 작업 상세에 빨갛게 적힌다, 9.4 「STE 전용 워커」). 워커가 아예 없으면 `systemctl status '<slug>-worker@1'` · `journalctl -u '<slug>-worker@1' -n 50`. 번들에 `worker.service.template` 이 없으면 설치가 건너뛴다(설치 로그에 「워커 유닛 건너뜀」) |
| **워커가 10초마다 다시 뜬다**(`journalctl` 에 `No module named app`) | v0.5.0 이하의 워커 유닛이 `/opt/app/backend` 로 옮기지 않고 띄웠다. v0.5.1 이상 번들로 `sudo ./deploy.sh update` — 유닛을 다시 그린다. 손으로 고친 유닛(`--pwd`)도 그때 덮이는데, 새 템플릿이 같은 일을 하므로 괜찮다. 지금은 install · update 끝에 「워커 N 이 떠 있지 않습니다」 와 마지막 기록이 찍힌다 |
| 해석 작업이 `license` 로 실패한다 | **Ansys** 워커 수가 Mechanical 라이선스 수보다 많다. 줄이려면 `sudo WORKER_COUNT=1 ./deploy.sh update` 로 낮추거나, 아래 「솔버를 갈라 띄우기」 로 Ansys 워커만 하나로 둔다 |
| **「새 해석 작업」 의 「CAD 폴더에서 선택」 이 「공용 폴더가 설정돼 있지 않습니다」** | `DOE_ROOT_HOST_DIR` 를 한 번도 안 줬다. `sudo DOE_ROOT_HOST_DIR=… ./deploy.sh update` — 그 뒤로는 기억한다 |
| **어제까지 되던 「CAD 폴더에서 선택」 이 폴더를 못 읽는다** | 대개 NAS 가 빠졌다(재부팅 뒤 등). `mount \| grep exchange` — 비었으면 `/etc/fstab` 에 `_netdev` 로 넣고 `sudo mount -a`. `sudo ./deploy.sh status` 의 「CAD 공용 폴더」 칸도 같은 것을 본다. v0.4.0 이하에서 `update` 를 했다면 연결 자체가 빠졌을 수 있다 — 값을 다시 주고 `update` |
| DOE 화면에 「폴더가 없습니다」 | `.env` 의 `DOE_ROOTS` 가 **호스트 경로**를 가리킨다. 컨테이너 안에서 보이는 이름(`/data/doe`)이어야 한다 |
| 폴더는 보이는데 DOE 표시가 안 붙는다 | 그 폴더에 `manifest.csv` 가 없다 — CAD 가 내보내기를 끝내지 않았거나 상위 폴더를 보고 있다 |
| 포트가 이미 쓰인다 | 같은 서버의 다른 플랫폼과 겹쳤다. `ss -ltnp 'sport = :<포트>'` |
| 업로드 파일에 `Permission denied` | `sudo chown -R <계정>:<계정> ~/apps/<slug>/filestore` |
| **`bad interpreter: /usr/bin/env bash^M`** | 스크립트가 Windows 를 거치며 CRLF 가 됐다. 번들에서 푼 것을 그대로 쓴다(리눅스에서 만들어진다). 이미 섞였으면 `sed -i 's/\r$//' *.sh` |
| `운영 계정을 알 수 없습니다` | `root` 로 바로 ssh 했다. `OPERATOR=<계정> ./deploy.sh install` |
| `reset` 이 입력을 못 받고 끝난다 | TTY 가 없다. `ssh -t <계정>@<서버>` 로 붙는다 |
| 이중화: postgres 가 안 뜨고 로그에 `pg-ha:` | 옛 주가 주로 뜨려 했다(guard). `sudo ./deploy.sh db-standby --from <지금 주>` |
| 이중화: 화면이 `/<slug>/` 밑에서 API 404 | `.env` 에 `PUBLIC_PATH=/<slug>` 가 없거나 nginx 가 접두어를 안 뗐다. `sudo ./deploy.sh render` 로 설정을 본다 |
| 이중화: 로그인이 유지되지 않는다(새로고침마다 로그인) | `.env` 에 `REFRESH_COOKIE_SECURE=true` 가 있는데 http 로 들어왔다 — 지우거나 false 로(앱이 https 일 때 스스로 붙인다). 또는 `TRUST_PROXY` 가 꺼져 앱이 https 인 줄 모른다 |
| 이중화: B 의 `install` 이 「DB 는 대기입니다」 로 멈춘다 | `/data/…/.env` 가 없다 — A 에서 `install` 을 먼저 |
| 이중화: 대기의 복제가 `끊김` | 주의 pg_hba 에 대기 IP 가 없거나 `/etc/pg-ha.replpass` 가 다르다. 주에서 `db-primary` 다시 → 대기에서 `db-standby` |

### `.env` 를 고친 뒤에는

```bash
sudo ./env-check.sh                       # 읽기만 한다 — 문제마다 한 줄, 오류가 있으면 종료 코드 1
sudo systemctl restart <slug> <slug>-dataworker '<slug>-worker@*'
```

`.env` 는 프로세스가 **뜰 때 한 번만** 읽는다 — 앱 · 데이터 작업 워커 · 해석 워커가 같은 `.env` 를 쓰므로 함께
다시 띄운다(해석 워커는 도는 해석을 다시 대기로 돌리고 멈춘다 — ADR 0016).

포트를 바꿨으면 그것으로 충분하다 — **Apptainer 는 호스트 네트워크를 그대로 쓴다**
(포트 매핑이 없다).

---

## 8. 이중화 — 서버 두 대 · 메인 서버 뒤 · 자동 전환

설계와 결정은 저장소의 `docs/이중화-배포-설계.md`. 여기는 **손으로 치는 순서**다.

```
사용자 · 외부 AI ──HTTPS──▶ 메인 서버 (포탈 + nginx — 메인 서버 쪽이 관리)
                              /<slug>/… → 접두어를 벗겨 A · B 로 분배
                         ┌──────────┴──────────┐
                    서버 A                  서버 B          둘 다 활성 (앱 :8070)
                    PostgreSQL 주 ── 복제 ──▶ 대기          DB VIP(있으면) 가 주를 따라간다
                         └──── /data/<slug>/ 공용 ────┘      첨부 · 백업 · .env
```

| 무엇이 어디에 | |
| --- | --- |
| 코드(SIF) · 로그 | 각 서버 `~/apps/<slug>` (`INSTALL_DIR`) |
| 첨부 · 백업 · `.env` · 복제 비밀번호 | `/data/<slug>/{filestore,backup,.env,db/}` (`DATA_DIR` — 경로는 env) |
| DB 원본 | 각 서버 로컬(`/var/lib/postgresql/16/main`) — `/data` 는 느려서 두지 않는다 |
| TLS · 로드밸런싱 · 접두어 벗기기 | **메인 서버의 nginx.** 우리는 넣어 달라고 할 조각(`~/apps/<slug>/main-server-nginx.conf`)을 만든다 |
| 호스트 수준 설정 | `/etc/platform-ha.conf` (역할 · 상대 IP · DB VIP · 호스트명) — 그 서버의 모든 플랫폼이 공유 |
| DB 주/대기 도구 | `/usr/local/sbin/pg-ha` (deploy.sh 가 깐다) · `/etc/pg-ha.conf` · `/etc/pg-ha.replpass` |

**운영 계정은 두 서버에서 같은 이름 · 같은 uid** 여야 한다 — `/data` 의 파일을 둘 다 읽고 써야 한다.

메인 서버가 없이 A · B 가 직접 받아야 하면 `LB_MODE=local WEB_VIP=<VIP>` — A · B 에 nginx + keepalived 웹 VIP + 자체 서명 인증서를 세운다(8.9).

### 8.1 최초 설치 — A(주) 먼저, 그다음 B

**가장 쉬운 길은 `setup` 이다.** 물음에 답하면 아래 단계를 순서대로 알아서 하고, 답한 값은
`/etc/platform-instances/<slug>.conf` · `/etc/platform-ha.conf` 에 남아 **다음부터는
`sudo ./deploy.sh update` 만** 치면 된다. 처음 하는 사람은 [번들의 「쉬운 설치」](쉬운-설치.md)를 본다.

```bash
# ── 서버 A ──   물음: 주(A) · 플랫폼 이름 · 화면 이름 · 포트 · 확장 · CAD 공용 폴더 · Ansys · B 의 IP · 호스트명 · 공용 폴더
sudo ./deploy.sh setup
# ── 서버 B ──   물음: 대기(B) · 플랫폼 이름 · CAD 공용 폴더 · Ansys · A 의 IP · 호스트명 · 공용 폴더 · A 의 계정
sudo ./deploy.sh setup           # A 에서 .env · 복제 비밀번호를 scp 로 받아 온다(A 계정 비밀번호를 한 번 묻는다)
```

`setup` 이 하는 것을 손으로 하면 이렇다(환경 변수 이름은 §0):

```bash
# ── 서버 A (주) ──
sudo APP_SLUG=<slug> APP_NAME=<이름> APP_PORT=<포트> EXTENSIONS=<확장> \
  HA_ROLE=master PEER_IP=<B의 IP> PUBLIC_HOST=<호스트명> DATA_DIR=/data/<slug> \
  ./deploy.sh prepare              # 패키지(postgresql-16 · keepalived) · DB 역할
sudo ./deploy.sh db-primary        # 복제 계정 · pg_hba · 감시 훅 · 원복 잠금. 비밀번호를 /data/…/db/ 에 둔다
sudo ./deploy.sh install           # .env(/data 에) · SIF · 마이그레이션 · 시드 · 유닛 · 메인 서버용 nginx 조각

# ── 서버 B (대기) ──  (같은 APP_* 값으로)
sudo APP_SLUG=<slug> APP_NAME=<이름> APP_PORT=<포트> EXTENSIONS=<확장> \
  HA_ROLE=backup PEER_IP=<A의 IP> PUBLIC_HOST=<호스트명> DATA_DIR=/data/<slug> \
  ./deploy.sh prepare
sudo ./deploy.sh db-standby        # A 에서 pg_basebackup — 기존 로컬 DB 는 옆으로 치운다
sudo ./deploy.sh install           # .env 는 /data 의 것을 그대로(만들지 않는다) · 마이그레이션은 이미 돼 있어 통과

# ── 메인 서버 쪽에 ──
cat ~/apps/<slug>/main-server-nginx.conf   # 이것을 그대로 넣어 달라고 한다

# 확인 (양쪽)
sudo ./deploy.sh status            # 앱 · 상대 앱 · 메인 서버 경유 health · pg-ha 역할 · 복제 지연 · VIP
```

**메인 서버 쪽에 부탁할 것** — 조각에 그대로 있다: `X-Forwarded-Proto $scheme` (앱이 https 인 줄 알아야 쿠키가 산다). 접두어 `/<slug>/` 는 벗겨 넘기든 그대로 넘기든 앱이 둘 다 받는다.

**메인 서버가 아직 없어도** A · B 설치와 8.3 · 8.4 의 리허설은 전부 된다 — 화면은 `http://<A의 IP>:8070/<slug>/` 로 직접 본다(접두어를 붙여서). http 로 직접 보는 동안은 쿠키에 Secure 가 안 붙을 뿐 로그인 유지는 된다.

DB VIP 가 있으면 A 의 첫 명령부터 `DB_VIP=<주소>` 를 함께 준다. **없으면** 앱은 A 의 IP 로 DB 에 붙고 자동 승격은 꺼진다 — 받은 뒤 「8.5」.

### 8.1b DB VIP 도 `/data` 도 아직 없을 때 — 리허설은 된다

| 없는 것 | 대신 |
| --- | --- |
| **DB VIP** | `DB_VIP` 를 안 주면 keepalived 도 자동 승격도 없다. 앱은 A 의 IP 로 DB 에 붙는다. 승격은 손으로(8.3 「DB VIP 없이」). guard 는 VIP 없이도 상대에게 물어 동작한다. 받으면 8.5 |
| **`/data/<slug>`** | `DATA_DIR` 를 안 주면 각 서버 `~/apps/<slug>` 에 전부 둔다. **B 의 `.env` 와 복제 비밀번호는 A 의 것**이어야 한다 — `setup` 이 A 의 `~/apps/<slug>/handoff/` 에서 scp 로 받아 온다(손으로 하면 `scp <A>:~/apps/<slug>/handoff/.env ~/apps/<slug>/.env`, 복제 비밀번호는 `/etc/pg-ha.replpass` 에 root:postgres 640). 첨부는 서버마다 따로 쌓인다(리허설이면 그것으로 충분). 나중에 `/data` 가 오면 `~/apps/<slug>/{.env,filestore}` 를 옮기고 `sudo DATA_DIR=/data/<slug> ./deploy.sh update` — 양쪽 |

리허설에서 볼 수 있는 것: 복제(`db-status` 의 지연), 손 승격 · demote · `db-standby` 재구성, guard(옛 주 부팅), 두 앱 동시 운영(동시 편집), B→A 업데이트, 재부팅. 못 보는 것: 자동 승격, 공용 첨부, 백업 폴더, 메인 서버 경유.

### 8.2 업데이트 — B 먼저, 그다음 A

```bash
# B 에서 (새 번들 안에서)
sudo ./deploy.sh update            # B 앱 중지 → SIF 교체 → 마이그레이션(주 DB 에 — 한 번만 돈다) → 기동
# A 에서
sudo ./deploy.sh update
```

업데이트 안내(공지 초안)는 주 DB 에 한 번만 들어간다 — 두 번째 서버의 `run_notices` 는 넣을 것이 없다고 나온다. 발행은 어느 서버의 공지 화면에서 해도 같다.

한 대씩 하므로 **서비스는 끊기지 않는다** — 메인 서버의 nginx 가 멈춘 쪽을 빼고 보낸다(`max_fails=3`). 마이그레이션은 어느 서버에서 돌려도 주 DB 로 가고 두 번째는 할 일이 없다. 파괴적 마이그레이션(컬럼 삭제)은 옛 SIF 가 아직 도는 몇 분 동안 오류를 낼 수 있다 — 그런 릴리스는 두 대를 빠르게 잇달아 한다. 앱 포트 · slug 가 바뀌지 않는 한 메인 서버의 조각은 그대로다.

### 8.3 장애 — 무엇이 죽었나

| 죽은 것 | 저절로 | 사람이 |
| --- | --- | --- |
| **앱 한 대** | 메인 서버 nginx 가 3번 실패 뒤 뺀다. 살아나면 다시 넣는다 | `journalctl -u <slug>` |
| **서버 B(대기) 통째** | 아무 일도 없다. 복제만 멈춘다 | 살아나면 복제가 이어진다. `sudo ./deploy.sh db-status` 로 지연 확인. 오래 죽어 슬롯이 버려졌으면(`max_slot_wal_keep_size`) `db-standby` 로 다시 |
| **서버 A(주) 통째** | **DB VIP 가 있으면** 약 15초 뒤 B 가 승격되고 DB VIP → B. 마지막 몇 초의 쓰기는 유실될 수 있다. 앱은 B 만 남는다 | A 가 살아나도 **주로 못 뜬다**(guard). 「8.4」 대로 A 를 대기로 |
| **주 DB 만**(A 의 postgres) | 위와 같다(`pg-ha check` 가 3번 실패 → VIP 이동 → 승격) | 같다 |
| **DB VIP 없이 A 통째** | 앱은 B 만 남지만 **DB 를 잃는다** | B 에서 `sudo ./deploy.sh db-promote` → `/data/…/.env` 의 `DATABASE_URL` 호스트를 B 로 → `sudo systemctl restart <slug>` |
| **메인 서버** | 아무도 못 들어온다 — 메인 서버 쪽 일 | A · B 는 그대로 돈다. 급하면 `http://<A>:8070/<slug>/` 로 직접(접두어를 붙여서. http 라 리프레시 쿠키는 안 산다 — 확인용으로만) |
| **/data 가 안 보인다** | 첨부 · 백업이 멈춘다. 앱 재시작은 `.env` 를 못 읽어 실패한다(떠 있는 앱은 계속 돈다) | 마운트를 살린다. 그동안은 앱을 재시작하지 않는다 |

### 8.4 승격 뒤 원복 — 옛 주를 대기로, 그리고 (원하면) 다시 주로

승격된 채로 운영해도 된다 — **B 가 주인 것은 정상 상태다.** 필요한 것은 옛 주 A 를 대기로 돌려 다시 두 대가 되게 하는 것뿐이다.

```bash
# A 에서 — A 의 옛 데이터는 /var/lib/postgresql/16/main.old-<시각> 으로 옆에 남는다(한 벌만)
sudo ./deploy.sh db-standby --from <B의 IP>
sudo ./deploy.sh db-status        # 「대기 · streaming ← B」
```

굳이 A 를 다시 주로 하려면 **계획 전환** — 수십 초 중단, 유실 0:

```bash
# B(지금 주) 에서: 곱게 멈추고 「주 아님」 표시. 대기 A 가 남은 WAL 을 다 받는다
sudo ./deploy.sh db-demote
# A 에서: 승격. DB VIP 가 있으면 저절로 따라온다(check-primary)
sudo ./deploy.sh db-promote
# B 에서: A 의 대기로 재구성
sudo ./deploy.sh db-standby --from <A의 IP>
```

DB VIP 가 없을 때는 각 단계 사이에 `/data/…/.env` 의 `DATABASE_URL` 을 바꾸고 양쪽 앱을 재시작한다.

### 8.5 DB VIP 를 나중에 받았을 때

```bash
# 양쪽 모두
sudo DB_VIP=<주소> ./deploy.sh lb           # keepalived 에 DB VIP 인스턴스 · 감시 · 자동 승격
# 주 서버에서
sudo ./deploy.sh db-primary                  # /etc/pg-ha.conf 에 VIP 를 적는다(감시가 그것을 본다)
# /data/…/.env 의 DATABASE_URL 호스트를 VIP 로 → 양쪽 sudo systemctl restart <slug>
```

### 8.6 재부팅 점검

부팅 순서는 유닛이 정한다 — PostgreSQL → keepalived(그 뒤에 떠야 「아직 안 뜬 주」 를 죽었다고 보지 않는다) → 앱. 켠 뒤:

```bash
sudo ./deploy.sh status
```

- 「역할」 이 기대와 같은가(A 주 · B 대기). 옛 주가 guard 에 막혀 postgres 가 안 떴으면 `journalctl -u postgresql@16-main` 에 「pg-ha: …standby --from…」 이 있다 — 그대로 한다.
- DB VIP 가 주 DB 서버에 있나.
- 메인 서버 경유 health 가 200 인가.

### 8.7 스플릿 브레인 — 두 주가 되는 것을 막는 세 겹

1. **guard**(systemd `ExecStartPre`): 데이터 폴더가 「주」 모양인데 DB VIP 에서 다른 DB 가 응답하거나 상대가 주라고 답하면 postgres 를 **띄우지 않는다**.
2. **check-primary**: 내가 주라도 DB VIP 를 남이 쥐고 거기서 DB 가 응답하면 우선순위 +50 을 잃는다 — VIP 를 되찾지 못한다.
3. **demote 표시**(`/var/lib/pg-ha/demoted`): 계획 전환으로 내려온 주는 `db-standby` 전까지 안 뜬다.

셋 다 **주로 뜨는 것**만 막고 대기로 뜨는 것은 막지 않는다. 막혔을 때 할 일은 언제나 같다 — `db-standby --from <지금 주>`.

### 8.8 한 서버 두 대에 여러 플랫폼

`/etc/platform-ha.conf` · keepalived · PostgreSQL 주/대기는 **호스트에 하나**다. 두 번째 플랫폼(같은 번들의 다른 인스턴스든 다른 제품군이든)은 다른 `APP_SLUG` · `APP_PORT` 로 `prepare` → `install` 만 하면 메인 서버용 조각이 하나 더 생기고 같은 PostgreSQL 클러스터에 DB 하나가 더 생긴다(복제도 저절로 함께). `db-primary` · `db-standby` 는 **클러스터에 한 번**이면 된다 — 두 번째 플랫폼에서 다시 돌리면 pg_hba 만 갱신되고 같다.

### 8.9 메인 서버 없이 — A · B 가 직접 받을 때 (`LB_MODE=local`)

`LB_MODE=local WEB_VIP=<VIP>` 를 더해 8.1 을 그대로 하면 A · B 에 nginx(TLS 종단 · 접두어 벗기기 · 두 앱 분배)와 keepalived 웹 VIP(vrid 51, master 역할 서버가 쥔다)가 선다. 인증서는 A 가 자체 서명으로 만들어 `/data/…/tls/` 에 두고 B 가 가져간다. 정식 인증서를 받으면 두 서버의 `/etc/nginx/tls/server.{crt,key}` 를 바꾸고 `sudo systemctl reload nginx`.

---

## 9. HWAX 포털에 붙이기 — `https://hwax.sec.samsung.net/<id>/` · 포털 로그인 · 게이트웨이 위임

HWAX 포털(사내 앱 모음)이 `/<id>/` 경로로 이 앱을 넘겨 주고, 타일을 누르면 포털에 로그인한 그 사람으로 들어오게 한다
(jwt-handoff), 사람들의 Claude 는 **포털의 MCP 게이트웨이**가 사람마다 그 사람 명의의 토큰을 받아(사람별 위임) 이
설치의 MCP 를 부른다 —
Standard Platform · ComponentCore 와 **같은 네 창구, 같은 계약**이다. 결정과 까닭은 저장소의
`docs/adr/0009-HWAX-포털에-붙이기.md` · `0010-해석용-MCP.md`. **이중화 조각(`main-server-nginx.conf`)은 쓰지 않는다** — 포털 nginx 는 경로
목록으로 location 을 만든다. 포털의 앱 id `<id>` 는 **`APP_SLUG` 와 같게** 둔다(타일 id · audience · 위임 키가 전부
그 하나다).

| 창구 | 하는 일 | 꺼졌을 때 |
| --- | --- | --- |
| `POST /api/auth/portal-callback` | 포털의 launch 토큰을 확인하고 세션을 연다 → 303 | `PORTAL_JWKS_URL` 없음 → 404 JSON |
| `POST /api/auth/sso` | 그 사람의 하루짜리 개인 토큰 「HWAX 게이트웨이(<client>)」 | `HEAX_SSO_SECRET` 없음 → 404 JSON |
| `POST /api/auth/sso/verify` | 연결 점검 — 주소 · 비밀만 보고 204(토큰 · 계정을 안 건드린다) | 〃 |
| `POST /api/auth/sso/revoke` | 그 사람의 위임 토큰 회수 | 〃 |

포털 쪽에 할 일은 **요청서 한 장**에 다 있다 — `deploy.sh hwax-request` 가 이 설치의 slug · 이름 · 포트로 채운다
(화면 라우트 · 큰 요청 갈래 · 타일 · 게이트웨이 MCP 백엔드 · 사람별 위임 쌍 · 권한 표 · 위험 도구). **MCP 를 포털
nginx 경로(`/<id>/mcp`)로 열어 달라고 하지 않는다** — 게이트웨이가 MCP 포트를 직접 부른다.

### 9.1 순서

```bash
# ① 요청서 + 게이트웨이 위임 비밀 — 비밀이 .env 에 없으면 만들어 적는다(있으면 그대로)
sudo APP_SLUG=<slug> ./deploy.sh hwax-request          # → ~/apps/<slug>/HWAX-연동요청서.md
sudo APP_SLUG=<slug> ./deploy.sh restart               # 비밀을 새로 만들었으면 — 앱이 읽게(이중화면 다른 서버에서도)
# ② 게이트웨이가 MCP 에 닿는지 — 기본이 0.0.0.0 이다(5b). 일부러 127.0.0.1 로 좁혔다면 그때만
sudo APP_SLUG=<slug> MCP_HOST=0.0.0.0 ./deploy.sh update
# ③ 요청서를 포털 담당에게 — A · B 주소와 위임 비밀은 **따로**(①이 화면에 「따로 전할 것」 으로 찍는다)
sudo grep '^HEAX_SSO_SECRET=' ~<운영 계정>/apps/<slug>/.env   # (이중화면 /data/<공통폴더>/<slug>/.env)
# ④ 포털 담당에게서 JWKS 주소를 받으면 — 준 것만 .env 에 적는다
sudo APP_SLUG=<slug> PORTAL_JWKS_URL=http://<포털>:8088/.well-known/jwks.json \
     PORTAL_LAUNCH_URL=https://hwax.sec.samsung.net/launch/<slug> ./deploy.sh update
# ⑤ (선택) 위임 발급을 포털 박스 주소에서만 받게
sudo APP_SLUG=<slug> HEAX_SSO_ALLOWED_IPS=<포털 박스 주소> ./deploy.sh update
```

`hwax-request` 는 그 설치의 `.env` 와 설치 폴더만 만진다 — 운영 계정으로 sudo 없이도 된다(`./deploy.sh hwax-request`).
요청서에는 위임 비밀도 내부 주소도 **안 쓴다**(메일 · 메신저로 도는 파일이다). 이미 포털에 전한 비밀은 바꾸지 않는다 —
바꾸면 그 순간 게이트웨이의 위임이 전부 401 이다(바꿀 때는 포털 담당과 같이: `.env` 에서 지우고 ① 다시 → 새 값을 전한다).

`deploy.sh` 는 `PORTAL_*` · `HEAX_SSO_ALLOWED_IPS` 를 **준 것만** `.env` 에 적고(빈 값을 주면 비운다 — 끄는 길),
`PORTAL_JWKS_URL` 이 있는데 `PUBLIC_PATH` · `TRUST_PROXY` 가 없으면 `/<slug>` · `true` 를 더한다. 나머지는 `.env` 를
손으로 고치고 `sudo ./deploy.sh restart`:

| `.env` | 값 | 왜 |
| --- | --- | --- |
| `PUBLIC_PATH` | `/<id>` | 포털이 `/<id>/` 를 벗겨 넘긴다 — 화면 주소 · 쿠키 path · 로그인 뒤 돌아갈 곳이 그 아래여야 한다 |
| `TRUST_PROXY` | `true` | 포털 nginx 가 주는 https 판정(쿠키 Secure) · 접속 주소를 믿는다 |
| `PORTAL_JWKS_URL` | 포털 담당이 준 주소 | **비우면 포털 로그인이 꺼진다** — 콜백이 404 JSON |
| `PORTAL_LAUNCH_URL` | `https://hwax.sec.samsung.net/launch/<id>` | 로그인 화면의 「HWAX 포털로 로그인」. 비우면 단추가 없다 |
| `PORTAL_AUDIENCE` · `PORTAL_ISSUER` | (보통 안 적는다) | 기본이 `APP_SLUG` · `https://hwax.sec.samsung.net` — 포털 id · 포털 `JWT_ISSUER` 가 다를 때만 |
| `HEAX_SSO_SECRET` | `hwax-request` 가 만든다(64자) | **비우면 게이트웨이 위임이 꺼진다** — 위임 창구 셋이 404 JSON, 포털의 Claude 가 이 설치를 못 부른다 |
| `HEAX_SSO_ALLOWED_IPS` | 포털 박스 주소(쉼표 · CIDR) | 주소를 보지 않는다(비밀만). 못 읽는 값이 있으면 **모두 거절** |
| `MCP_PUBLIC_URL` | `http://<이 서버>:<MCP 포트>/mcp` | 자기 토큰으로 직접 붙는 사람의 안내 주소(5b). 비우면 화면이 없는 길(`https://<포털>/<id>/mcp`)을 짐작한다 |

방화벽: 포털 박스(nginx · 게이트웨이) → 이 서버 `:<앱 포트>`(화면 · 위임 발급) · `:<MCP 포트>`(게이트웨이 → MCP). 이 서버 →
포털 `:8088`(JWKS). `MCP_ALLOWED_HOSTS` 를 적어 둔 설치면 게이트웨이가 부르는 주소를 **포트까지**(`<이 서버 주소>:<MCP 포트>`,
B 도) 넣는다 — 아니면 MCP 가 421 로 거절한다.

### 9.2 확인

```bash
# 이 서버에서 — 포털 JWKS 가 닿나 · 위임이 켜졌나(점검은 토큰을 만들지 않는다)
curl -s -o /dev/null -w '%{http_code}\n' http://<포털>:8088/.well-known/jwks.json             # 200
S=$(sudo sed -n 's/^HEAX_SSO_SECRET=//p' <.env 경로>)
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:<앱 포트>/api/auth/sso/verify -H "X-Heax-Gateway-Secret: $S"   # 204
# 포털 경유 — 콜백에 가짜 토큰(포털 update-all 의 진단과 같은 것)
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' -X POST \
  https://hwax.sec.samsung.net/<id>/api/auth/portal-callback -d token=probe-not-a-token       # 303 …/<id>/login?sso=invalid
```

| 콜백 숫자 | 뜻 | 할 일 |
| --- | --- | --- |
| **303** | 다 섰다 | — |
| 404 + JSON | 포털 로그인이 꺼져 있다 | `.env` 의 `PORTAL_JWKS_URL` → `sudo ./deploy.sh restart` |
| 405 | 콜백이 없는 옛 판 | 새 번들로 `sudo ./deploy.sh update` |
| 200 + HTML · 404 + HTML | 포털 nginx 에 라우트가 없다 · 경로가 어긋났다 | 포털 담당(`routes.local.env`) |
| 502 · 504 · 000 | 포털이 이 서버 `:<앱 포트>` 에 못 닿는다 | 방화벽 · `systemctl status <slug>` |

| 위임 숫자 | 뜻 | 할 일 |
| --- | --- | --- |
| **204**(`/sso/verify`) · **400**(`/sso`, 이메일 없이) · **200**(`/sso`, 승인된 사람으로) | 켜짐 · 비밀 맞음 | — |
| 401 + 한 줄 | 비밀이 다르다 | 포털 담당과 같은 값인지(따로 전한 것) |
| 403 + 한 줄 | 처음 보는 사람 · 승인 대기 · 정지 · 허용 주소 밖 — 본문이 무엇인지 말한다 | 사람이면 포털에서 타일을 한 번 열고(가입 신청) 승인 · 주소면 `HEAX_SSO_ALLOWED_IPS` |
| 404 + JSON | 위임이 꺼져 있다 | `HEAX_SSO_SECRET` → `sudo ./deploy.sh restart` |
| 405 | 그 창구가 없는 옛 판 | 새 번들로 `sudo ./deploy.sh update` |

화면에서는 **관리 › 서버 › 「HWAX 포털 로그인」**(시스템 관리자) — 켜졌나 · 포털 공개 키를 지금 받아 보고 닿나 · kid · 마지막
오류 · 설정끼리 안 맞는 것(접두어 없음 · `TRUST_PROXY` 꺼짐 …), 그리고 「게이트웨이 위임」 — 켜졌나 · 허용 주소 · 범위 ·
지금 사용 중인 위임 토큰 수 · 마지막 발급 · 마지막 거절(때 · 숫자 · 까닭). 그다음 포털 타일을 눌러 첫 화면이 뜨는지,
포털의 Claude 에서 `<id>_whoami` 가 그 사람인지 본다.

| 증상 | 원인 |
| --- | --- |
| 로그인 화면에 「포털의 공개 키를 받지 못해…」 | 이 서버에서 `PORTAL_JWKS_URL` 이 안 닿는다 — 위 curl · 방화벽 :8088. 서버 화면의 「마지막 오류」 |
| 「로그인 정보를 확인하지 못했습니다」 가 계속 | 포털 타일의 `audience` 와 `PORTAL_AUDIENCE`(기본 slug)가 다르거나 포털 `JWT_ISSUER` 를 바꿔 쓰는 박스 — 앱 로그 `journalctl -u <slug> \| grep '포털 로그인 거절'` 에 사유가 있다 |
| 「유효 시간을 벗어났습니다」 | 이 서버와 포털의 시계가 10초 넘게 어긋났다 — `timedatectl` |
| 로그인 뒤 포털 첫 화면으로 간다 | `PUBLIC_PATH` 가 없다(9.1) |
| 처음 들어온 사람이 「가입 승인을 기다립니다」 | 정상 — 관리 › 계정의 승인 대기(홈 「남은 일」). 희망 부서가 없어 「승인」 이 부서를 묻는다 |
| 포털의 Claude 가 「… 자격증명으로 호출하지 못했습니다 (SSO 403: …)」 | 위임 거절 — 괄호 안이 까닭(승인된 계정 없음 · 대기 · 정지 · 주소). 서버 화면의 「마지막 거절」 · `journalctl -u <slug> \| grep '게이트웨이 위임 거절'` |
| 포털의 Claude 가 「… (SSO 401: …)」 | 게이트웨이의 비밀과 `HEAX_SSO_SECRET` 이 다르다 — 포털 담당과 맞춘다 |
| 포털의 Claude 에 이 설치의 도구가 없다 | 게이트웨이가 MCP 에 못 닿는다 — `MCP_HOST` 가 127.0.0.1 · 방화벽 `:<MCP 포트>` · `MCP_ALLOWED_HOSTS` 에 게이트웨이가 부르는 주소(포트까지)가 없다(421) |
| 위임 토큰이 「내 정보」 에 「HWAX 게이트웨이(gateway)」 로 보인다 | 정상 — 게이트웨이가 다시 받으면 지난 것은 회수된다. 폐기해도 게이트웨이가 다시 받는다 — 사람을 끊는 것은 계정 정지 |

### 9.3 자동 파이프라인 — 켤 때만

포털의 자동 파이프라인 엔진이 `auto_*` 도구 다섯으로 「CompCore 형상 DOE → 이 설치의 해석 → 판정」 을 사람이 묻지 않고
잇는다. 엔진은 **게이트웨이 서비스 계정**으로 부르고, 그 계정이 건 해석은 실행이 끝나면 저절로 게시된다. 결정과
까닭은 `docs/adr/0018-자동-파이프라인-연결.md`. 안 켜면 아무 일도 없다 — 엔진은 이 단계를 `blocked` 로 세운다.

1. 포털 담당에게서 게이트웨이 서비스 계정의 **이메일**을 받는다(요청서 5-5).
2. 그 이메일로 계정을 만들어 **승인**한다 — 시스템 관리자로 두지 않는다. 그 계정은 화면으로 못 들어오고(AUTH-109),
   토큰은 어느 것이든 자동 파이프라인 범위만 받는다.
3. 부서 「자동 파이프라인」 을 slug `autopipe` 로 만들고 그 계정을 구성원으로 넣는다(앱이 저절로 만들지 않는다).
4. `.env` 에 `AUTOPIPE_SERVICE_EMAIL=<그 이메일>`(부서 slug 를 달리 했으면 `AUTOPIPE_WORKSPACE_SLUG` 도) → `sudo ./deploy.sh
   restart`. 위임 비밀(`HEAX_SSO_SECRET`)이 있어야 한다(9.1). CompCore 의 `AUTO_SERVICE_EMAIL` 과 **같은 이메일**이다 —
   엔진은 두 앱을 같은 게이트웨이 서비스 계정으로 부른다.
5. 시스템 관리자가 자동 profile(해석 스펙 + 판정 기준 + 출처)을 만들고 켠다 — 화면은 관리 › 자동 파이프라인(창구는
   `POST /api/autopipe/profiles` · `POST /api/autopipe/profiles/<slug>/enable`). 새 profile 은 꺼진 채로 생긴다.
6. 같은 화면의 준비 상태가 「준비됨」 인지 본다(`GET /api/autopipe/setup` 이 `service_identity: true` 와 빈 `problems`) —
   아니면 화면의 「빠진 것」 이 무엇이 빠졌는지 말한다.
7. 포털 담당에게 이 설치의 도구 다섯(`auto_profiles` · `auto_check` · `auto_submit` · `auto_status` · `auto_result`)을
   자동 파이프라인에 등록해 달라고 한다(요청서 5-5).

켠 뒤에는 같은 화면의 **「자동 실행」** 표가 엔진이 낸 실행(과제코드 · profile@판 · 스터디 · 상태 · 설계점 · 게시)을
보이고, **「이 과제로 확인」** 이 과제코드 · profile · CompCore 스터디 id 로 엔진이 받을 답(준비됨 · 빠진 것)을 미리
본다 — 엔진의 확인과 같은 판단이고 아무것도 남기지 않는다. 엔진이 「막힘」 이라고 하면 여기서 먼저 본다.

끄려면 profile 을 끈다(새 제출만 막힌다). 통째로 끄려면 `AUTOPIPE_SERVICE_EMAIL` 을 비우고 restart.

### 9.4 STE 클러스터 — 켤 때만

CalculiX 의 솔브를 사내 Slurm 클러스터 STE(Smart Twin Explorer)에서 푼다 — 메시 · 덱 · 결과 뽑기는 그대로 이 서버,
솔브만 **작업을 건 사람 명의의 STE 잡**으로 낸다. 결정과 까닭은 저장소의 `docs/adr/0019-STE-사용은-시스템-관리자가-사람마다-허용한다.md`
· `docs/해석-연동-계획.md` 「CalculiX 솔브를 STE 에서」. 안 켜면 아무 일도 없다 — 풀 곳에 「STE 클러스터」 가 「설정 없음」
으로 닫힌다.

**위임 비밀 — 2026-12-20 사용자 결정: HWAX 연계와 같은 방법(포털과 같은 비밀을 SimEngBay 가 쥔다).** STE 의 위임
비밀은 STE 에 **하나뿐**이라 포털 · 게이트웨이가 쓰는 `STE_SSO_SECRET` 과 같은 값이다(SimEngBay 전용 비밀은 STE 에
없다). 이 서버가 HWAX 게이트웨이처럼 그 값을 쥐고 같은 머리 넷으로 STE 의 `POST /api/auth/sso` 를 부른다. 다루는
규칙은 `HEAX_SSO_SECRET`(9.1)과 같다:

- **따로 받는다** — 포털 · STE 담당에게서 요청서 · 메일 · 메신저와 따로. 요청서 · 메시지 · 로그에 쓰지 않는다.
- `.env` 에만 둔다(화면 · DB 에 없다) — `sudo chmod 600 <.env 경로>`(이중화면 `/data/<공통폴더>/<slug>/.env` 도).
- **포털과 함께만 바꾼다** — STE 에 하나라 한쪽만 바꾸면 이 서버나 포털 · 게이트웨이의 위임이 401 이다.
- 맞는지는 관리 › 서버 「해석 설정」 의 STE 묶음 「연결 점검」 으로 본다(STE 의 `sso/verify` — 토큰을 만들지 않는다).
- **이 값은 아무 이메일(STE 관리자 포함)의 토큰을 찍을 수 있다** — STE 는 처음 보는 이메일에 계정을 만들어 주고 「누가
  쓰나」 를 부르는 쪽에 맡긴다. 그래서 아래 「누가 쓰나」 를 이 서버가 거른다.

```bash
# ① .env 에 — 주소는 서버 화면에서 고쳐도 된다(화면 값이 먼저)
#    STE_BASE_URL=https://hwax.sec.samsung.net/ste
#    STE_SSO_SECRET=<따로 받은 값>
#    STE_SSO_CLIENT=<비우면 APP_SLUG — web · gateway · hwax-portal 은 안 된다>
#    STE_CA_BUNDLE=<사설 CA 면 컨테이너 안에서 보이는 PEM 경로>
sudo chmod 600 <.env 경로>
sudo APP_SLUG=<slug> ./deploy.sh restart
# ② 관리 › 서버 › 해석 설정 › STE 묶음 › 「연결 점검」 — 닿나 · 위임 비밀 맞음 · 창구 · client 이름이 다 「맞음」 인지
# ③ 관리 › 계정 — STE 를 쓸 사람마다 「STE 허용」(아래)
# ④ 허용한 사람으로 로그인해 새 해석 작업 › 풀 곳 「STE 클러스터」 가 고를 수 있고 대기열이 보이는지
```

**누가 쓰나 — 2026-12-20 사용자 결정: 시스템 관리자가 사람마다 정한다.** 관리 › 계정의 「STE」 칸이 누가 허용됐는지
보이고, 단추 「STE 허용 · STE 허용 해제」 로 바꾼다(확인 창, 감사 `account.ste_changed`). **올린 직후에는 아무도 못
쓴다** — 시스템 관리자도 켜야 쓰고, 자동 파이프라인의 서비스 계정도 같다(STE 로 푸는 profile 이면 그 계정을 켠다 —
안 켜면 관리 › 자동 파이프라인의 「빠진 것」 이 `permission` / `solve_on` 으로 말한다). 관리 › 서버의 STE 묶음 머리에
「STE 를 쓸 수 있는 사람 N명」. **STE 관리자 명단(`STE_ADMIN_EMAILS`)에 든 사람을 허용하면 이 서버가 그 사람 명의로
찍는 토큰은 STE 관리자 토큰이다** — 허용하기 전에 STE 담당에게 그 명단을 확인한다.

허용을 해제하거나 계정을 정지 · 삭제하면: 그 사람의 새 STE 작업(작업 생성 · 다시 실행 · DOE 가져오기 · MCP · 자동
파이프라인)이 곧바로 막히고(SIMULATIONS-0048), 대기 중이던 STE 작업은 솔브 직전에 `ste_not_allowed` 로 끝난다(이
서버로 몰래 풀지 않는다). **지금 STE 에서 도는 잡은 끝까지 두고**, 그 사람의 도는 STE 잡이 없어지면 이 서버가 받은
STE 토큰을 폐기한다(STE `POST /api/auth/sso/revoke` — 이 서버의 client 것만. 포털 · STE 웹의 토큰은 그대로다).
STE 가 그때 안 닿으면 관리자의 일은 그대로 되고, 감사 「ste.revoke」 에 까닭(`error`)이 남는다 — 다시 「STE 허용
해제」 를 누르면 다시 해 본다.

**동시 한도 · 가정 — 2026-12-20 사용자 결정.** 관리 › 서버 「해석 설정」 에서 고친다(재시작 없이).

| 값 | 기본 | 왜 |
| --- | --- | --- |
| STE 동시 작업 수 — 이 서버 전체(`STE_SOLVE_MAX_INFLIGHT`) | 4 | 넘는 STE 작업은 이 서버 대기열에서 기다린다. STE 교체 기다리개(「ste 잡이 10분 간격 두 번 0」)가 걸릴 틈을 두고, 메모리 기본값이 없는 노드를 잡 하나가 다 잡을 수 있음을 함께 따졌다 |
| 사람마다(`…_PER_USER`) | 2 | DOE 한 번이 그 사람의 STE 몫 · 남의 차례를 다 쓰지 않게 |
| STE 잡이 쓸 수 있다고 볼 메모리(`STE_MEM_GB_MAX`) | 64 GB | 청하는 값이 아니다(STE 의 calculix 앱은 메모리를 청할 수 없다) — 정적 덱의 솔버 고르기에만 쓴다 |
| 고유치 덱의 스레드 | 1(코드) | 여러 스레드의 SPOOLES 는 같은 덱에도 다른 고유치를 낸다. STE 앱은 스레드 하나를 모든 단계에 준다 |

**STE 팀에 청할 것** — 받으면 위 값을 다시 본다.

1. 방정식 풀이 스레드만 따로 정하는 인자(고유치 덱도 조립 · 응력은 여러 스레드로).
2. 노드 메모리와 `DefMem`(DefMemPerCPU/Node) 값 — 알면 `STE_MEM_GB_MAX` 를 맞춘다.
3. 메모리 초과 · 시간 초과의 reason 코드 — 지금은 종료 코드 137 메모 · CANCELLED 143 과 잡 길이로 가른다.
4. ccx sha 노출(앱 정보 · 잡 행) — 지금은 판 글자만 남긴다.

운영 STE 에는 calculix 앱이 있다고 들었다(2026-12-20). 확인은 ④ — 없으면 풀 곳의 까닭이 「이 STE 에 calculix 앱이
없습니다」 다(「연결 점검」 은 사람 토큰이 없어 앱을 묻지 않는다).

| 증상 | 원인 |
| --- | --- |
| 「연결 점검」 의 위임 비밀이 「틀림(401)」 | `STE_SSO_SECRET` 이 포털의 값과 다르다 — 포털 담당과 맞춘다(한쪽만 바꾸지 않는다) |
| 「연결 점검」 의 위임 비밀이 「꺼짐(404)」 | STE 의 위임이 꺼져 있다 — STE 담당 |
| client 이름이 다른 통로의 이름이라고 한다 | `STE_SSO_CLIENT` 를 이 서버만의 이름으로(비우면 `APP_SLUG`) — 아니면 그 사람의 그쪽 STE 토큰이 끊긴다 |
| 풀 곳이 「STE 클러스터 — 허용되지 않음」 | 그 사람이 허용되지 않았다 — 관리 › 계정 「STE 허용」 |
| 작업이 `ste_not_allowed` 로 끝났다 | 대기 중에 허용이 해제됐다(또는 정지) — 허용하고 다시 걸거나 「이 서버에서 다시 풀기」 |
| 자동 파이프라인의 「빠진 것」 에 `permission` / `solve_on` | STE 로 푸는 profile 인데 서비스 계정이 허용되지 않았다 — 관리 › 계정에서 그 계정을 「STE 허용」 |
| STE 작업이 「STE 작업을 집는 워커가 없습니다」 로 대기에 머문다 | 살아 있는 워커가 모두 `SIMULATION_PLACES=local` 이다 — STE 전용 워커가 멈췄거나 `WORKER_COUNT` 를 줄이며 내려갔다. 아래 「STE 전용 워커」 대로 STE 를 집는 워커를 둔다 |
| 이 서버 작업이 「이 서버에서 푸는 작업을 집는 워커가 없습니다」 로 대기에 머문다 | 살아 있는 워커가 모두 `SIMULATION_PLACES=ste` 다 — 이 서버 작업을 집는 워커(`local` 이나 빈 값)를 둔다 |
| 이 서버의 해석이 STE 작업이 도는 동안 몇 시간씩 대기한다 | 워커가 STE 잡을 기다리며 자리를 쥐고 있다 — 아래 「STE 전용 워커」 |

#### STE 전용 워커 — 이 서버의 해석이 STE 에 묶이지 않게

**STE 작업도 워커 하나가 처음부터 끝까지 맡는다** — 메시 · 덱은 이 서버에서 만들고, 솔브를 STE 잡으로 낸 뒤 **그 잡이
끝날 때까지 워커 자리를 쥔 채 기다린다**(15초마다 묻는다, 길면 8시간). 그동안 그 워커는 다른 작업을 집지 않는다. STE
동시 한도(기본 4)만큼 STE 작업이 돌면 워커 넷이 묶이므로, 워커가 넷 이하인 설치는 이 서버에서 풀 작업이 몇 시간씩
대기에 머문다. 결정과 까닭은 저장소의 `docs/adr/0020-워커마다-집을-풀-곳을-정한다.md`.

그래서 **STE 만 집는 워커를 따로 두고, 나머지 워커는 이 서버 작업만 집게** 한다. 워커마다 `worker-N.env` 의
`SIMULATION_PLACES` 로 정한다 — `local`(이 서버에서 푸는 작업) · `ste`(STE 로 푸는 작업), 쉼표로 둘 다. 비우거나 안
적으면 둘 다 집는다(설정을 안 건드린 설치는 그대로 돈다). STE 로 푸는 작업은 CalculiX 뿐이라 STE 전용 워커에는
`SIMULATION_SOLVERS=calculix` 도 적는다(안 적으면 워커가 기동 기록에 경고를 남긴다).

```bash
# 예: 이 서버 해석 워커 3개(1 번 Ansys · 2~3 번 CalculiX) + STE 전용 워커 4개(4~7 번)
cd ~/apps/<slug>
printf 'SIMULATION_SOLVERS=ansys\nSIMULATION_PLACES=local\n' > worker-1.env
for i in 2 3; do printf 'SIMULATION_SOLVERS=calculix,exudyn\nSIMULATION_PLACES=local\n' > worker-$i.env; done
for i in 4 5 6 7; do printf 'SIMULATION_SOLVERS=calculix\nSIMULATION_PLACES=ste\n' > worker-$i.env; done
# 번들 폴더에서 — 워커 수를 늘리고 다시 띄운다. 끝에 「STE 전용 워커 4 개 … 권장 수에 세지 않습니다」 가 찍힌다
sudo APP_SLUG=<slug> WORKER_COUNT=7 ./deploy.sh update
journalctl -u '<slug>-worker@4' -n 5    # 「솔버 calculix, 풀 곳 ste」 가 찍힌다
```

- **몇 개 — STE 동시 한도와 같게(기본 4).** 더 두어도 한도를 넘는 STE 작업은 대기에서 기다리므로 남는 워커는 놀고,
  적으면 한도만큼 STE 에 내지 못한다. 한도를 0(없음)으로 두었다면 STE 전용 워커 수가 곧 동시에 도는 STE 작업
  수다. 관리 › 서버 「해석 설정」 에서 한도를 바꾸면 이 수도 맞춘다.
- **STE 전용 워커는 번호 끝에 둔다.** `WORKER_COUNT` 를 줄이면 번호가 큰 워커부터 내려간다 — 이 서버 워커를 줄이려다
  STE 전용 워커를 내리지 않게, 줄이기 전에 `worker-N.env` 를 다시 나눈다.
- **권장 워커 수에 세지 않는다** — `deploy.sh` 는 `worker-N.env` 에 `SIMULATION_PLACES=ste` 만 적힌 워커를 「권장 워커
  수」 에서 빼고 그 수를 한 줄로 말한다. 대부분 STE 를 기다리기만 한다. 다만 **메시와 결과 뽑기는 이 서버에서** 하므로
  그동안은 이 서버의 코어 · 메모리를 쓰고, 워커 묶음의 상한(위 2절 「워커 묶음」)은 STE 전용 워커에도 그대로다.
- **메시의 스레드 수는 워커마다 정하지 않는다** — gmsh · ccx 가 받는 스레드 수(`OMP_NUM_THREADS`)는 작업마다 고정되는
  「점당 스레드 수」(관리 › 서버 「해석 설정」, 기본 2 — STE 잡이 청하는 ncpu 와 같은 값, 고유치 덱의 STE 잡만 1)다.
  `worker-N.env` 에 적은 `OMP_NUM_THREADS` 는 작업의 값에 진다.
- **모두 `local` 이면 STE 작업은 까닭을 단 채 기다린다** — STE 전용 워커가 멈추거나 빠지면 STE 작업이 대기에 남고, 작업
  상세에 「STE 작업을 집는 워커가 없습니다 — 운영자가 STE 작업을 집는 워커를 실행해야 합니다」 가, 「워커 · 솔버」 카드
  맨 위에 같은 뜻이 빨갛게 적힌다. 반대로 모두 `ste` 면 이 서버 작업이 같은 식으로 기다린다. 「대기」 배지만 남고 아무도
  말해 주지 않는 일은 없다.
- 확인은 「워커 · 솔버」 카드의 「집는 풀 곳」 칸 — 워커마다 「이 서버」 · 「STE 클러스터」 · 「둘 다」.
