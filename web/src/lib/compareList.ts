import { useCallback, useSyncExternalStore } from 'react'

/**
 * The games picked for the Compare page, kept in the browser's local storage so the list
 * survives moving between pages.
 *
 * There are 8 slots because the chart has 8 distinguishable colours. A game keeps its slot
 * (and so its colour) until it is removed: removing one game never repaints the others.
 */
const KEY = 'mi.compare'
export const COMPARE_MAX = 8

type Slots = (number | null)[]

const EMPTY: Slots = Array.from({ length: COMPARE_MAX }, () => null)
const listeners = new Set<() => void>()
let cache: { raw: string | null; slots: Slots } = { raw: null, slots: EMPTY }

function read(): Slots {
  let raw: string | null = null
  try {
    raw = window.localStorage.getItem(KEY)
  } catch {
    // storage unavailable (private mode): the list simply does not persist
  }
  if (raw !== cache.raw) {
    let slots = EMPTY
    try {
      const parsed: unknown = JSON.parse(raw ?? '[]')
      if (Array.isArray(parsed)) {
        slots = EMPTY.map((_, i) => (Number.isInteger(parsed[i]) ? (parsed[i] as number) : null))
      }
    } catch {
      slots = EMPTY
    }
    cache = { raw, slots }
  }
  return cache.slots
}

function write(slots: Slots): void {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(slots))
  } catch {
    // ignore: see read()
  }
  listeners.forEach((notify) => notify())
}

function subscribe(notify: () => void): () => void {
  listeners.add(notify)
  window.addEventListener('storage', notify)
  return () => {
    listeners.delete(notify)
    window.removeEventListener('storage', notify)
  }
}

export function useCompareList() {
  const slots = useSyncExternalStore(subscribe, read)
  const ids = slots.filter((id): id is number => id !== null)
  const add = useCallback((id: number) => {
    const current = read()
    const free = current.indexOf(null)
    if (current.includes(id) || free === -1) return
    write(current.map((value, i) => (i === free ? id : value)))
  }, [])
  const remove = useCallback((id: number) => write(read().map((value) => (value === id ? null : value))), [])
  const clear = useCallback(() => write(EMPTY), [])
  return { slots, ids, add, remove, clear, has: (id: number) => ids.includes(id), full: ids.length >= COMPARE_MAX }
}
