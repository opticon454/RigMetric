import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { useMe } from '../auth'

type Mode = 'read_only' | 'plan' | 'manual' | 'accept_edits' | 'auto' | 'bypass'

interface ChatMessage {
  role: 'user' | 'assistant'
  content: string
  actions?: AiAction[]
  steps?: Array<{ tool: string; arguments: unknown }>
}

interface AiResponse {
  content?: string
  reply?: string
  steps?: Array<{ tool: string; arguments: unknown }>
  effective_mode?: string
  actions?: Array<{ id: string; tool: string; summary: string; arguments: unknown; status: string; message?: string }>
}

interface AiAction {
  id: string
  tool: string
  summary: string
  arguments: unknown
  status: 'done' | 'failed' | 'pending' | 'expired'
  message?: string
  timestamp: number
}



function parseInlineRich(text: string): ReactNode[] {
  const nodes: ReactNode[] = []
  let key = 0
  let lastIdx = 0

  const codeRe = /`([^`]+)`/g
  let m
  while ((m = codeRe.exec(text)) !== null) {
    if (m.index > lastIdx) nodes.push(...parseInlineNoCode(text.slice(lastIdx, m.index), key))
    nodes.push(<code key={key++}>{m[1]}</code>)
    lastIdx = m.index + m[0].length
  }
  if (lastIdx < text.length) nodes.push(...parseInlineNoCode(text.slice(lastIdx), key))
  return nodes
}

function parseInlineNoCode(text: string, startKey: number): ReactNode[] {
  const nodes: ReactNode[] = []
  let key = startKey
  let lastIdx = 0

  const re = /\*\*(.+?)\*\*|\[(.+?)\]\((\/[^\)]+)\)/g
  let m
  while ((m = re.exec(text)) !== null) {
    if (m.index > lastIdx) nodes.push(text.slice(lastIdx, m.index))
    if (m[1]) nodes.push(<strong key={key++}>{m[1]}</strong>)
    else if (m[2] && m[3]) nodes.push(<Link key={key++} to={m[3]}>{m[2]}</Link>)
    lastIdx = m.index + m[0].length
  }
  if (lastIdx < text.length) nodes.push(text.slice(lastIdx))
  return nodes
}

function parseContent(text: string): ReactNode[] {
  const blocks = text.split(/\n\n+/)
  const nodes: ReactNode[] = []
  for (let i = 0; i < blocks.length; i++) {
    const block = blocks[i].trim()
    if (!block) continue
    const lines = block.split('\n').map(l => l.trim()).filter(Boolean)
    if (lines.length > 0 && lines.every(l => /^[-*]\s/.test(l))) {
      nodes.push(
        <ul key={i}>
          {lines.map((l, j) => (
            <li key={j}>{parseInlineRich(l.replace(/^[-*]\s/, ''))}</li>
          ))}
        </ul>
      )
    } else {
      nodes.push(<p key={i}>{parseInlineRich(lines.join(' '))}</p>)
    }
  }
  return nodes
}

function ActionCard({ action, onConfirm, onCancel }: { action: AiAction; onConfirm: () => void; onCancel: () => void }) {
  const isExpired = action.status === 'expired'
  const isDone = action.status === 'done'
  const isFailed = action.status === 'failed'
  // isPending checked inline below

  if (isExpired) {
    return (
      <div className="askai-action-card askai-action-expired">
        <div className="askai-action-header">
          <strong>{action.tool}</strong>
          <span className="askai-action-badge askai-action-badge-expired">Expired, ask again</span>
        </div>
      </div>
    )
  }

  if (isDone) {
    return (
      <div className="askai-action-card askai-action-done">
        <div className="askai-action-header">
          <strong>{action.tool}</strong>
          <span className="askai-action-badge askai-action-badge-done">&#x2713; Done: {action.message}</span>
        </div>
      </div>
    )
  }

  if (isFailed) {
    return (
      <div className="askai-action-card askai-action-failed">
        <div className="askai-action-header">
          <strong>{action.tool}</strong>
          <span className="askai-action-badge askai-action-badge-failed">{action.message}</span>
        </div>
      </div>
    )
  }

  return (
    <div className="askai-action-card askai-action-pending">
      <div className="askai-action-header">
        <strong>{action.tool}</strong>
        <span className="askai-action-badge askai-action-badge-pending">Pending</span>
      </div>
      <details className="askai-action-details">
        <summary>Details</summary>
        <p>{action.summary}</p>
        {action.arguments != null && <pre>{JSON.stringify(action.arguments, null, 2)}</pre>}
      </details>
      <div className="askai-action-buttons">
        <button type="button" className="askai-btn-primary" onClick={onConfirm}>Confirm</button>
        <button type="button" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  )
}

const STORAGE_KEY = 'askai-chat'
const MODE_STORAGE_KEY = 'askai-mode'
const ACTIONS_STORAGE_KEY = 'askai-actions'
const ALL_MODES: Mode[] = ['read_only', 'plan', 'manual', 'accept_edits', 'auto', 'bypass']
const DEFAULT_MODES: Mode[] = ['read_only', 'plan', 'manual']

function loadSessionMode(): Mode | null {
  try { const v = sessionStorage.getItem(MODE_STORAGE_KEY); return (v && ALL_MODES.includes(v as Mode) ? v as Mode : null) } catch { return null }
}

function saveSessionMode(mode: Mode) {
  try { sessionStorage.setItem(MODE_STORAGE_KEY, mode) } catch { /* ignore */ }
}

function loadSessionActions(): AiAction[] {
  try { const raw = sessionStorage.getItem(ACTIONS_STORAGE_KEY); if (raw) return JSON.parse(raw) } catch { /* ignore */ }
  return []
}

function saveSessionActions(actions: AiAction[]) {
  try { sessionStorage.setItem(ACTIONS_STORAGE_KEY, JSON.stringify(actions)) } catch { /* ignore */ }
}

function loadMessages(): ChatMessage[] {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    if (raw) return JSON.parse(raw)
  } catch { /* ignore */ }
  return []
}

function saveMessages(messages: ChatMessage[]) {
  try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(messages)) } catch { /* ignore */ }
}

const STARTER_QUESTIONS = [
  'Which model is best for coding?',
  'Compare the fastest and the most accurate models',
  'Which hosts had outages recently?',
]

export default function AskAi() {
  const me = useMe()
  const isAdmin = me?.role === 'admin'
  const [open, setOpen] = useState(false)
  const [messages, setMessages] = useState<ChatMessage[]>(loadMessages)
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [availableModes, setAvailableModes] = useState<Mode[]>(DEFAULT_MODES)
  const [mode, setMode] = useState<Mode>(() => loadSessionMode() ?? 'read_only')
  const [effectiveMode, setEffectiveMode] = useState<string | undefined>()
  const [actions, setActions] = useState<AiAction[]>(loadSessionActions)
  const [planContent, setPlanContent] = useState<string | null>(null)
  const fabRef = useRef<HTMLButtonElement>(null)
  const drawerRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  useEffect(() => { saveMessages(messages) }, [messages])

  useEffect(() => {
    const loadModes = async () => {
      try {
        if (isAdmin) {
          const settings = await api<{ settings: { max_mode?: string } }>('/api/settings/ai')
          if (settings.settings.max_mode) {
            const idx = ALL_MODES.indexOf(settings.settings.max_mode as Mode)
            if (idx >= 0) { setAvailableModes(ALL_MODES.slice(0, idx + 1)); return }
          }
        }
        try {
          const modes = await api<string[]>('/api/ai/modes')
          const filtered = modes.filter(m => ALL_MODES.includes(m as Mode))
          if (filtered.length > 0) { setAvailableModes(filtered as Mode[]); return }
        } catch { /* fall through */ }
        setAvailableModes(DEFAULT_MODES)
      } catch { setAvailableModes(DEFAULT_MODES) }
    }
    if (open) loadModes()
  }, [open, isAdmin])

  useEffect(() => { saveSessionMode(mode) }, [mode])

  useEffect(() => { saveSessionActions(actions) }, [actions])

  useEffect(() => {
    const interval = setInterval(() => {
      const expired = actions.filter(a => a.status === 'pending' && Date.now() - a.timestamp > 600000)
      if (expired.length === 0) return
      setActions(prev => prev.map(a => expired.find(e => e.id === a.id) ? { ...a, status: 'expired' as const } : a))
    }, 10000)
    return () => clearInterval(interval)
  }, [actions])

  useEffect(() => {
    if (!open) return
    const timer = setTimeout(() => textareaRef.current?.focus(), 100)
    return () => clearTimeout(timer)
  }, [open])

  useEffect(() => {
    if (!open) return
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { setOpen(false); fabRef.current?.focus() }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [open])

  const sendMessage = useCallback(async (text?: string) => {
    const msg = (text ?? input).trim()
    if (!msg || loading) return
    const userMsg: ChatMessage = { role: 'user', content: msg }
    const updated = [...messages, userMsg]
    setMessages(updated)
    setInput('')
    setError(null)
    setLoading(true)
    setPlanContent(null)
    try {
      const res = await api<AiResponse>('/api/ai/chat', { method: 'POST', json: { messages: updated, mode } })
      setEffectiveMode(res.effective_mode)
      const assistantActions: AiAction[] = (res.actions ?? []).map(a => ({ ...a, timestamp: Date.now(), status: (a.status as AiAction['status']) ?? 'pending' }))
      if (assistantActions.length > 0) {
        setActions(prev => [...prev, ...assistantActions])
      }
      let assistantContent = res.content ?? res.reply ?? ''
      if (res.effective_mode === 'plan' && assistantContent) {
        setPlanContent(assistantContent)
      }
      // Pending actions render from the live actions list (it updates on Confirm/Cancel), not from the message snapshot
      const assistantMsg: ChatMessage = {
        role: 'assistant',
        content: assistantContent,
        steps: res.steps && res.steps.length > 0 ? res.steps : undefined,
      }
      setMessages(prev => [...prev, assistantMsg])
    } catch (err: unknown) {
      const ae = err as { status?: number; message?: string }
      if (ae.status === 409) {
        setError(ae.message ?? 'AI configuration error')
      } else {
        setError('Failed to get a response. Please try again.')
      }
    } finally {
      setLoading(false)
    }
  }, [input, loading, messages, mode])

  const handleKey = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage() }
    if (e.key === 'Tab' && e.shiftKey) {
      e.preventDefault()
      const idx = availableModes.indexOf(mode)
      const nextIdx = (idx + 1) % availableModes.length
      setMode(availableModes[nextIdx])
    }
  }

  const clearChat = () => { setMessages([]); setError(null); try { sessionStorage.removeItem(STORAGE_KEY) } catch { /* noop */ } }

  const handleConfirmAction = async (actionId: string) => {
    try {
      await api(`/api/ai/actions/${actionId}/confirm`, { method: 'POST' })
      setActions(prev => prev.map(a => a.id === actionId ? { ...a, status: 'done' as const, message: 'Action confirmed' } : a))
    } catch {
      setActions(prev => prev.map(a => a.id === actionId ? { ...a, status: 'failed' as const, message: 'Confirmation failed' } : a))
    }
  }

  const handleCancelAction = async (actionId: string) => {
    try {
      await api(`/api/ai/actions/${actionId}/cancel`, { method: 'POST' })
      setActions(prev => prev.map(a => a.id === actionId ? { ...a, status: 'done' as const, message: 'Action cancelled' } : a))
    } catch {
      setActions(prev => prev.map(a => a.id === actionId ? { ...a, status: 'failed' as const, message: 'Cancellation failed' } : a))
    }
  }

  const handleApprovePlan = () => {
    setMode('manual')
    sendMessage('Go ahead with the plan.')
  }

  return (
    <>
      <button
        ref={fabRef}
        type="button"
        className="askai-fab"
        aria-label="Open AI assistant"
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        Ask AI
      </button>

      {open && (
        <div
          className="askai-overlay"
          role="dialog"
          aria-labelledby="askai-title"
          onClick={(e) => { if (e.target === e.currentTarget) { setOpen(false); fabRef.current?.focus() } }}
        >
          <div ref={drawerRef} className="askai-drawer">
            <div className="askai-header">
              <div>
                <h2 id="askai-title">AI Assistant</h2>
                <div className="askai-header-row">
                  <label htmlFor="askai-mode-select" className="askai-mode-label">Mode</label>
                  <select
                    id="askai-mode-select"
                    className="askai-mode-select"
                    value={mode}
                    onChange={e => setMode(e.target.value as Mode)}
                    disabled={loading}
                    aria-label="AI mode"
                  >
                    {availableModes.map(m => (
                      <option key={m} value={m}>{m.replace(/_/g, ' ')}</option>
                    ))}
                  </select>
                  {effectiveMode && (
                    <span className={`askai-mode-badge${effectiveMode === 'bypass' ? ' askai-mode-badge-warning' : ''}`}>
                      {effectiveMode.replace(/_/g, ' ')}
                    </span>
                  )}
                </div>
              </div>
              <button type="button" aria-label="Close" onClick={() => { setOpen(false); fabRef.current?.focus() }}>&#x2715;</button>
            </div>

            <div className="askai-messages" ref={drawerRef}>
              {messages.length === 0 && !loading && (
                <div className="askai-starters">
                  <p>Suggest a question to get started:</p>
                  <div className="askai-starter-buttons">
                    {STARTER_QUESTIONS.map(q => (
                      <button key={q} type="button" className="askai-starter" onClick={() => sendMessage(q)}>{q}</button>
                    ))}
                  </div>
                </div>
              )}

              {messages.map((msg, i) => (
                <div key={i} className={`askai-msg askai-msg-${msg.role}`}>
                  <div className="askai-msg-body">
                    {msg.role === 'assistant' ? parseContent(msg.content) : <p>{msg.content}</p>}
                  </div>
                  {msg.actions && msg.actions.map((a, _j) => (
                    <ActionCard
                      key={a.id}
                      action={a}
                      onConfirm={() => handleConfirmAction(a.id)}
                      onCancel={() => handleCancelAction(a.id)}
                    />
                  ))}
                  {msg.steps && msg.steps.length > 0 && (
                    <details className="askai-steps">
                      <summary>How I found this</summary>
                      <ol>
                        {msg.steps.map((s, j) => (
                          <li key={j}>
                            <strong>{s.tool}</strong>
                            {s.arguments != null && <code>{JSON.stringify(s.arguments, null, 2)}</code>}
                          </li>
                        ))}
                      </ol>
                    </details>
                  )}
                </div>
              ))}

              {planContent && (
                <div className="askai-plan-banner">
                  <p>Plan ready. Review the assistant's response above.</p>
                  <button type="button" className="askai-btn-primary" onClick={handleApprovePlan}>Approve plan and switch to Manual</button>
                </div>
              )}

              {actions.length > 0 && !loading && (
                <div className="askai-actions-list">
                  {actions.filter(a => a.status === 'pending' || a.status === 'expired').map(a => (
                    <ActionCard
                      key={a.id}
                      action={a}
                      onConfirm={() => handleConfirmAction(a.id)}
                      onCancel={() => handleCancelAction(a.id)}
                    />
                  ))}
                </div>
              )}

              {loading && (
                <div className="askai-msg askai-msg-assistant">
                  <div className="askai-thinking">Thinking...</div>
                </div>
              )}

              {error && (
                <div className="askai-error">
                  {error}
                  {isAdmin && <span> <a href="/settings?tab=ai">Configure AI in Settings</a></span>}
                </div>
              )}
            </div>

            <div className="askai-input-area">
              <textarea
                ref={textareaRef}
                value={input}
                onChange={e => setInput(e.target.value)}
                onKeyDown={handleKey}
                placeholder="Ask a question..."
                rows={2}
                disabled={loading}
              />
              <div className="askai-input-actions">
                <button type="button" className="askai-clear" onClick={clearChat} disabled={loading || messages.length === 0}>Clear</button>
                <button type="button" className="askai-send" onClick={() => sendMessage()} disabled={loading || !input.trim()}>Send</button>
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
