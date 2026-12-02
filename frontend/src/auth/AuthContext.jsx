
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react'

import { ROLES, hasPermission } from './roles'
import {
  loginRequest,
  clearTokens,
  getAccessToken,
} from '../api/client'

const DEMO_SWITCH =
  import.meta.env.DEV || import.meta.env.VITE_USE_MOCK === '1'

const KEY = 'siz.demoRole'

function loadRole() {
  try {
    const r = localStorage.getItem(KEY)
    return ROLES[r] ? r : 'manager'
  } catch {
    return 'manager'
  }
}

const Ctx = createContext(null)

export function AuthProvider({ children }) {
  const [role, setRoleState] = useState(loadRole)
  const [isAuthenticated, setIsAuthenticated] = useState(
    () => Boolean(getAccessToken()),
  )
  const [authLoading, setAuthLoading] = useState(true)
  const [username, setUsername] = useState('')

  // Проверяем наличие сохранённой сессии
  useEffect(() => {
    setIsAuthenticated(Boolean(getAccessToken()))
    setAuthLoading(false)
  }, [])

  // Если API-клиент завершил сессию из-за ошибки обновления токена
  useEffect(() => {
    const handleLogout = () => {
      setIsAuthenticated(false)
      setUsername('')
    }

    window.addEventListener('auth:logout', handleLogout)

    return () => {
      window.removeEventListener('auth:logout', handleLogout)
    }
  }, [])

  const login = useCallback(async (user, password) => {
    const data = await loginRequest(user, password)

    setUsername(user)
    setIsAuthenticated(true)

    return data
  }, [])

  const logout = useCallback(() => {
    clearTokens()
    setIsAuthenticated(false)
    setUsername('')
  }, [])

  const setRole = useCallback((r) => {
    if (!ROLES[r]) return

    setRoleState(r)

    try {
      localStorage.setItem(KEY, r)
    } catch {
      // Хранилище недоступно
    }
  }, [])

  const value = useMemo(
    () => ({
      role,
      roleInfo: ROLES[role],
      setRole,
      can: (perm) => hasPermission(role, perm),
      canSwitchRole: DEMO_SWITCH,

      isAuthenticated,
      authLoading,
      username,
      login,
      logout,
    }),
    [
      role,
      setRole,
      isAuthenticated,
      authLoading,
      username,
      login,
      logout,
    ],
  )

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAuth() {
  const v = useContext(Ctx)

  if (!v) {
    throw new Error('useAuth нужно вызывать внутри <AuthProvider>')
  }

  return v
}

export function Can({ perm, children, fallback = null }) {
  return useAuth().can(perm) ? children : fallback
}
