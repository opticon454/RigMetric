import { useEffect, useState, type ReactNode } from 'react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { api, type Me, RANK } from '../api'
import { useLiveState } from '../live'
import AskAi from './AskAi'
import logo from '../assets/Show-RigMetricLogo.png'

type Role = 'viewer' | 'operator' | 'admin'
// One definition drives the sidebar, the top bar menus, the phone drawer and the phone tab bar.
const GROUPS: [string, [string, string, Role][]][] = [
  ['Results', [['/recommendations', 'Recommendations', 'viewer'], ['/standings', 'Standings', 'viewer'], ['/runs', 'Runs', 'viewer'], ['/explore', 'Explore', 'viewer']]],
  ['Testing', [['/run', 'Run tests', 'operator'], ['/schedules', 'Schedules and queue', 'viewer']]],
  ['Lab', [['/hosts', 'Hardware', 'viewer'], ['/stability', 'Stability', 'viewer'], ['/docs', 'Docs', 'viewer']]],
  ['Admin', [['/people', 'People', 'admin'], ['/settings', 'Settings', 'admin'], ['/audit', 'Audit', 'admin']]],
]
const ICON: Record<string, string> = {
  '/recommendations': 'M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z',
  '/standings': 'M3 21V13h6v8zM9 21V4h6v17zM15 21V9h6v12z',
  '/runs': 'M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01',
  '/explore': 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-5-5',
  '/run': 'M6 4l14 8-14 8z',
  '/schedules': 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2',
  '/hosts': 'M7 7h10v10H7zM10 2v3M14 2v3M10 19v3M14 19v3M2 10h3M2 14h3M19 10h3M19 14h3',
  '/stability': 'M3 12h4l3-8 4 16 3-8h4',
  '/docs': 'M5 3h10l4 4v14H5zM9 12h6M9 16h6',
  '/people': 'M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM4 21a8 8 0 0 1 16 0',
  '/settings': 'M4 6h16M4 12h16M4 18h16M8 4v4M16 10v4M10 16v4',
  '/audit': 'M6 2h9l5 5v15H6zM14 2v6h6M9 13h6M9 17h6',
}
const TABS: [string, string, Role][] = [['/recommendations', 'Best', 'viewer'], ['/runs', 'Runs', 'viewer'], ['/run', 'Run', 'operator'], ['/hosts', 'Hardware', 'viewer']]

function Icon({ d }: { d: string }) {
  return <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={d} /></svg>
}

function LiveBadge() {
  const { connected, paused, setPaused, pending } = useLiveState()
  return (
    <div className="live" role="status" aria-live="polite">
      <span className={`dot-state ${connected ? (paused ? 'paused' : 'on') : 'off'}`} aria-hidden="true" />
      <span>{!connected ? 'Reconnecting' : paused ? `Paused${pending ? `, ${pending} waiting` : ''}` : 'Live'}</span>
      <button type="button" onClick={() => setPaused(!paused)} aria-pressed={paused}>{paused ? 'Resume' : 'Pause'}</button>
    </div>
  )
}

export default function Shell({ me, onOut, theme, toggleTheme, children }: { me: Me; onOut: () => void; theme: string; toggleTheme: () => void; children: ReactNode }) {
  const nav = useNavigate()
  const { pathname } = useLocation()
  const [open, setOpen] = useState(false)
  const [layout, setLayout] = useState(() => { try { if (localStorage.getItem('nav') === 'top') return 'top' } catch { /* noop */ } return 'side' })
  useEffect(() => { document.documentElement.dataset.nav = layout; return () => { delete document.documentElement.dataset.nav } }, [layout])   // the sign-in page has no shell
  useEffect(() => setOpen(false), [pathname])   // the phone drawer closes once a page is chosen
  useEffect(() => { if (!open) return; const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }; document.addEventListener('keydown', esc); return () => document.removeEventListener('keydown', esc) }, [open])
  const [collapsed, setCollapsed] = useState(() => { try { return localStorage.getItem('navCollapsed') === '1' } catch { return false } })
  useEffect(() => { if (collapsed) document.documentElement.dataset.navCollapsed = ''; return () => { delete document.documentElement.dataset.navCollapsed } }, [collapsed])
  const fold = () => setCollapsed(c => { try { localStorage.setItem('navCollapsed', c ? '0' : '1') } catch { /* noop */ } return !c })
  const flip = () => setLayout(l => { const next = l === 'top' ? 'side' : 'top'; try { localStorage.setItem('nav', next) } catch { /* noop */ } return next })
  const can = (r: Role) => RANK[me.role] >= RANK[r]
  const listed = (to: string, r: Role) => can(r) && (me.multi_user || to !== '/people')   // People exists only with accounts
  return (
    <>
      <a href="#main" className="skip">Skip to content</a>
      <header className="top" data-open={open || undefined}>
        <button type="button" className="icon-btn menu-btn" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}><Icon d="M3 6h18M3 12h18M3 18h18" /></button>
        <Link to="/" className="brand"><img src={logo} alt="RigMetric" /></Link>
        {open && <div className="scrim" onClick={() => setOpen(false)} />}
        <div className="drawer">
          <nav aria-label="Main" className="mainnav">
            {GROUPS.map(([title, links]) => links.some(([to, , r]) => listed(to, r)) && (
              <div className="navgroup" key={title}>
                {/* Focusable only in the top bar layout, where the group opens as a menu on hover or focus. */}
                <div className="navgroup-title" tabIndex={layout === 'top' ? 0 : undefined}>{title}</div>
                <div className="navgroup-links">{links.filter(([to, , r]) => listed(to, r)).map(([to, text]) => <NavLink key={to} to={to} title={collapsed && layout === 'side' ? text : undefined}><Icon d={ICON[to]} /><span className="nav-text">{text}</span></NavLink>)}</div>
              </div>
            ))}
          </nav>
          <div className="utils">
            <button type="button" className="icon-btn" onClick={toggleTheme} aria-label="Toggle theme" title="Toggle theme">
              <Icon d={theme === 'dark' ? 'M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10zM12 1v2M12 21v2M4.22 4.22l1.42 1.42M18.36 18.36l1.42 1.42M1 12h2M21 12h2M4.22 19.78l1.42-1.42M18.36 5.64l1.42-1.42' : 'M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z'} />
              <span className="util-label">{theme === 'dark' ? 'Light theme' : 'Dark theme'}</span>
            </button>
            <button type="button" className="icon-btn layout-btn" onClick={flip} aria-label={layout === 'top' ? 'Switch to sidebar layout' : 'Switch to top bar layout'} title={layout === 'top' ? 'Switch to sidebar layout' : 'Switch to top bar layout'}>
              <Icon d={layout === 'top' ? 'M3 4h18v16H3zM9 4v16' : 'M3 4h18v16H3zM3 9h18'} />
              <span className="util-label">{layout === 'top' ? 'Sidebar layout' : 'Top bar layout'}</span>
            </button>
            <button type="button" className="icon-btn collapse-btn" onClick={fold} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}>
              <Icon d={collapsed ? 'M9 6l6 6-6 6' : 'M15 6l-6 6 6 6'} />
            </button>
            <div className="usermenu">
              {me.multi_user
                ? <NavLink to="/account" className="who" title={`Signed in as ${me.username}`}>{me.display_name} <span className="role">{me.role}</span></NavLink>
                : me.via === 'browser' && <span className="role" title="Anyone who can reach this page can control the lab. Set RIGMETRIC_SHARED_SECRET=true to ask for a password.">Open access</span>}
              {(me.multi_user ? me.via !== 'open' : me.via === 'session') && <button type="button" onClick={async () => { try { await api('/api/auth/logout', { method: 'POST' }) } catch { /* already signed out */ } onOut(); nav('/') }}>Sign out</button>}
            </div>
          </div>
        </div>
        <LiveBadge />
        <AskAi />
      </header>
      <main id="main" tabIndex={-1}>{children}</main>
      <nav className="tabbar" aria-label="Quick">
        {TABS.filter(([, , r]) => can(r)).map(([to, text]) => <NavLink key={to} to={to}><Icon d={ICON[to]} />{text}</NavLink>)}
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}><Icon d="M5 12h.01M12 12h.01M19 12h.01" />More</button>
      </nav>
    </>
  )
}
