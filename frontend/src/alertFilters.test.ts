import { describe, expect, it } from 'vitest'
import { alertApiSearchParams, alertSortParams, alertStatuses } from './alertFilters'

describe('alert workbench filters', () => {
  it('shows only operational alerts by default', () => {
    const result = alertApiSearchParams(new URLSearchParams(), 25, 0)
    expect(result.get('view')).toBe('operational')
    expect(result.get('limit')).toBe('25')
    expect(result.get('offset')).toBe('0')
  })

  it('preserves an explicit archive or all-evidence view', () => {
    expect(
      alertApiSearchParams(new URLSearchParams('view=archive'), 50, 100).get('view'),
    ).toBe('archive')
    expect(
      alertApiSearchParams(new URLSearchParams('view=all'), 50, 100).get('view'),
    ).toBe('all')
  })

  it('keeps the transaction period and filters when reversing severity on page two', () => {
    const saved = new URLSearchParams({
      period: 'custom', from: '2026-03-28T23:00:00Z', to: '2026-03-29T22:00:00Z',
      view: 'archive', rule: 'TEST_RULE', operator_code: 'TEST', device_id: 'TEST_POS', offset: '25',
    })
    const ascending = alertSortParams(saved, 'severity')
    const descending = alertSortParams(ascending, 'severity')
    expect(ascending.get('sort_dir')).toBe('asc')
    expect(descending.get('sort_dir')).toBe('desc')
    expect(descending.get('offset')).toBe('0')
    const request = alertApiSearchParams(descending, 25, 0)
    for (const key of ['view', 'from', 'to', 'rule', 'operator_code', 'device_id']) {
      expect(request.get(key)).toBe(saved.get(key))
    }
    expect(request.has('period')).toBe(false)
    expect(request.get('sort_by')).toBe('severity')
    expect(request.get('sort_dir')).toBe('desc')
  })

  it('limits statuses to those the selected view includes', () => {
    expect(alertStatuses('operational')).toEqual(['OPEN', 'UNDER_REVIEW', 'CONFIRMED'])
    expect(alertStatuses('archive')).toEqual(['FALSE_POSITIVE', 'JUSTIFIED', 'CLOSED'])
    expect(alertStatuses('all')).toHaveLength(6)
  })
})
