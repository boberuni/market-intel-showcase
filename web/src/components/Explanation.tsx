import type { ExplanationLine } from '../api/types'
import { EvidenceChip } from './ui'

/**
 * Why a game is listed: the sentences the scoring run stored, each next to its evidence level.
 * The text comes from the API as plain text and is rendered as text (never as HTML).
 */
export function Explanation({ lines, size = 'body' }: { lines: ExplanationLine[]; size?: 'body' | 'small' }) {
  return (
    <ul className="flex flex-col gap-2.5">
      {lines.map((line, i) => (
        <li key={i} className="flex gap-2.5">
          <span className="w-[84px] shrink-0">
            <EvidenceChip level={line.evidence} />
          </span>
          <span className={`${size === 'body' ? 't-body' : 't-small'} text-ink-2`}>{line.text}</span>
        </li>
      ))}
    </ul>
  )
}
