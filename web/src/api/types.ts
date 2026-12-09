/**
 * Names for the API's answer shapes.
 *
 * `schema.d.ts` is generated from the API's OpenAPI document (`npm run gen:api`), so these
 * types cannot drift from what the server sends: a Python test fails if `web/openapi.json` no
 * longer matches the API.
 */
import type { components } from './schema'

type S = components['schemas']

export type Evidence = S['ExplanationLine']['evidence']
export type ExplanationLine = S['ExplanationLine']
export type GameRef = S['GameRef']
export type Meta = S['Meta']
export type ScoreRun = S['ScoreRun']
export type CategorySummary = S['CategorySummary']
export type Category = S['Category']
export type Member = S['Member']
export type IndexPoint = S['IndexPoint']
export type Overview = S['Overview']
export type Series = S['Series']
export type GameDetail = S['GameDetail']
export type GameRow = S['GameRow']
export type CountTrust = S['CountTrust']
export type CountMark = NonNullable<CountTrust['mark']> | null
export type GamesPage = S['GamesPage']
export type Compare = S['Compare']
export type CompareGame = S['CompareGame']
export type WatchItem = S['WatchItem']
export type Health = S['Health']
export type Confidence = Member['confidence']

// Phase 3: gameplay
export type Taxonomy = S['Taxonomy']
export type GameTag = S['GameTag']
export type TagDemand = S['TagDemand']
export type TagDetail = S['TagDetail']
export type TagProposal = S['TagProposal']
export type PlayNote = S['PlayNote']
export type Prediction = S['Prediction']
export type Journal = S['Journal']
export type TagDecision = 'accepted' | 'rejected' | null
export type Expect = Prediction['expect']

// Phase 4: ideas
export type Idea = S['Idea']
export type IdeaDetail = S['IdeaDetail']
export type IdeaEvidence = S['IdeaEvidence']
export type IdeaGame = S['IdeaGame']
export type IdeaReport = S['IdeaReport']
export type Verdict = NonNullable<IdeaReport['verdict']>
