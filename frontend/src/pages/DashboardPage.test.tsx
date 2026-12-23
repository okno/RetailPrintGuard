import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { DepartmentQuantityCard, PaymentTotals, ReceiptTotals } from './DashboardPage'

describe('incassi del periodo selezionato', () => {
  it('confronta scontrini e fatture con le chiusure mantenendo gli addebiti nel secondo totale', () => {
    const html = renderToStaticMarkup(<ReceiptTotals data={{
      observed_receipts_total: '125.30',
      observed_receipts_count: 7,
      shift_reports_total: '150.50',
      shift_reports_count: 2,
      shift_room_charges_total: '25.20',
      shift_reports_excluded: 1,
    }} />)

    expect(html).toMatch(/Incasso da scontrini e fatture.*125,30\s*€.*7 documenti completi/s)
    expect(html).toMatch(/Totale di fine turno.*150,50\s*€.*2 chiusure.*di cui addebiti in camera RCH 25,20\s*€/s)
    expect(html).toContain('1 report escluso')
    expect(html).not.toContain('275,80')
  })

  it('distingue uno zero osservato da un periodo senza chiusure valide', () => {
    const html = renderToStaticMarkup(<ReceiptTotals data={{
      observed_receipts_total: '0',
      observed_receipts_count: 1,
      shift_reports_total: '0',
      shift_reports_count: 0,
      shift_room_charges_total: null,
      shift_reports_excluded: 2,
    }} />)

    expect(html.match(/0,00\s*€/g)).toHaveLength(1)
    expect(html).toContain('1 documento completo')
    expect(html).toContain('Nessuna chiusura valida nel periodo')
    expect(html).toContain('2 report esclusi')
    expect(html).not.toContain('di cui addebiti in camera RCH')
  })

  it('evita di mostrare incassi a zero con una versione precedente delle API', () => {
    const html = renderToStaticMarkup(<ReceiptTotals data={{}} />)

    expect(html.match(/Non disponibile/g)).toHaveLength(2)
    expect(html).not.toContain('0,00')
    expect(html).not.toContain('Nessuna chiusura')
  })
})

describe('pagamenti del periodo', () => {
  it('apre ciascun metodo nel periodo selezionato senza aggiungere le copie collegate', () => {
    const period = new URLSearchParams({
      from: '2040-05-01T22:00:00.000Z',
      to: '2040-05-07T22:00:00.000Z',
      offset: '20',
    })
    const html = renderToStaticMarkup(<MemoryRouter><PaymentTotals period={period} data={{
      card_total: '23.70', cash_total: '6.50', room_charge_count: 7, room_charge_total: '19.02',
      room_charge_excluded: 1, payments_unclassified_total: '2.40',
      payment_basis: 'Chiusure RCH e scontrini Epson',
    }} /></MemoryRouter>)

    expect(html).toMatch(/Carta \/ Bancomat.*23,70\s*€.*Contanti.*6,50\s*€/s)
    expect(html).toMatch(/Addebiti in camera.*19,02\s*€.*N\. addebiti.*>7</s)
    expect(html).toContain('1 documento escluso')
    expect(html).toContain('Chiusure RCH e scontrini Epson')
    expect(html).toMatch(/2,40\s*€ · altri metodi o importi non classificati/)
    const links = [...html.matchAll(/href="\/ricerca\?([^"]+)"/g)]
      .map((match) => Object.fromEntries(new URLSearchParams(match[1]?.replaceAll('&amp;', '&'))))
    expect(links).toEqual(['CARD', 'CASH', 'ROOM_CHARGE'].map((settlement) => ({
      settlement, associated: 'false', period: 'custom',
      from: period.get('from'), to: period.get('to'),
    })))
  })

  it('mostra per intero gli importi dello storico e il conteggio a tre cifre', () => {
    const html = renderToStaticMarkup(<MemoryRouter><PaymentTotals period={new URLSearchParams()} data={{
      card_total: '19460.61', cash_total: '10029.60', room_charge_count: 333, room_charge_total: '11712.55',
    }} /></MemoryRouter>)
    expect(html).toMatch(/19\.460,61\s*€.*10\.029,60\s*€.*11\.712,55\s*€.*>333</s)
    expect(html.match(/period=all/g)).toHaveLength(3)
  })

  it('mantiene Tutto, distingue zeri e dati mancanti ed evita di sommare le chiusure', () => {
    const html = renderToStaticMarkup(<MemoryRouter><PaymentTotals period={new URLSearchParams()} data={{
      card_total: null, cash_total: '0.00', room_charge_count: 0, room_charge_total: '0.00',
      room_charge_excluded: 0, payments_unclassified_total: '0.00',
    }} /></MemoryRouter>)
    expect(html).toContain('period=all')
    expect(html).toMatch(/Carta \/ Bancomat.*Non disponibile/s)
    expect(html.match(/0,00\s*€/g)).toHaveLength(2)
    expect(html).toMatch(/N\. addebiti.*>0</s)
    expect(html).not.toContain('altri metodi o importi non classificati')
    expect(html).toContain('settlement=CASH')
    expect(html).not.toContain('settlement=CARD')
    expect(html).not.toContain('documenti esclusi')
  })

  it('non inventa conteggi e collegamenti quando il core non fornisce i dati', () => {
    const html = renderToStaticMarkup(<PaymentTotals period={new URLSearchParams()} data={{}} />)
    expect(html.match(/Non disponibile/g)).toHaveLength(3)
    expect(html).not.toContain('href=')
    expect(html).not.toContain('0,00')
  })
})

describe('department quantity card', () => {
  it('shows on-site, takeaway, and undetermined net quantities', () => {
    const html = renderToStaticMarkup(
      <DepartmentQuantityCard
        label="Prodotti BAR"
        total="3.5"
        dineIn="1"
        takeaway="2"
        undetermined="0.5"
        icon={<span />}
      />,
    )

    expect(html).toContain('Prodotti BAR · totale netto')
    expect(html).toContain('In sede (Tavolo)')
    expect(html).toContain('Asporto (Ordine)')
    expect(html).toContain('Non determinato: 0,5')
    expect(html).toContain('3,5')
  })

  it('keeps negative adjustments visible', () => {
    const html = renderToStaticMarkup(
      <DepartmentQuantityCard
        label="Prodotti CUCINA"
        total="-5"
        dineIn="0"
        takeaway="-5"
        undetermined="0"
        icon={<span />}
      />,
    )

    expect(html).toContain('-5')
    expect(html).toContain('quantità nette con rettifiche')
  })
})
