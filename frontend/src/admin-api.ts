import { useEffect, useState } from 'react'

export async function adminApi<T>(path: string, method = 'GET', body?: FormData | object): Promise<T> {
  const headers = new Headers({ 'X-Admin-Request': '1' })
  if (body && !(body instanceof FormData)) headers.set('Content-Type', 'application/json')
  const response = await fetch(`/api/v1${path}`, {
    method, headers, body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined,
  })
  if (!response.ok) {
    if (response.status === 401 && !['/admin/login', '/admin/session'].includes(path)) {
      window.dispatchEvent(new Event('admin-session-expired'))
    }
    const payload = await response.json().catch(() => ({}))
    const message = payload.error?.message ?? `Request failed (${response.status}).`
    const issue = payload.error?.issues?.[0]?.location?.slice(1).join('.')
    throw new Error(issue ? `${message} Check ${issue}.` : message)
  }
  return response.status === 204 ? undefined as T : await response.json() as T
}

export function useApi<T>(path: string | null) {
  const [revision, setRevision] = useState(0)
  const [value, setValue] = useState<{ path: string; data?: T; error?: string }>({ path: '' })
  useEffect(() => {
    if (!path) return
    let current = true
    adminApi<T>(path).then(data => { if (current) setValue({ path, data }) })
      .catch((error: Error) => { if (current) setValue({ path, error: error.message }) })
    return () => { current = false }
  }, [path, revision])
  const displayed = value.path === path ? value : { data: undefined, error: undefined }
  return { ...displayed, refresh: () => setRevision(previous => previous + 1) }
}
