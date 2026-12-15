import { describe, expect, it } from 'vitest'
import { apiPeriodParams, presetPeriod, romeCalendarDays, romeCalendarRange, romeInputFromUtc, utcFromRomeInput } from './period'

describe('period filters in Europe/Rome', () => {
  it('builds half-open UTC days with the seasonal Rome offset', () => {
    expect(presetPeriod('today', new Date('2026-01-15T12:00:00Z'))).toEqual({
      from: '2026-01-14T23:00:00.000Z',
      to: '2026-01-15T23:00:00.000Z',
    })
    expect(presetPeriod('today', new Date('2026-08-15T12:00:00Z'))).toEqual({
      from: '2026-08-14T22:00:00.000Z',
      to: '2026-08-15T22:00:00.000Z',
    })
  })

  it('converts custom Rome values without depending on the browser timezone', () => {
    expect(utcFromRomeInput('2026-08-15T12:30')).toBe('2026-08-15T10:30:00.000Z')
    expect(romeInputFromUtc('2026-08-15T10:30:00.000Z')).toBe('2026-08-15T12:30')
  })

  it('removes UI-only state and applies the requested default preset', () => {
    const params = new URLSearchParams('q=tavolo&period=today')
    const result = apiPeriodParams(params, 'today')
    expect(result.get('period')).toBeNull()
    expect(result.get('q')).toBe('tavolo')
    expect(result.get('from')).toMatch(/Z$/)
    expect(result.get('to')).toMatch(/Z$/)
  })

  it('sends no date bounds for an explicit all-history dashboard selection', () => {
    const result = apiPeriodParams(new URLSearchParams('period=all'), 'week')
    expect(result.has('from')).toBe(false)
    expect(result.has('to')).toBe(false)
  })

  it.each([
    ['2026-03-29', '2026-03-28T23:00:00.000Z', '2026-03-29T22:00:00.000Z'],
    ['2026-10-25', '2026-10-24T22:00:00.000Z', '2026-10-25T23:00:00.000Z'],
  ])('includes precisely the entire Italian day on %s', (day, from, to) => {
    expect(romeCalendarRange(day, day)).toEqual({ from, to })
    expect(romeCalendarDays(from, to)).toEqual({ firstDay: day, lastDay: day })
  })

  it('includes the last day of the selected month and rejects invalid intervals', () => {
    expect(romeCalendarRange('2026-08-13', '2026-08-31')).toEqual({
      from: '2026-08-12T22:00:00.000Z', to: '2026-08-31T22:00:00.000Z',
    })
    expect(romeCalendarRange('2026-02-29', '2026-03-01')).toBeUndefined()
    expect(romeCalendarRange('2026-12-16', '2026-12-15')).toBeUndefined()
    expect(romeCalendarRange('', '2026-12-15')).toBeUndefined()
    expect(romeCalendarDays(null, '2026-08-31T13:45:00Z')).toEqual({ firstDay: '', lastDay: '2026-08-31' })
  })
})
