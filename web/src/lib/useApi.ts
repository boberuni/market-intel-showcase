import { useCallback, useEffect, useState } from 'react'

export interface ApiState<T> {
  data: T | undefined
  error: Error | undefined
  /** True while a request is in flight (also during a reload, when `data` is still the old answer). */
  loading: boolean
  reload: () => void
}

/**
 * Load something from the API, and load it again when `deps` change.
 *
 * - `deps` must be plain values (numbers, strings): together they name the request.
 * - While a new request is in flight the previous answer stays on screen (no flash, no jump).
 * - If the inputs change twice quickly, the answer to the older request is ignored.
 */
export function useApi<T>(load: () => Promise<T>, deps: readonly unknown[]): ApiState<T> {
  const [tick, setTick] = useState(0)
  const key = JSON.stringify([deps, tick])
  const [settled, setSettled] = useState<{ key: string; data?: T; error?: Error }>({ key: '' })

  useEffect(() => {
    let current = true
    load().then(
      (data) => {
        if (current) setSettled({ key, data })
      },
      (reason: unknown) => {
        const error = reason instanceof Error ? reason : new Error(String(reason))
        if (current) setSettled((previous) => ({ key, data: previous.data, error }))
      },
    )
    return () => {
      current = false // a newer request has started, or the page was left
    }
    // `load` is a new function on every render; `key` is what actually identifies the request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])

  const reload = useCallback(() => setTick((n) => n + 1), [])
  return { data: settled.data, error: settled.error, loading: settled.key !== key, reload }
}
