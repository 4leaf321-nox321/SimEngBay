/** 화면 제목 줄. 제목·설명·오른쪽 액션의 배치를 화면마다 다시 정하지 않는다. */

import type { ReactNode } from 'react'
import { ChevronLeft } from 'lucide-react'
import { Link } from 'react-router-dom'

interface PageHeaderProps {
  title: ReactNode
  /** 제목 아래 한 줄. 이 화면이 무엇에 답하는지 적는다. 목록 같은 블록을 실어도 된다(`<div>` 로 감싼다). */
  description?: ReactNode
  actions?: ReactNode
  /**
   * 돌아갈 곳. **브라우저 뒤로가기에 기대지 않는다.**
   *
   * 링크를 새 탭으로 열었거나 주소를 붙여 넣었으면 히스토리가 아예 없다. 어디로
   * 가는지 **이름이 적힌 링크**를 두면 어떤 경로로 들어왔든 같은 곳으로 간다.
   */
  back?: { to: string; label: string }
}

export function PageHeader({ title, description, actions, back }: PageHeaderProps) {
  return (
    <div className="mb-6">
      {back && (
        <Link
          to={back.to}
          className="text-muted-foreground hover:text-foreground mb-2 -ml-1 inline-flex items-center gap-1 text-sm"
        >
          <ChevronLeft className="size-4" />
          {back.label}
        </Link>
      )}
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
          {/* <p> 가 아니라 <div> — 설명에 목록(DOE 스터디의 기준정보 칩)이 실리면 <p> 안의 <ul> 은
              HTML 이 허락하지 않아 콘솔 경고가 났다(2026-12-12). 모양은 같다(여백은 클래스가 준다). */}
          {description && <div className="text-muted-foreground mt-1 text-sm">{description}</div>}
        </div>
        {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
      </div>
    </div>
  )
}
