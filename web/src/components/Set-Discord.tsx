import { useEffect, useState } from 'react'
import { api } from '../api'
import { useCan } from '../auth'

const events = ['queued', 'started', 'done', 'failed', 'cancelled', 'missed', 'interrupted', 'skipped']

export function Set_Destination({ global = false }: { global?: boolean }) {
  const [settings, Set_Settings] = useState<any>({ enabled: false, events: {}, user_id: '' })
  const [webhook, Set_Webhook] = useState('')
  const [clear, Set_Clear] = useState(false)
  const [message, Set_Message] = useState('')
  const url = `/api/settings/discord${global ? '?global_config=true' : ''}`
  useEffect(() => { api(url).then(Set_Settings).catch(e => Set_Message(e.message)) }, [url])
  return <form className="panel" onSubmit={async e => {
    e.preventDefault()
    try { await api(url, { method: 'PUT', json: { ...settings, webhook, clear_webhook: clear } }); Set_Webhook(''); Set_Clear(false); Set_Message('Saved.'); Set_Settings(await api(url)) }
    catch (e: any) { Set_Message(e.message) }
  }}>
    <h2>{global ? 'Global Discord defaults' : 'My Discord notifications'}</h2>
    <p>{global ? 'Master switch for all Discord delivery. A webhook selects its Discord server and channel. Notifications are off until enabled.' : 'These settings apply to runs you create. Your webhook selects your server and channel. Leave event boxes unchanged to use the global defaults.'}</p>
    <label><input type="checkbox" checked={settings.enabled ?? false} onChange={e => Set_Settings({ ...settings, enabled: e.target.checked })} />{global ? 'Enable Discord delivery' : 'Enable my notifications by default'}</label>
    <label>Discord channel webhook<input type="password" autoComplete="new-password" value={webhook} placeholder={settings.webhook_present ? 'Saved. Leave blank to keep.' : 'https://discord.com/api/webhooks/...'} onChange={e => Set_Webhook(e.target.value)} /></label>
    <label><input type="checkbox" checked={clear} onChange={e => Set_Clear(e.target.checked)} />Remove saved webhook</label>
    <label>Discord user ID to mention (optional)<input value={settings.user_id ?? ''} onChange={e => Set_Settings({ ...settings, user_id: e.target.value })} /></label>
    {events.map(event => <label key={event}>{event}<select value={settings.events?.[event] === undefined ? 'default' : String(settings.events[event])} onChange={e => {
      const next = { ...settings.events }
      if (e.target.value === 'default') delete next[event]
      else next[event] = e.target.value === 'true'
      Set_Settings({ ...settings, events: next })
    }}><option value="default">{global ? 'Disabled' : 'Global default'}</option><option value="true">Enabled</option><option value="false">Disabled</option></select></label>)}
    <button type="submit">Save Discord settings</button><p role="status">{message}</p>
  </form>
}

export default function Set_Discord() {
  const admin = useCan('admin')
  const operator = useCan('operator')
  return <>{admin && <Set_Destination global />}{operator && <Set_Destination />}</>
}
