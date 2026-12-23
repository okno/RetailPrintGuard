import { apiPeriodParams } from './period'
import { documentDetailPath, transactionDetailPath } from './routes'
import type { SearchHit } from './types'

export const settlementLabels = {
  ROOM_CHARGE: 'Addebito in camera',
  CASH: 'Contanti',
  CARD: 'Carta / bancomat',
}

export interface EvidenceHit extends SearchHit {
  document_type?: string | null
  table_code?: string | null
  room_number?: string | null
  document_code?: string | null
  settlement?: keyof typeof settlementLabels | 'MIXED' | null
  cash_amount?: string | null
  card_amount?: string | null
  gross_total?: string | null
  issued_at?: string | null
  captured_at?: string | null
  transaction_id?: string | null
  match_kind?: 'direct' | 'related' | null
  association_source?: string | null
}

const references = ['table_code', 'room_number', 'document_code', 'settlement'] as const

export function searchRequest(source: URLSearchParams) {
  const period = apiPeriodParams(source)
  const query = new URLSearchParams()
  for (const key of ['q', ...references, 'from', 'to']) {
    const value = period.get(key)?.trim()
    if (value) query.set(key, value)
  }
  const structured = references.some((key) => query.has(key))
  const hasCriteria = structured || query.has('q') || query.has('from') || query.has('to')
  const shortText = query.get('q')?.length === 1
  const from = query.get('from')
  const to = query.get('to')
  const invalidRange = !!(from && to && Date.parse(from) >= Date.parse(to))
  query.set('time_basis', source.get('time_basis') === 'issued' ? 'issued' : 'captured')
  query.set('associated', String(source.get('associated') !== 'false'))
  if (source.get('include_technical') === 'true') query.set('include_technical', 'true')
  const size = Number(source.get('limit'))
  const limit = [25, 50, 100].includes(size) ? size : 25
  const start = Number(source.get('offset'))
  const offset = Number.isSafeInteger(start) && start >= 0 ? Math.floor(start / limit) * limit : 0
  query.set('limit', String(limit))
  query.set('offset', String(offset))
  return {
    query, structured, offset, limit, shortText, invalidRange,
    enabled: hasCriteria && !shortText && !invalidRange,
  }
}

export function changeSearchFilter(source: URLSearchParams, name: string, value: string) {
  const next = new URLSearchParams(source)
  if (value) next.set(name, value)
  else next.delete(name)
  next.set('offset', '0')
  return next
}

export function relatedSearchPath(
  source: URLSearchParams, name: 'table_code' | 'room_number', value: string,
) {
  const next = new URLSearchParams()
  for (const key of ['period', 'from', 'to', 'time_basis', 'include_technical', 'limit']) {
    const setting = source.get(key)
    if (setting) next.set(key, setting)
  }
  next.set(name, value)
  next.set('associated', 'true')
  return `/ricerca?${next.toString()}`
}

export function searchHitPath(hit: EvidenceHit) {
  const kind = hit.entity_type.toUpperCase()
  if (kind === 'DOCUMENT') return documentDetailPath(hit.entity_id)
  if (kind === 'TRANSACTION') return transactionDetailPath(hit.entity_id)
  if (kind === 'ORDER') return `/transazioni?order_code=${encodeURIComponent(hit.title)}`
  if (kind === 'DEVICE') return '/dispositivi'
  return undefined
}
