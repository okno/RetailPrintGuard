import { api, ApiError } from './api/client'

export interface BeeperPattern {
  count: number
  on_ms: number
  off_ms: number
}

export interface BeeperProfile extends BeeperPattern {
  device_id: string
  enabled: boolean
  revision: number
}

export const patternFields = [
  { key: 'count', label: 'Numero di suoni', min: 1, max: 63, step: 1, hint: 'Da 1 a 63' },
  { key: 'on_ms', label: 'Durata suono (ms)', min: 0, max: 25500, step: 100, hint: 'Da 0 a 25.500 ms' },
  { key: 'off_ms', label: 'Pausa (ms)', min: 0, max: 25500, step: 100, hint: 'Da 0 a 25.500 ms' },
] as const

export function validField(field: typeof patternFields[number], value: string) {
  const number = Number(value)
  return /^\d+$/.test(value) && number >= field.min && number <= field.max && number % field.step === 0
}

export function patternDuration({ count, on_ms, off_ms }: BeeperPattern) {
  return count * on_ms + (count - 1) * off_ms
}

export async function fetchBeepers() {
  try {
    return await api<BeeperProfile[]>('/devices/beepers')
  } catch (error) {
    // Older cores still support the device list without beeper management.
    if (error instanceof ApiError && error.status === 404) return []
    throw error
  }
}

export function saveBeeper(profile: BeeperProfile, enabled: boolean, { count, on_ms, off_ms }: BeeperPattern) {
  return api<BeeperProfile>(`/devices/${encodeURIComponent(profile.device_id)}/beeper`, {
    method: 'PUT',
    body: JSON.stringify({ enabled, revision: profile.revision, count, on_ms, off_ms }),
  })
}

export function testBeeper(deviceId: string, { count, on_ms, off_ms }: BeeperPattern) {
  return api<{ status: 'sent' }>(`/devices/${encodeURIComponent(deviceId)}/beeper/test`, {
    method: 'POST',
    body: JSON.stringify({ count, on_ms, off_ms }),
  })
}
