/**
 * The only place that talks to the API.
 *
 * Every call goes to the same origin (`/api/...`): in production `mi serve` serves both the
 * page and the API, and in development Vite passes `/api` on to it (see vite.config.ts).
 */
import type {
  Category,
  Compare,
  CountMark,
  GameDetail,
  GamesPage,
  Health,
  Idea,
  IdeaDetail,
  Journal,
  Meta,
  Overview,
  Series,
  TagDecision,
  TagDemand,
  TagDetail,
  TagProposal,
  Taxonomy,
  Verdict,
  WatchItem,
} from './types'

export class ApiError extends Error {
  status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, init)
  } catch {
    throw new ApiError(0, 'Cannot reach the API. Is `mi serve` running?')
  }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`
    try {
      const body: unknown = await response.json()
      if (body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string') {
        detail = body.detail
      }
    } catch {
      // not JSON: keep the status line
    }
    throw new ApiError(response.status, detail)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export type GameSort = 'players' | 'growth' | 'trend' | 'momentum' | 'name'

export const api = {
  meta: () => request<Meta>('/api/meta'),
  overview: () => request<Overview>('/api/overview'),
  category: (key: string, limit = 200) =>
    request<Category>(`/api/categories/${encodeURIComponent(key)}?limit=${limit}`),
  games: (params: { q?: string; sort?: GameSort; order?: 'asc' | 'desc'; limit?: number; offset?: number }) => {
    const query = new URLSearchParams()
    if (params.q) query.set('q', params.q)
    if (params.sort) query.set('sort', params.sort)
    if (params.order) query.set('order', params.order)
    query.set('limit', String(params.limit ?? 50))
    query.set('offset', String(params.offset ?? 0))
    return request<GamesPage>(`/api/games?${query}`)
  },
  game: (id: number) => request<GameDetail>(`/api/games/${id}`),
  series: (id: number, resolution: 'hour' | 'day', days: number) =>
    request<Series>(`/api/games/${id}/series?resolution=${resolution}&days=${days}`),
  compare: (ids: number[], days: number) =>
    request<Compare>(`/api/compare?ids=${ids.join(',')}&days=${days}`),
  watchlist: () => request<WatchItem[]>('/api/watchlist'),
  watch: (id: number, note: string | null) =>
    request<void>(`/api/watchlist/${id}`, json('PUT', { note })),
  unwatch: (id: number) => request<void>(`/api/watchlist/${id}`, { method: 'DELETE' }),
  /** Say whether you trust a game's player count (null withdraws the mark). */
  markCount: (id: number, mark: CountMark, note: string) =>
    request<void>(`/api/games/${id}/count-mark`, json('PUT', { mark, note })),
  health: () => request<Health>('/api/health'),

  // Phase 3: gameplay tags, play notes, the journal
  taxonomy: () => request<Taxonomy>('/api/taxonomy'),
  tags: () => request<TagDemand[]>('/api/tags'),
  tag: (term: string) => request<TagDetail>(`/api/tags/${encodeURIComponent(term)}`),
  tagProposals: () => request<TagProposal[]>('/api/tag-proposals'),
  decideTag: (gameId: number, term: string, decision: TagDecision) =>
    request<void>(`/api/games/${gameId}/tags/${encodeURIComponent(term)}`, json('PUT', { decision })),
  addNote: (gameId: number, body: { notes: string; minutes: number | null; rating: number | null; tags: string[] }) =>
    request<{ id: number }>(`/api/games/${gameId}/notes`, json('POST', body)),
  deleteNote: (sessionId: number) => request<void>(`/api/notes/${sessionId}`, { method: 'DELETE' }),
  journal: () => request<Journal>('/api/journal'),
  predict: (body: { game_id: number; expect: 'grow' | 'hold' | 'fall'; horizon_days: number; reasoning: string }) =>
    request<{ id: number }>('/api/journal', json('POST', body)),
  setLesson: (predictionId: number, lesson: string | null) =>
    request<void>(`/api/journal/${predictionId}/lesson`, json('PUT', { lesson })),

  // Phase 4: ideas and the evidence around them
  ideas: () => request<Idea[]>('/api/ideas'),
  idea: (id: number) => request<IdeaDetail>(`/api/ideas/${id}`),
  createIdea: (body: IdeaBody) => request<{ id: number }>('/api/ideas', json('POST', body)),
  updateIdea: (id: number, body: IdeaBody) => request<void>(`/api/ideas/${id}`, json('PUT', body)),
  deleteIdea: (id: number) => request<void>(`/api/ideas/${id}`, { method: 'DELETE' }),
  setIdeaReference: (id: number, gameId: number, note: string | null) =>
    request<void>(`/api/ideas/${id}/references/${gameId}`, json('PUT', { note })),
  removeIdeaReference: (id: number, gameId: number) =>
    request<void>(`/api/ideas/${id}/references/${gameId}`, { method: 'DELETE' }),
  saveIdeaReport: (id: number, body: { verdict: Verdict | null; reasoning: string | null }) =>
    request<{ id: number }>(`/api/ideas/${id}/reports`, json('POST', body)),
}

export interface IdeaBody {
  title: string
  pitch: string
  notes: string | null
  tags: string[]
}

function json(method: 'PUT' | 'POST', body: unknown): RequestInit {
  return { method, headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }
}

/** Download links (plain <a href>, so the browser saves the file). */
export const exportUrl = {
  categoryCsv: (key: string) => `/api/export/categories/${key}.csv`,
  categoryMarkdown: (key: string) => `/api/export/categories/${key}.md`,
  gameCsv: (id: number, resolution: 'hour' | 'day', days: number) =>
    `/api/export/games/${id}.csv?resolution=${resolution}&days=${days}`,
  /** Today's evidence for an idea, or (with a report id) exactly what one saved report held. */
  ideaMarkdown: (id: number, reportId?: number) =>
    `/api/export/ideas/${id}.md${reportId == null ? '' : `?report_id=${reportId}`}`,
}
