
const BASE = import.meta.env.VITE_API_URL ?? ''
const USE_MOCK = import.meta.env.VITE_USE_MOCK === '1'

const ACCESS_KEY = 'siz.accessToken'
const REFRESH_KEY = 'siz.refreshToken'

export class ApiError extends Error {
  constructor(status, body) {
    super(`API ${status}`)
    this.status = status
    this.body = body
  }
}

// Работа с токенами
export function getAccessToken() {
  try {
    return localStorage.getItem(ACCESS_KEY)
  } catch {
    return null
  }
}

function getRefreshToken() {
  try {
    return localStorage.getItem(REFRESH_KEY)
  } catch {
    return null
  }
}

export function saveTokens(access, refresh) {
  localStorage.setItem(ACCESS_KEY, access)
  if (refresh) localStorage.setItem(REFRESH_KEY, refresh)
}

export function clearTokens() {
  localStorage.removeItem(ACCESS_KEY)
  localStorage.removeItem(REFRESH_KEY)
  window.dispatchEvent(new Event('auth:logout'))
}

// Вход через Django SimpleJWT
export async function loginRequest(username, password) {
  const res = await fetch(`${BASE}/api/auth/login/`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
    },
    body: JSON.stringify({ username, password }),
  })

  const data = await res.json().catch(() => ({}))

  if (!res.ok) {
    throw new ApiError(res.status, JSON.stringify(data))
  }

  if (!data.access || !data.refresh) {
    throw new Error('Сервер не вернул JWT-токены')
  }

  saveTokens(data.access, data.refresh)
  return data
}

// Обновление access-токена
let refreshPromise = null

async function refreshAccessToken() {
  const refresh = getRefreshToken()

  if (!refresh) {
    clearTokens()
    throw new ApiError(401, 'Сессия завершена. Войдите снова.')
  }

  if (!refreshPromise) {
    refreshPromise = (async () => {
      try {
        const res = await fetch(`${BASE}/api/auth/refresh/`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Accept: 'application/json',
          },
          body: JSON.stringify({ refresh }),
        })

        const data = await res.json().catch(() => ({}))

        if (!res.ok || !data.access) {
          throw new Error('Не удалось обновить токен')
        }

        saveTokens(data.access, data.refresh)
        return data.access
      } catch (error) {
        clearTokens()
        throw error
      } finally {
        refreshPromise = null
      }
    })()
  }

  return refreshPromise
}

// Универсальный запрос с автоматическим обновлением токена
async function authorizedFetch(path, options = {}) {
  const makeRequest = (token) => {
    const headers = new Headers(options.headers || {})
    headers.set('Accept', 'application/json')

    if (token) {
      headers.set('Authorization', `Bearer ${token}`)
    }

    return fetch(`${BASE}${path}`, {
      ...options,
      headers,
    })
  }

  let token = getAccessToken()
  let res = await makeRequest(token)

  if (res.status === 401 && token) {
    token = await refreshAccessToken()
    res = await makeRequest(token)
  }

  return res
}

/** GET-запросы */
export async function apiGet(path, params = {}) {
  if (USE_MOCK) {
    return (await import('./mockApi')).mockGet(path, params)
  }

  const qs = new URLSearchParams(
    Object.entries(params).filter(
      ([, v]) => v !== undefined && v !== null && v !== '',
    ),
  )

  const res = await authorizedFetch(
    `${path}${qs.size ? `?${qs}` : ''}`,
  )

  if (!res.ok) {
    throw new ApiError(res.status, await res.text().catch(() => ''))
  }

  return res.json()
}

/** POST / PATCH / DELETE */
export async function apiSend(method, path, body) {
  if (USE_MOCK) {
    return (await import('./mockApi')).mockSend(method, path, body)
  }

  const res = await authorizedFetch(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })

  if (!res.ok) {
    throw new ApiError(res.status, await res.text().catch(() => ''))
  }

  return res.status === 204 ? null : res.json()
}

export const apiPatch = (path, body) => apiSend('PATCH', path, body)

/** Загрузка файла с прогрессом через XMLHttpRequest */
export function apiUpload(path, formData, { onProgress, signal } = {}) {
  if (USE_MOCK) {
    return import('./mockApi').then((m) =>
      m.mockUpload(formData, { onProgress, signal }),
    )
  }

  const send = (token) =>
    new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest()
      xhr.open('POST', `${BASE}${path}`)
      xhr.setRequestHeader('Accept', 'application/json')

      if (token) {
        xhr.setRequestHeader('Authorization', `Bearer ${token}`)
      }

      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) onProgress?.(e.loaded, e.total)
      }

      xhr.onload = () => resolve(xhr)
      xhr.onerror = () => reject(new Error('Нет связи с сервером'))
      xhr.onabort = () =>
        reject(new DOMException('Загрузка отменена', 'AbortError'))

      if (signal?.aborted) {
        xhr.abort()
        return
      }

      signal?.addEventListener('abort', () => xhr.abort(), { once: true })
      xhr.send(formData)
    })

  return (async () => {
    let xhr = await send(getAccessToken())

    if (xhr.status === 401 && getAccessToken()) {
      const newToken = await refreshAccessToken()
      xhr = await send(newToken)
    }

    if (xhr.status < 200 || xhr.status >= 300) {
      throw new ApiError(xhr.status, xhr.responseText)
    }

    try {
      return JSON.parse(xhr.responseText)
    } catch {
      return null
    }
  })()
}

/** Ошибка DRF → удобный формат для формы */
export function parseApiError(err) {
  if (!(err instanceof ApiError)) {
    return { fields: {}, message: 'Нет связи с сервером' }
  }

  try {
    const body = JSON.parse(err.body)

    if (body && typeof body === 'object') {
      const fields = {}
      const general = []

      for (const [k, v] of Object.entries(body)) {
        const text = [].concat(v).join(' ')
        if (k === 'detail' || k === 'non_field_errors') {
          general.push(text)
        } else {
          fields[k] = text
        }
      }

      return {
        fields,
        message:
          general.join(' ') ||
          (Object.keys(fields).length
            ? 'Проверьте поля формы'
            : `Ошибка ${err.status}`),
      }
    }
  } catch {
    // Тело не JSON
  }

  return { fields: {}, message: `Ошибка сервера (${err.status})` }
}

/** Получение всех страниц списка */
export async function fetchAll(path, params = {}, maxPages = 20) {
  const items = []

  for (let page = 1; page <= maxPages; page++) {
    const data = await apiGet(path, { ...params, page })

    if (Array.isArray(data)) return data

    items.push(...data.results)
    if (!data.next) break
  }

  return items
}

export const api = {
  cameras: () => fetchAll('/api/cameras/'),
  zones: () => fetchAll('/api/zones/'),
  violations: (params) => apiGet('/api/violations/', params),
  summaries: (camera) => apiGet('/api/summaries/', { camera }),
  summariesSince: (date_from) =>
    fetchAll('/api/summaries/', { date_from }, 40),

  violationsCount: async (params) =>
    (await apiGet('/api/violations/', { ...params, page: 1 })).count,

  saveCamera: (id, data) =>
    id
      ? apiSend('PATCH', `/api/cameras/${id}/`, data)
      : apiSend('POST', '/api/cameras/', data),

  deleteCamera: (id) => apiSend('DELETE', `/api/cameras/${id}/`),

  saveZone: (id, data) =>
    id
      ? apiSend('PATCH', `/api/zones/${id}/`, data)
      : apiSend('POST', '/api/zones/', data),

  deleteZone: (id) => apiSend('DELETE', `/api/zones/${id}/`),

  setZoneRule: ({ zone, code, enabled, rule }) =>
    rule
      ? apiSend('PATCH', `/api/ppe-rules/${rule.id}/`, {
          is_active: enabled,
        })
      : apiSend('POST', '/api/ppe-rules/', {
          zone,
          code,
          is_active: true,
        }),

  video: (id) => apiGet(`/api/videos/${id}/`),
  videos: () => fetchAll('/api/videos/'),

  uploadVideo: (file, camera, opts) => {
    const fd = new FormData()
    fd.append('file', file)
    if (camera) fd.append('camera', camera)
    return apiUpload('/api/videos/', fd, opts)
  },

  deleteVideo: (id) => apiSend('DELETE', `/api/videos/${id}/`),

  violationsSince: (date_from) =>
    fetchAll('/api/violations/', { date_from }, 20),

  setViolationStatus: (id, status) =>
    apiPatch(`/api/violations/${id}/`, { status }),
}
