/**
 * The frame every page sits in: the sidebar, the demo banner and the page area.
 * It loads `/api/meta` once and shares it with the pages (see lib/meta.ts).
 */
import { NavLink, Outlet } from 'react-router'

import { api } from '../api/client'
import type { Meta } from '../api/types'
import { useCompareList } from '../lib/compareList'
import { fmtDateTime } from '../lib/format'
import { MetaContext } from '../lib/meta'
import { useApi } from '../lib/useApi'
import { ErrorBox, Tag } from './ui'

function navClass({ isActive }: { isActive: boolean }): string {
  return `t-body flex items-center gap-2.5 rounded-lg px-3 py-2 font-medium ${
    isActive ? 'bg-sidebar-active text-on-dark' : 'text-on-dark-muted hover:text-on-dark'
  }`
}

function Marker() {
  return <span className="size-1.5 rounded-sm bg-current" aria-hidden="true" />
}

function Sidebar({ meta }: { meta: Meta | undefined }) {
  const compare = useCompareList()
  return (
    <aside className="sticky top-0 flex h-screen w-[232px] shrink-0 flex-col gap-1 overflow-y-auto bg-sidebar px-4 py-5">
      <div className="px-3 pt-1 pb-5">
        <p className="t-h2 text-on-dark">Market Intel</p>
        <p className="t-small text-on-dark-muted">Roblox market research</p>
      </div>
      <nav aria-label="Main" className="flex flex-col gap-1">
        <NavLink to="/" end className={navClass}>
          <Marker /> Overview
        </NavLink>
        <NavLink to="/categories" className={navClass}>
          <Marker /> Categories
        </NavLink>
        {meta ? (
          <div className="mb-1 flex flex-col">
            {meta.categories.map((category) => (
              <NavLink
                key={category.key}
                to={`/categories/${category.key}`}
                className={({ isActive }) =>
                  `t-small flex justify-between rounded-md py-1 pr-3 pl-8 ${
                    isActive ? 'text-on-dark' : 'text-on-dark-muted hover:text-on-dark'
                  }`
                }
              >
                <span>{category.title}</span>
                <span className="tabular-nums">{category.listed}</span>
              </NavLink>
            ))}
          </div>
        ) : null}
        <NavLink to="/tags" className={navClass}>
          <Marker /> Tags
        </NavLink>
        <NavLink to="/search" className={navClass}>
          <Marker /> Search
        </NavLink>
        <NavLink to="/compare" className={navClass}>
          <Marker /> Compare
          {compare.ids.length ? <span className="t-small ml-auto tabular-nums">{compare.ids.length}</span> : null}
        </NavLink>
        <NavLink to="/watchlist" className={navClass}>
          <Marker /> Watchlist
        </NavLink>
        <NavLink to="/journal" className={navClass}>
          <Marker /> Journal
        </NavLink>
        <NavLink to="/ideas" className={navClass}>
          <Marker /> Ideas
        </NavLink>
        <NavLink to="/health" className={navClass}>
          <Marker /> Health
        </NavLink>
      </nav>
      <div className="mt-auto px-3 pt-6">
        <p className="t-label text-on-dark-muted">Method {meta?.score_run?.method_version ?? 'not run yet'}</p>
        <p className="t-small text-on-dark-muted">Scores are hypotheses</p>
      </div>
    </aside>
  )
}

/** Always visible while the data is synthetic, so a demo number is never mistaken for a real one. */
function DataBanner({ meta }: { meta: Meta }) {
  if (meta.is_demo) {
    return (
      <div className="flex items-center gap-3 bg-warn-subtle px-8 py-2.5" role="note">
        <Tag tone="warn">DEMO</Tag>
        <p className="t-body flex-1 font-medium text-warn">{meta.attribution}</p>
        <p className="t-small text-warn">Data as of {fmtDateTime(meta.data_as_of)}</p>
      </div>
    )
  }
  return (
    <div className="flex items-center gap-3 border-b border-line bg-surface px-8 py-2.5" role="note">
      <p className="t-small flex-1 text-ink-2">{meta.attribution}</p>
      <p className="t-small text-ink-3">Data as of {fmtDateTime(meta.data_as_of)}</p>
    </div>
  )
}

export function Shell() {
  const meta = useApi(() => api.meta(), [])
  return (
    <MetaContext.Provider value={meta.data}>
      <div className="flex min-h-screen">
        <Sidebar meta={meta.data} />
        <div className="flex min-w-0 flex-1 flex-col">
          {meta.data ? <DataBanner meta={meta.data} /> : null}
          <main className="flex flex-col gap-6 px-8 py-7">
            {meta.error ? <ErrorBox error={meta.error} onRetry={meta.reload} /> : <Outlet />}
          </main>
        </div>
      </div>
    </MetaContext.Provider>
  )
}
