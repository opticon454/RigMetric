export default function TagChips({ tags }: { tags?: string[] }) {
  if (!tags || tags.length === 0) return null
  return (
    <div className="task-tags" aria-label="Capabilities">
      {tags.map(t => <span className="task-tag" key={t}>{t}</span>)}
    </div>
  )
}
