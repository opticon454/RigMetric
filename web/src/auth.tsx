import { createContext, useContext } from 'react'
import { RANK, type Me, type Role } from './api'

export const MeContext = createContext<Me | null>(null)
export const useMe = () => useContext(MeContext)

/** True when the signed-in person has at least this role. The server enforces the same rule; this only hides controls that would be refused. */
export function useCan(role: Role): boolean {
  const me = useMe()
  return !!me && RANK[me.role] >= RANK[role]
}
