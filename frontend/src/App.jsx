
import { useState } from 'react'
import Sidebar from './components/Sidebar'
import RoleSwitcher from './auth/RoleSwitcher'
import Login from './auth/Login'
import { AuthProvider, useAuth } from './auth/AuthContext'
import { PAGES } from './pages/registry'

function Shell() {
  const {
    role,
    roleInfo,
    can,
    canSwitchRole,
    logout,
    username,
  } = useAuth()

  const [page, setPage] = useState(null)

  const items = PAGES.filter((p) => can(p.perm))

  const current =
    items.find((p) => p.key === page) ??
    items.find((p) => p.key === roleInfo.home) ??
    items[0]

  if (!current) {
    return <div className="p-8">Нет доступных страниц</div>
  }

  const Page = current.component

  return (
    <div className="flex min-h-screen">
      <Sidebar
        active={current.key}
        items={items}
        onNavigate={setPage}
        roleLabel={roleInfo.label}
        footer={
          canSwitchRole ? (
            <div className="space-y-3">
              <RoleSwitcher />
              <button
                onClick={logout}
                className="w-full rounded-lg px-3 py-2 text-sm text-red-600 hover:bg-red-50"
              >
                Выйти из системы
              </button>
            </div>
          ) : (
            <button
              onClick={logout}
              className="w-full rounded-lg px-3 py-2 text-sm text-red-600 hover:bg-red-50"
            >
              Выйти из системы
            </button>
          )
        }
      />

      <main className="flex min-w-0 flex-1 flex-col gap-5 px-7 py-6">
        <div className="flex items-center justify-end gap-3">
          {username && (
            <span className="text-sm text-gray-500">
              {username}
            </span>
          )}
        </div>

        {import.meta.env.VITE_USE_MOCK === '1' && (
          <div className="self-start rounded-lg bg-brand px-3 py-1.5 text-xs font-semibold text-ink">
            Демо-данные (mock)
          </div>
        )}

        <Page key={`${role}-${current.key}`} />
      </main>
    </div>
  )
}

function AppContent() {
  const { isAuthenticated, authLoading } = useAuth()

  if (authLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        Проверка авторизации...
      </div>
    )
  }

  if (!isAuthenticated) {
    return <Login />
  }

  return <Shell />
}

export default function App() {
  return (
    <AuthProvider>
      <AppContent />
    </AuthProvider>
  )
}
