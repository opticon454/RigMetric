import { marked } from 'marked'
import { useEffect, useMemo, useRef } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

// The repository's docs/ folder, bundled at build time. It is our own trusted text, so its HTML is used as is.
const files = import.meta.glob('../../../docs/*.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const pages: Record<string, string> = Object.fromEntries(Object.entries(files).map(([path, text]) => [path.split('/').pop()!.replace(/\.md$/, ''), text]))
const slug = (text: string) => text.toLowerCase().replace(/[^a-z0-9 -]/g, '').replace(/ /g, '-')

export default function Docs() {
  const { page = 'index' } = useParams()
  const { hash } = useLocation()
  const nav = useNavigate()
  const box = useRef<HTMLElement>(null)
  const html = useMemo(() => marked.parse(pages[page] ?? '# Page not found', { async: false }), [page])
  useEffect(() => {
    box.current?.querySelectorAll('h2, h3').forEach(h => { h.id = slug(h.textContent ?? '') })
    box.current?.querySelectorAll('a').forEach(a => {
      const to = a.getAttribute('href') ?? ''
      const doc = to.match(/^([A-Za-z0-9_-]+)\.md(#.*)?$/)
      if (doc) a.setAttribute('href', `/docs/${doc[1]}${doc[2] ?? ''}`)
      else if (to.startsWith('../')) a.replaceWith(...a.childNodes)   // a source file, which the app does not serve
    })
    if (hash) document.getElementById(hash.slice(1))?.scrollIntoView()
  }, [html, hash])
  return (
    <section>
      {page !== 'index' && <p><Link to="/docs">All documentation</Link></p>}
      <article className="doc" ref={box} dangerouslySetInnerHTML={{ __html: html }} onClick={e => {
        const to = (e.target as HTMLElement).closest('a')?.getAttribute('href')
        if (to?.startsWith('/docs/') && !e.ctrlKey && !e.metaKey) { e.preventDefault(); nav(to) }
      }} />
    </section>
  )
}
