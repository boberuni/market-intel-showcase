import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import { COMPARE_MAX, useCompareList } from './compareList'

beforeEach(() => window.localStorage.clear())

describe('the compare list', () => {
  it('keeps each game in its slot, so removing one never recolours the others', () => {
    const { result } = renderHook(() => useCompareList())
    act(() => {
      result.current.add(11)
      result.current.add(22)
      result.current.add(33)
    })
    expect(result.current.slots.slice(0, 3)).toEqual([11, 22, 33])

    act(() => result.current.remove(22))
    expect(result.current.slots.indexOf(33)).toBe(2) // unchanged slot = unchanged colour
    expect(result.current.ids).toEqual([11, 33])

    act(() => result.current.add(44)) // takes the freed slot
    expect(result.current.slots.slice(0, 3)).toEqual([11, 44, 33])
  })

  it('holds at most eight games and ignores duplicates', () => {
    const { result } = renderHook(() => useCompareList())
    act(() => {
      for (let id = 1; id <= COMPARE_MAX + 3; id++) result.current.add(id)
      result.current.add(1)
    })
    expect(result.current.ids).toHaveLength(COMPARE_MAX)
    expect(result.current.full).toBe(true)
    act(() => result.current.clear())
    expect(result.current.ids).toEqual([])
  })

  it('survives a reload and ignores junk in storage', () => {
    window.localStorage.setItem('mi.compare', JSON.stringify([5, null, 'x', 9]))
    expect(renderHook(() => useCompareList()).result.current.ids).toEqual([5, 9])
    window.localStorage.setItem('mi.compare', 'not json')
    expect(renderHook(() => useCompareList()).result.current.ids).toEqual([])
  })
})
