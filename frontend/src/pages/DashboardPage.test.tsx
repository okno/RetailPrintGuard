import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { DepartmentQuantityCard, ReceiptTotals } from './DashboardPage'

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
