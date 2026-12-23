import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { changeSearchFilter, relatedSearchPath, searchHitPath, searchRequest, type EvidenceHit } from '../searchFilters'
import { SearchResult } from './SearchPage'

describe('criteri di ricerca delle vendite', () => {
  it('apre gli addebiti del periodo della dashboard senza richiedere testo libero', () => {
    const from = '2042-06-15T10:00:00Z'
    const to = '2042-06-15T12:00:00Z'
    const request = searchRequest(new URLSearchParams({ settlement: 'ROOM_CHARGE', associated: 'false', from, to }))
    expect(request.enabled).toBe(true)
    expect(request.structured).toBe(true)
    expect(Object.fromEntries(request.query)).toEqual({
      settlement: 'ROOM_CHARGE', associated: 'false', time_basis: 'captured', from, to, limit: '25', offset: '0',
    })
    const history = searchRequest(new URLSearchParams('settlement=CARD&period=all'))
    expect(history.enabled).toBe(true)
    expect(history.query.has('from')).toBe(false)
    expect(history.query.has('to')).toBe(false)
    expect(history.query.has('period')).toBe(false)
  })

  it('combina riferimenti, orari e ambito tecnico e ricomincia dalla prima pagina dopo una modifica', () => {
    const params = new URLSearchParams('table_code=T-07&room_number=7&document_code=0001-0021&time_basis=issued&include_technical=true&limit=50&offset=100')
    const request = searchRequest(params)
    expect(request.enabled).toBe(true)
    expect(request.offset).toBe(100)
    expect(request.limit).toBe(50)
    expect(request.query.get('associated')).toBe('true')
    expect(request.query.get('table_code')).toBe('T-07')
    expect(request.query.get('room_number')).toBe('7')
    expect(request.query.get('document_code')).toBe('0001-0021')
    expect(request.query.get('time_basis')).toBe('issued')
    const next = changeSearchFilter(params, 'document_code', '')
    expect(next.has('document_code')).toBe(false)
    expect(next.get('offset')).toBe('0')
    expect(next.get('include_technical')).toBe('true')
    expect(params.get('offset')).toBe('100')
  })

  it('accetta un intervallo da solo e blocca intervalli invertiti o testo libero troppo corto', () => {
    const params = new URLSearchParams({ from: '2042-04-04T10:01:00Z', to: '2042-04-04T10:10:00Z' })
    expect(searchRequest(params).enabled).toBe(true)
    params.set('from', '2042-04-04T10:10:00Z')
    expect(searchRequest(params).invalidRange).toBe(true)
    expect(searchRequest(params).enabled).toBe(false)
    expect(searchRequest(new URLSearchParams('q=7')).enabled).toBe(false)
    expect(searchRequest(new URLSearchParams('room_number=7')).enabled).toBe(true)
    expect(searchRequest(new URLSearchParams('q=espresso')).enabled).toBe(true)
    expect(searchRequest(new URLSearchParams('period=all&include_technical=true')).enabled).toBe(false)
  })

  it('isola il tavolo scelto mantenendo orari e periodo, senza ereditare il pagamento iniziale', () => {
    const source = new URLSearchParams('period=custom&from=2042-04-04T10:01:00Z&q=test&settlement=CASH&associated=false&offset=75&time_basis=issued')
    const path = relatedSearchPath(source, 'table_code', 'T-2/A+B')
    const url = new URL(path, 'https://example.test')
    expect(url.pathname).toBe('/ricerca')
    expect(Object.fromEntries(url.searchParams)).toEqual({
      table_code: 'T-2/A+B', associated: 'true', period: 'custom', from: '2042-04-04T10:01:00Z', time_basis: 'issued',
    })
  })
})

const hit: EvidenceHit = {
  entity_type: 'DOCUMENT', entity_id: 'doc-1', document_type: 'MANAGEMENT_DOCUMENT', title: 'MANAGEMENT_DOCUMENT',
  occurred_at: '2042-01-15T10:02:03Z', captured_at: '2042-01-15T10:03:04Z', issued_at: '2042-01-15T10:02:03Z',
  document_code: '0200-0900', table_code: 'A-7', transaction_id: 'tx-2', highlights: [],
}

function renderHit(input: EvidenceHit) {
  return renderToStaticMarkup(
    <MemoryRouter>
      <SearchResult hit={input} params={new URLSearchParams('period=all')} />
    </MemoryRouter>,
  )
}

describe('risultati della ricerca', () => {
  it('mostra distintamente orari, addebito e collegamenti al tavolo, alla camera e alla transazione', () => {
    const html = renderHit({
      ...hit, room_number: '7', gross_total: '0.01', settlement: 'ROOM_CHARGE',
      match_kind: 'related', association_source: 'Tavolo indicato nella comanda',
    })
    expect(html).toContain('Documento collegato')
    expect(html).toContain('Tavolo indicato nella comanda')
    expect(html).toContain('DOCUMENTO GESTIONALE · 0200-0900')
    expect(html).toContain('Addebito in camera')
    expect(html).toMatch(/0,01\s*€/u)
    expect(html).toMatch(/Emissione.*11:02:03/s)
    expect(html).toMatch(/Acquisizione.*11:03:04/s)
    expect(html).toContain('/documenti/doc-1')
    expect(html).toContain('/transazioni/tx-2')
    expect(html).toContain('room_number=7')
    expect(html).toContain('table_code=A-7')
  })

  it('distingue gli importi misti e non presenta l’acquisizione come ora di emissione', () => {
    const html = renderHit({ ...hit, issued_at: null, settlement: 'MIXED', cash_amount: '2', card_amount: '5.70' })
    expect(html).toContain('Pagamento misto')
    expect(html).toMatch(/Contanti 2,00\s*€/u)
    expect(html).toMatch(/Carta \/ bancomat 5,70\s*€/u)
    expect(html).toContain('Emissione · Non disponibile')
    expect(html).toContain('11:03:04')
    expect(searchHitPath({ ...hit, entity_type: 'ORDER', title: 'A/B' })).toBe('/transazioni?order_code=A%2FB')
    expect(searchHitPath({ ...hit, entity_type: 'DEVICE' })).toBe('/dispositivi')
  })
})
