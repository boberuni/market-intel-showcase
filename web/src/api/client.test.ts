import { describe, expect, it, vi } from 'vitest'

import { api, ApiError } from './client'

describe('the API client', () => {
  it("passes on the server's own explanation of an error", async () => {
    vi.stubGlobal('fetch', async () => Response.json({ detail: 'no game 9' }, { status: 404, statusText: 'Not Found' }))
    await expect(api.game(9)).rejects.toMatchObject({ status: 404, message: 'no game 9' })
  })

  it('says what to do when the API cannot be reached', async () => {
    vi.stubGlobal('fetch', async () => {
      throw new TypeError('Failed to fetch')
    })
    const error = await api.meta().catch((reason: unknown) => reason)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).message).toContain('mi serve')
  })

  it('builds search requests from its parameters', async () => {
    const fetchMock = vi.fn(async () => Response.json({ total: 0, items: [] }))
    vi.stubGlobal('fetch', fetchMock)
    await api.games({ q: 'taco & co', sort: 'growth', order: 'asc', offset: 50 })
    expect(fetchMock).toHaveBeenCalledWith('/api/games?q=taco+%26+co&sort=growth&order=asc&limit=50&offset=50', undefined)
  })

  it('sends watchlist changes as PUT and DELETE', async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }))
    vi.stubGlobal('fetch', fetchMock)
    await api.watch(404, 'worth a look')
    await api.unwatch(404)
    expect(fetchMock.mock.calls[0]).toEqual([
      '/api/watchlist/404',
      { method: 'PUT', headers: { 'content-type': 'application/json' }, body: '{"note":"worth a look"}' },
    ])
    expect(fetchMock.mock.calls[1]).toEqual(['/api/watchlist/404', { method: 'DELETE' }])
  })
})
