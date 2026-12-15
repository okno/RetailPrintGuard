import { apiPeriodParams } from './period'

export type AlertListView = 'operational' | 'archive' | 'all'
export const DEFAULT_ALERT_VIEW: AlertListView = 'operational'

export const ALERT_COLUMNS = {
  occurred_at: 'Data transazione',
  opened_at: 'Apertura alert',
  rule_code: 'Regola',
  severity: 'Severità',
  score: 'Punteggio',
  description: 'Descrizione',
  status: 'Stato',
  confidence: 'Confidenza',
} as const

export type AlertColumn = keyof typeof ALERT_COLUMNS
type AlertSort = { column: AlertColumn; direction: 'asc' | 'desc' }
const DEFAULT_SORT: AlertSort = { column: 'opened_at', direction: 'desc' }

export const ALERT_STATUS_LABELS: Record<string, string> = {
  OPEN: 'Aperto', UNDER_REVIEW: 'In verifica', CONFIRMED: 'Confermato',
  FALSE_POSITIVE: 'Falso positivo', JUSTIFIED: 'Giustificato', CLOSED: 'Chiuso',
}
export const ALERT_SEVERITY_LABELS: Record<string, string> = {
  LOW: 'Bassa', MEDIUM: 'Media', HIGH: 'Alta', CRITICAL: 'Critica',
}
export function alertStatuses(view: string) {
  if (view === 'operational') return ['OPEN', 'UNDER_REVIEW', 'CONFIRMED']
  if (view === 'archive') return ['FALSE_POSITIVE', 'JUSTIFIED', 'CLOSED']
  return Object.keys(ALERT_STATUS_LABELS)
}

export function alertSortFromParams(params: URLSearchParams): AlertSort {
  const column = params.get('sort_by')
  if (!column || !Object.hasOwn(ALERT_COLUMNS, column)) return DEFAULT_SORT
  return { column: column as AlertColumn, direction: params.get('sort_dir') === 'asc' ? 'asc' : 'desc' }
}

export function alertSortParams(params: URLSearchParams, column: AlertColumn) {
  const current = alertSortFromParams(params)
  const next = new URLSearchParams(params)
  next.set('sort_by', column)
  next.set('sort_dir', current.column === column && current.direction === 'asc' ? 'desc' : 'asc')
  next.set('offset', '0')
  return next
}

export function alertApiSearchParams(source: URLSearchParams, limit: number, offset: number) {
  const result = apiPeriodParams(source, 'all')
  if (!result.has('view')) result.set('view', DEFAULT_ALERT_VIEW)
  const sort = alertSortFromParams(source)
  result.set('sort_by', sort.column)
  result.set('sort_dir', sort.direction)
  result.set('limit', String(limit))
  result.set('offset', String(offset))
  return result
}
