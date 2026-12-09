import type { ReactNode } from 'react'

// Filters stay open on a wide screen and fold behind one button on a phone, so results are not pushed off the first screen.
export default function Filters({ active, children }: { active?: number; children: ReactNode }) {
  return <details className="filterbox" open={window.matchMedia('(min-width: 768px)').matches || undefined}><summary>Filters{active ? ` (${active} active)` : ''}</summary>{children}</details>
}
