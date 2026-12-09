import { useEffect, useRef } from 'react'

// A filter that takes several values: a button that opens a list with a tickbox per option. Nothing ticked means "All".
export default function MultiSelect({ label, options, value, onChange, show, ariaLabel, all = 'All' }: {
  label: string; options: string[]; value: string[]; onChange: (v: string[]) => void; show?: (o: string) => string; ariaLabel?: string; all?: string
}) {
  const box = useRef<HTMLDetailsElement>(null)
  useEffect(() => {
    const away = (e: Event) => { if (box.current?.open && !box.current.contains(e.target as Node)) box.current.open = false }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape' && box.current?.open) { box.current.open = false; box.current.querySelector('summary')?.focus() } }
    document.addEventListener('mousedown', away); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc) }
  }, [])
  const shown = [...new Set([...options, ...value])]   // keep a ticked value visible even when the other filters no longer offer it
  const text = value.length === 0 ? all : value.length === 1 ? (show?.(value[0]) ?? value[0]).trim() : `${value.length} selected`
  return (
    <details className="multi" ref={box}>
      <summary><span className="multi-label">{label}</span> <span className="multi-value">{text}</span></summary>
      <div className="multi-list" role="group" aria-label={ariaLabel ?? label}>
        {shown.length === 0 && <span className="muted">Nothing to choose</span>}
        {shown.length > 0 && <label className="multi-option"><input type="checkbox" checked={value.length === 0} onChange={() => onChange([])} /> {all}</label>}
        {shown.map(o => <label key={o} className="multi-option"><input type="checkbox" checked={value.includes(o)} onChange={e => onChange(e.target.checked ? [...value, o] : value.filter(x => x !== o))} /> {show?.(o) ?? o}</label>)}
      </div>
    </details>
  )
}

export const split = (v: string | null | undefined) => (v ? v.split(',').filter(Boolean) : [])
