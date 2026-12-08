import type { ReactNode } from 'react'

export function Notice({ error = false, children }: { error?: boolean; children: ReactNode }) {
  return <p className={error ? 'admin-notice is-error' : 'admin-notice'} role={error ? 'alert' : 'status'}>{children}</p>
}

export function PageTitle({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="admin-page-title"><h1>{title}</h1>{children}</div>
}

export function Pager({ offset, count, change, size = 30 }: { offset: number; count: number; change: (offset: number) => void; size?: number }) {
  return <div className="admin-pager"><span>{count ? `${offset + 1}–${offset + count}` : '0 results'}</span>
    <button className="admin-neutral" disabled={!offset} onClick={() => change(Math.max(0, offset - size))}>Previous</button>
    <button className="admin-neutral" disabled={count < size} onClick={() => change(offset + size)}>Next</button>
  </div>
}

export function formatLabel(value: string) { return value.replaceAll('_', ' ') }
