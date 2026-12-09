import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { Explanation } from './Explanation'
import { Sparkline } from './Sparkline'
import { ConfidenceBadge, FlagTags } from './ui'

describe('Sparkline', () => {
  it('breaks the line at a missing day instead of drawing through it or down to zero', () => {
    const { container } = render(<Sparkline values={[10, 12, null, 14, 15]} />)
    expect(container.querySelectorAll('polyline')).toHaveLength(2)
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('1 day(s) with no reading')
  })

  it('draws a lone reading as a dot and says so when there is nothing to draw', () => {
    const { container, rerender } = render(<Sparkline values={[null, 7, null]} />)
    expect(container.querySelectorAll('circle')).toHaveLength(1)
    rerender(<Sparkline values={[null, null]} />)
    expect(screen.getByText('no data')).toBeInTheDocument()
  })

  it('draws a level game as a level line, not as noise blown up to full height', () => {
    const { container } = render(<Sparkline values={[1000, 1010, 995, 1005]} height={28} />)
    const ys = (container.querySelector('polyline')?.getAttribute('points') ?? '').split(' ').map((p) => Number(p.split(',')[1]))
    expect(Math.max(...ys) - Math.min(...ys)).toBeLessThan(3)
  })
})

describe('Explanation', () => {
  it('shows each sentence with its evidence level, and treats the text as text', () => {
    render(
      <Explanation
        lines={[
          { text: 'Averaged 5,531 players.', evidence: 'derived' },
          { text: 'Name with <img src=x onerror=alert(1)> in it.', evidence: 'hypothesis' },
        ]}
      />,
    )
    expect(screen.getByText('derived')).toBeInTheDocument()
    expect(screen.getByText('hypothesis')).toBeInTheDocument()
    expect(screen.getByText('Name with <img src=x onerror=alert(1)> in it.')).toBeInTheDocument()
    expect(document.querySelector('img')).toBeNull() // nothing was interpreted as HTML
  })
})

describe('badges and flags', () => {
  it('names the confidence level in words, and shows a dash when there is none', () => {
    const { rerender } = render(<ConfidenceBadge level="medium" />)
    expect(screen.getByText('medium')).toBeInTheDocument()
    rerender(<ConfidenceBadge level={null} />)
    expect(screen.getByText('–')).toBeInTheDocument()
  })

  it('puts the method flags into plain words', () => {
    render(<FlagTags labels={['update_bump', 'lower_resolution', 'new']} />)
    expect(screen.getByText('update bump')).toBeInTheDocument()
    expect(screen.getByText('daily data')).toBeInTheDocument()
    expect(screen.queryByText('new')).toBeNull()
  })
})
