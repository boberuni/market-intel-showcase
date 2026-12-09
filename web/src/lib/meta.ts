import { createContext, useContext } from 'react'

import type { Meta } from '../api/types'

/** Facts about the database (demo or live, data time, categories), loaded once by the shell. */
export const MetaContext = createContext<Meta | undefined>(undefined)

export function useMeta(): Meta | undefined {
  return useContext(MetaContext)
}
