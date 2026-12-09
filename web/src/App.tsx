/**
 * The page map. Each address shows one page inside the shared frame (sidebar and banner).
 * The API serves this same app for every non-API address, so links and reloads both work.
 */
import { BrowserRouter, Link, Route, Routes } from 'react-router'

import { Shell } from './components/Shell'
import { Empty, PageHeader } from './components/ui'
import { CategoriesIndex, CategoryPage } from './pages/CategoryPage'
import { ComparePage } from './pages/ComparePage'
import { GamePage } from './pages/GamePage'
import { HealthPage } from './pages/HealthPage'
import { IdeaPage, IdeasPage } from './pages/IdeasPage'
import { JournalPage } from './pages/JournalPage'
import { Overview } from './pages/Overview'
import { SearchPage } from './pages/SearchPage'
import { TagPage, TagsPage } from './pages/TagsPage'
import { WatchlistPage } from './pages/WatchlistPage'

function NotFound() {
  return (
    <>
      <PageHeader title="Page not found" />
      <Empty>
        There is nothing at this address. <Link to="/" className="font-medium text-accent hover:underline">Go to the overview</Link>
      </Empty>
    </>
  )
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<Overview />} />
        <Route path="categories" element={<CategoriesIndex />} />
        <Route path="categories/:key" element={<CategoryPage />} />
        <Route path="games/:id" element={<GamePage />} />
        <Route path="tags" element={<TagsPage />} />
        <Route path="tags/:term" element={<TagPage />} />
        <Route path="journal" element={<JournalPage />} />
        <Route path="ideas" element={<IdeasPage />} />
        <Route path="ideas/:id" element={<IdeaPage />} />
        <Route path="search" element={<SearchPage />} />
        <Route path="compare" element={<ComparePage />} />
        <Route path="watchlist" element={<WatchlistPage />} />
        <Route path="health" element={<HealthPage />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  )
}
