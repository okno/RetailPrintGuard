import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { SettlementDetails } from './DocumentDetailPage'

function searchLinks(html: string) {
  return [...html.matchAll(/href="\/ricerca\?([^"]+)"/g)]
    .map((match) => Object.fromEntries(new URLSearchParams(match[1]?.replaceAll('&amp;', '&'))))
}

describe('collegamenti del conto', () => {
  it('cerca tavolo e camera per la giornata italiana di emissione con documenti correlati', () => {
    const html = renderToStaticMarkup(<MemoryRouter><SettlementDetails doc={{
      settlement: 'ROOM_CHARGE',
      room_number: '123',
      associated_table_code: 'S / 9',
      association_source: 'Tavolo ricavato dalla comanda',
      application_timestamp: '2040-05-01T22:45:00Z',
      document_timestamp: '2040-05-03T22:00:00Z',
      captured_at: '2040-05-04T22:10:00Z',
    }} /></MemoryRouter>)

    expect(html).toContain('Addebito in camera')
    expect(html).toContain('Tavolo associato')
    expect(html).toContain('Tavolo ricavato dalla comanda')
    expect(html).toContain('Camera 123')
    const bounds = {
      associated: 'true', time_basis: 'issued', period: 'custom',
      from: '2040-05-01T22:00:00.000Z', to: '2040-05-02T22:00:00.000Z',
    }
    expect(searchLinks(html)).toEqual([
      { table_code: 'S / 9', ...bounds },
      { room_number: '123', ...bounds },
    ])
  })

  it('usa la data di acquisizione in assenza di orario emesso e conserva il tavolo osservato', () => {
    const html = renderToStaticMarkup(<MemoryRouter><SettlementDetails doc={{
      captured_at: '2040-01-02T14:00:00Z', settlement: 'CARD', table_code: 'A-7',
    }} /></MemoryRouter>)
    expect(html).toMatch(/Carta \/ Bancomat/i)
    expect(html).toContain('giorno di acquisizione')
    expect(html).not.toContain('Tavolo associato')
    expect(searchLinks(html)).toEqual([{
      table_code: 'A-7', associated: 'true', time_basis: 'issued', period: 'custom',
      from: '2040-01-01T23:00:00.000Z', to: '2040-01-02T23:00:00.000Z',
    }])
  })

  it('distingue la parte in contanti da quella elettronica sullo stesso documento', () => {
    const html = renderToStaticMarkup(<SettlementDetails doc={{
      captured_at: '2040-05-01T22:00:00Z', settlement: 'MIXED', cash_amount: '10', card_amount: '7.50',
    }} />)
    expect(html).toContain('Pagamento misto')
    expect(html).toMatch(/Contanti 10,00\s*€ · Carta \/ Bancomat 7,50\s*€/)
  })

  it('non ricostruisce un conto in assenza di indicazioni', () => {
    const html = renderToStaticMarkup(<SettlementDetails doc={{ captured_at: '2040-05-01T22:00:00Z' }} />)
    expect(html).toBe('')
  })
})
