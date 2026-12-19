/**
 * 준비 상태 — **엔진이 이 설치에 해석을 맡길 수 있나**(`GET /api/autopipe/setup`, ADR 0018 의 3).
 *
 * 엔진(HWAX 포털)은 `auto_profiles` 의 `service_identity` 가 참일 때만 이 단계를 부른다. 거짓이면 엔진 쪽에는
 * 「막힘(blocked)」 만 서고 까닭은 없다 — 까닭(이메일 설정 · 계정 · 전용 부서 · 구성원 · 위임)은 이 설치만
 * 안다. 그래서 서버가 빠진 것을 문장으로 주고, 화면은 **그 문장을 줄마다 그대로** 보인다 — 무엇을 할지는
 * 문장이 말한다(「운영자가 계정을 만들어 승인해야 합니다」). 화면이 문장을 고쳐 쓰면 서버와 두 벌이 된다.
 */

import { Link } from 'react-router-dom'

import { autopipeApi } from '@/modules/autopipe/api'
import { ErrorNotice } from '@/shared/components/ErrorNotice'
import { StatusBadge } from '@/shared/components/StatusBadge'
import { useResource } from '@/shared/hooks/useResource'

export function SetupCard() {
  const setup = useResource(() => autopipeApi.setup(), [])
  const one = setup.data
  // **이메일이 비면 비활성** — 통째로 끈 설치의 정상이다(ADR 0018 「끄려면」). 적었는데 거짓이면 막힌 것이다.
  const state = !one ? null : one.service_identity ? 'ready' : one.service_email ? 'blocked' : 'off'

  return (
    <section className="space-y-3" aria-labelledby="autopipe-setup">
      <h2 id="autopipe-setup" className="flex items-center gap-2 text-base font-semibold">
        준비 상태
        {state && <StatusBadge kind="autopipe" value={state} />}
      </h2>
      <p className="text-muted-foreground text-sm">
        엔진은 서비스 신원이 준비됐을 때만 이 설치에 해석을 맡깁니다. 준비되지 않으면 엔진은 이 단계를
        막힘(blocked)으로 두고, 그 까닭은 이 화면에만 표시됩니다.
      </p>
      <ErrorNotice error={setup.error} />
      {one && (
        <dl className="grid gap-3 rounded-md border p-4 text-sm sm:grid-cols-3">
          <div>
            <dt className="text-muted-foreground text-xs">서비스 신원</dt>
            <dd>
              {one.service_identity
                ? '참 — 엔진이 이 설치를 부를 수 있습니다'
                : '거짓 — 엔진이 이 설치를 부르지 못합니다'}
            </dd>
            <dd className="text-muted-foreground font-mono text-xs">
              service_identity: {String(one.service_identity)}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground text-xs">서비스 계정 이메일</dt>
            <dd className="font-mono text-xs break-all">
              {one.service_email || '— (AUTOPIPE_SERVICE_EMAIL 이 비어 있습니다)'}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground text-xs">전용 부서(주소 이름)</dt>
            <dd className="font-mono text-xs break-all">{one.workspace_slug || '—'}</dd>
          </div>
        </dl>
      )}
      {one && one.problems.length > 0 && (
        <div className="space-y-1 rounded-md border border-amber-500/40 bg-amber-500/5 p-3 text-sm">
          <p className="font-medium">빠진 것 {one.problems.length}가지</p>
          <ul aria-label="빠진 것" className="list-disc space-y-1 pl-5">
            {one.problems.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      )}
      {one && <Steps slug={one.workspace_slug} open={!one.service_identity} />}
    </section>
  )
}

/**
 * 준비 순서(ADR 0018 「운영 — 켜는 순서」) — **준비되지 않았으면 펼쳐 둔다.** 앱은 계정도 부서도 만들지
 * 않는다(자동 가입 없음) — 운영자가 이 차례로 갖춘다.
 */
function Steps({ slug, open }: { slug: string; open: boolean }) {
  return (
    <details className="rounded-md border text-sm" open={open}>
      <summary className="cursor-pointer px-3 py-2 font-medium">준비 순서 · 비활성화</summary>
      <ol className="list-decimal space-y-1 px-3 pb-3 pl-8">
        <li>포털 운영에게서 게이트웨이 서비스 계정의 이메일을 받습니다.</li>
        <li>
          그 이메일로 계정을 생성하고 승인합니다(
          <Link to="/admin/accounts" className="underline">
            관리 › 계정
          </Link>
          ). 시스템 관리자로 두지 않습니다 — 이 계정은 화면으로 로그인하지 못합니다.
        </li>
        <li>
          부서 「자동 파이프라인」 을 생성하고(주소 이름 <code>{slug || 'autopipe'}</code>) 그 계정을 구성원으로
          추가합니다(
          <Link to="/admin/workspaces" className="underline">
            관리 › 부서 정보
          </Link>
          ).
        </li>
        <li>
          서버의 <code>.env</code> 에 <code>AUTOPIPE_SERVICE_EMAIL=&lt;그 이메일&gt;</code> 을 입력하고 게이트웨이
          위임 비밀(<code>HEAX_SSO_SECRET</code>)이 있는지 확인한 뒤 서버를 다시 시작합니다.
        </li>
        <li>아래에서 profile 을 생성하고 활성화합니다.</li>
        <li>
          이 화면이 「준비됨」 인지 확인하고, 포털 운영에게 이 설치의 도구 다섯(<code>auto_profiles</code> ·{' '}
          <code>auto_check</code> · <code>auto_submit</code> · <code>auto_status</code> ·{' '}
          <code>auto_result</code>)을 등록해 달라고 요청합니다.
        </li>
      </ol>
      <p className="text-muted-foreground px-3 pb-3 text-xs">
        profile 을 비활성화하면 새 제출만 막히고 이미 낸 실행은 끝까지 갑니다. 통째로 비활성화하려면{' '}
        <code>AUTOPIPE_SERVICE_EMAIL</code> 을 비웁니다 — 서비스 신원이 거짓이 되고 엔진이 이 단계를 막힘으로
        둡니다.
      </p>
    </details>
  )
}
