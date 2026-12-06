import { describe, expect, it } from 'vitest'
import {
  DEFAULT_DOCUMENT_COLUMNS,
  DEFAULT_DOCUMENT_SORT,
  documentSortFromParams,
  documentSortParams,
  moveDocumentColumn,
  parseDocumentColumnOrder,
} from './documentColumns'

describe('document column order', () => {
  it('restores a saved order and appends columns introduced by an update', () => {
    expect(parseDocumentColumnOrder('["references","type"]')).toEqual([
      'references',
      'type',
      ...DEFAULT_DOCUMENT_COLUMNS.filter((column) => !['references', 'type'].includes(column)),
    ])
  })

  it('rejects malformed, duplicate and unknown values safely', () => {
    expect(parseDocumentColumnOrder('not-json')).toEqual(DEFAULT_DOCUMENT_COLUMNS)
    expect(parseDocumentColumnOrder('["device","device","unexpected"]')[0]).toBe('device')
    expect(parseDocumentColumnOrder('["device","device","unexpected"]')).toHaveLength(
      DEFAULT_DOCUMENT_COLUMNS.length,
    )
  })

  it('moves a source column immediately before its target', () => {
    expect(moveDocumentColumn(DEFAULT_DOCUMENT_COLUMNS, 'device', 'document_time')[0]).toBe(
      'device',
    )
  })

  it('starts with oldest acquisitions and alternates each selected column', () => {
    const period = new URLSearchParams('period=custom&from=2026-08-12T22%3A00%3A00Z&to=2026-08-31T22%3A00%3A00Z&offset=50&limit=25')
    expect(documentSortFromParams(period)).toEqual(DEFAULT_DOCUMENT_SORT)
    const descending = documentSortParams(period, 'captured_at')
    expect(documentSortFromParams(descending)).toEqual({ column: 'captured_at', direction: 'desc' })
    expect(descending.get('offset')).toBe('0')
    expect(descending.get('from')).toBe(period.get('from'))
    expect(descending.get('to')).toBe(period.get('to'))
    expect(descending.get('limit')).toBe('25')
    const byTotal = documentSortParams(descending, 'total')
    expect(documentSortFromParams(byTotal)).toEqual({ column: 'total', direction: 'asc' })
    expect(documentSortFromParams(documentSortParams(byTotal, 'total'))).toEqual({ column: 'total', direction: 'desc' })
  })

  it('accepts every displayed column and ignores malformed saved sort values', () => {
    for (const column of DEFAULT_DOCUMENT_COLUMNS) {
      expect(documentSortFromParams(documentSortParams(new URLSearchParams(), column)).column).toBe(column)
    }
    expect(documentSortFromParams(new URLSearchParams('sort_by=unknown&sort_dir=desc'))).toEqual(DEFAULT_DOCUMENT_SORT)
    expect(documentSortFromParams(new URLSearchParams('sort_by=type&sort_dir=garbage'))).toEqual({ column: 'type', direction: 'asc' })
  })
})
