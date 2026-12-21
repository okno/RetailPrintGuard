import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearSession, login, scopedQueryKey } from './api/client'
import { fetchBeepers, patternDuration, patternFields, saveBeeper, testBeeper, validField } from './beepers'
import { DevicesPage } from './pages/DevicesPage'

const profile = { device_id: 'pos_demo', enabled: false, count: 3, on_ms: 300, off_ms: 200, revision: 7 }

afterEach(() => {
  clearSession()
  vi.unstubAllGlobals()
})

describe('beeper delle stampanti comande', () => {
  it('accepts only whole parameters in device range and counts pauses between sounds', () => {
    const [count, on, off] = patternFields
    for (const value of ['1', '63']) expect(validField(count, value)).toBe(true)
    for (const value of ['', '0', '64', '1.5', '2e1']) expect(validField(count, value)).toBe(false)
    for (const field of [on, off]) {
      for (const value of ['0', '100', '25500']) expect(validField(field, value)).toBe(true)
      for (const value of ['', '-100', '250', '25600']) expect(validField(field, value)).toBe(false)
    }
    expect(patternDuration(profile)).toBe(1300)
    expect(patternDuration({ count: 1, on_ms: 0, off_ms: 25500 })).toBe(0)
  })

  it('sends one test with the draft pattern only, even when automatic beeps are disabled', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json({ status: 'sent' }))
    vi.stubGlobal('fetch', fetch)
    await testBeeper(profile.device_id, { ...profile, on_ms: 500 })
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('/api/v1/devices/pos_demo/beeper/test', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ count: 3, on_ms: 500, off_ms: 200 }),
    }))
  })

  it('preserves the original revision on save and surfaces conflicts without retrying', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(Response.json({ detail: 'Profilo modificato' }, { status: 409 }))
    vi.stubGlobal('fetch', fetch)
    await expect(saveBeeper(profile, true, { count: 1, on_ms: 100, off_ms: 0 })).rejects.toMatchObject({ status: 409 })
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith('/api/v1/devices/pos_demo/beeper', expect.objectContaining({
      method: 'PUT', body: JSON.stringify({ enabled: true, revision: 7, count: 1, on_ms: 100, off_ms: 0 }),
    }))
  })

  it('keeps older cores usable and reports other failures', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
      .mockResolvedValueOnce(new Response(null, { status: 503 })))
    await expect(fetchBeepers()).resolves.toEqual([])
    await expect(fetchBeepers()).rejects.toMatchObject({ status: 503 })
  })

  it.each(['ADMIN', 'AUDITOR', 'OPERATOR', 'READ_ONLY'])('shows controls only for eligible devices and admins (%s)', async role => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(Response.json({
      access_token: 'synthetic', user: { id: 'demo', roles: [role] },
    })))
    await login('demo', 'synthetic')
    const client = new QueryClient()
    const device = { type: 'pos', online: true, spool_bytes: 0, pending_jobs: 0, target_endpoint: '', listen_endpoint: '' }
    client.setQueryData(scopedQueryKey('devices'), [
      { ...device, id: profile.device_id, name: 'Comande Demo' },
      { ...device, id: 'rch_demo', type: 'rch', name: 'Fiscale Demo' },
    ])
    client.setQueryData(scopedQueryKey('beepers'), [profile])
    const html = renderToStaticMarkup(<QueryClientProvider client={client}><DevicesPage /></QueryClientProvider>)
    expect(html.includes('Configura beeper per Comande Demo')).toBe(role === 'ADMIN')
    expect(html).not.toContain('Configura beeper per Fiscale Demo')
    client.clear()
  })
})
