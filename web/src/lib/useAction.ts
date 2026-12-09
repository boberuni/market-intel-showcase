import { useCallback, useState } from 'react'

/**
 * Run something that changes data (accept a tag, save a note), then refresh.
 *
 * While it runs `busy` is true (buttons disable themselves, so a double click cannot send the
 * request twice). If the API refuses, its own message ends up in `error` for the page to show.
 */
export function useAction(onDone: () => void) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string>()

  const run = useCallback(
    async (action: () => Promise<unknown>): Promise<boolean> => {
      setBusy(true)
      setError(undefined)
      try {
        await action()
        onDone()
        return true
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : String(reason))
        return false
      } finally {
        setBusy(false)
      }
    },
    [onDone],
  )
  return { busy, error, run }
}
