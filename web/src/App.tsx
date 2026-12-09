import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { api, type AuthStatus, type Me, RANK } from './api'
import { MeContext } from './auth'
import { LiveProvider } from './live'
import Dashboard from './pages/Dashboard'
import Runs from './pages/Runs'
import RunDetail from './pages/RunDetail'
import Compare from './pages/Compare'
import Explore from './pages/Explore'
import Hosts from './pages/Hosts'
import RunTests from './pages/RunTests'
import Schedules from './pages/Schedules'
import Stability from './pages/Stability'
import Recommendations from './pages/Recommendations'
import Standings from './pages/Standings'
import Login from './pages/Login'
import Account from './pages/Account'
import Settings from './pages/Settings'
import Users from './pages/Users'
import Audit from './pages/Audit'
import Shell from './components/Shell'

const Docs = lazy(() => import('./pages/Docs'))

export default function App() {
  const [status, setStatus] = useState<AuthStatus | null>(null)
  const [me, setMe] = useState<Me | null>(null)
  const [checked, setChecked] = useState(false)
  const load = useCallback(async () => {
    try { setStatus(await api<AuthStatus>('/api/auth/status')) } catch { /* the sign-in page shows the error */ }
    try { setMe(await api<Me>('/api/auth/me')) } catch { setMe(null) }
    setChecked(true)
  }, [])
  useEffect(() => { void load() }, [load])
  const [theme, setTheme] = useState(() => { try { const s = localStorage.getItem('theme'); if (s === 'light' || s === 'dark') return s } catch { /* noop */ } return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light' })
  useEffect(() => { document.documentElement.dataset.theme = theme }, [theme])
  const toggleTheme = () => setTheme(t => { const next = t === 'dark' ? 'light' : 'dark'; try { localStorage.setItem('theme', next) } catch { /* noop */ } return next })
  // A session that ends while the page is open (signed out elsewhere, account disabled) returns to the sign-in page.
  useEffect(() => { const h = (e: PromiseRejectionEvent) => { if ((e.reason as any)?.status === 401) setMe(null) }; window.addEventListener('unhandledrejection', h); return () => window.removeEventListener('unhandledrejection', h) }, [])
  if (!checked) return <main><p>Loading.</p></main>
  if (!me) return <Login onDone={m => { setMe(m); void load() }} />
  if (me.must_change_password) return <MeContext.Provider value={me}><main><Account me={me} onChanged={() => void load()} /></main></MeContext.Provider>
  void status
  return (
    <MeContext.Provider value={me}>
      <LiveProvider>{/* the event stream starts only once someone is signed in */}
      <Shell me={me} onOut={() => setMe(null)} theme={theme} toggleTheme={toggleTheme}>
        <Routes>
          <Route path="/" element={<Navigate to="/recommendations" replace />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/runs" element={<Runs />} />
          <Route path="/runs/:id" element={<RunDetail />} />
          <Route path="/compare" element={<Compare />} />
          <Route path="/explore" element={<Explore />} />
          <Route path="/recommendations" element={<Recommendations />} />
          <Route path="/standings" element={<Standings />} />
          <Route path="/run" element={RANK[me.role] >= RANK.operator ? <RunTests /> : <p>Running tests needs the operator role.</p>} />
          <Route path="/schedules" element={<Schedules />} />
          <Route path="/hosts" element={<Hosts />} />
          <Route path="/hosts/:id" element={<Hosts />} />
          <Route path="/stability" element={<Stability />} />
          <Route path="/docs/:page?" element={<Suspense fallback={<p>Loading.</p>}><Docs /></Suspense>} />
          <Route path="/account" element={me.multi_user ? <Account me={me} onChanged={() => void load()} /> : <Navigate to="/" replace />} />
          <Route path="/users" element={<Navigate to="/people" replace />} />
          <Route path="/people" element={!me.multi_user ? <Navigate to="/" replace /> : RANK[me.role] >= RANK.admin ? <Users /> : <p>This needs the admin role.</p>} />
          <Route path="/settings" element={RANK[me.role] >= RANK.admin ? <Settings /> : <p>This needs the admin role.</p>} />
          <Route path="/audit" element={RANK[me.role] >= RANK.admin ? <Audit /> : <p>This needs the admin role.</p>} />
          <Route path="*" element={<p>Page not found.</p>} />
        </Routes>
      </Shell>
      </LiveProvider>
    </MeContext.Provider>
  )
}
