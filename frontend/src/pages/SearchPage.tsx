import { RestartAltOutlined, SearchOutlined } from '@mui/icons-material'
import {
  Alert, Box, Button, Card, Checkbox, Chip, FormControlLabel, InputAdornment, Link,
  List, ListItem, MenuItem, Stack, TablePagination, TextField, Typography,
} from '@mui/material'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link as RouterLink, useSearchParams } from 'react-router-dom'
import { api, scopedQueryKey } from '../api/client'
import { PageHeader } from '../components/PageHeader'
import { PeriodPicker } from '../components/PeriodPicker'
import { EmptyState, ErrorState, LoadingState } from '../components/State'
import { documentTypeLabel } from '../documentPresentation'
import { formatDateTime } from '../format'
import { transactionDetailPath } from '../routes'
import {
  changeSearchFilter, relatedSearchPath, searchHitPath, searchRequest, settlementLabels,
  type EvidenceHit,
} from '../searchFilters'
import type { Page } from '../types'

const currency = new Intl.NumberFormat('it-IT', { style: 'currency', currency: 'EUR' })
const fields = [
  { key: 'table_code', label: 'Tavolo', maxLength: 128 },
  { key: 'room_number', label: 'Numero camera', maxLength: 32 },
  { key: 'document_code', label: 'N. documento o scontrino', maxLength: 128 },
] as const

export function SearchResult({ hit, params }: { hit: EvidenceHit; params: URLSearchParams }) {
  const target = searchHitPath(hit)
  const isDocument = hit.entity_type.toUpperCase() === 'DOCUMENT'
  const returnTo = { fromSearch: `/ricerca?${params.toString()}` }
  const title = hit.document_type
    ? [documentTypeLabel(hit.document_type), hit.document_code || (hit.title === hit.document_type ? '' : hit.title)].filter(Boolean).join(' · ')
    : hit.title
  const related = hit.match_kind === 'related'
  const payment = hit.settlement === 'MIXED'
    ? 'Pagamento misto'
    : hit.settlement && (settlementLabels[hit.settlement] ?? hit.settlement)
  const amount = hit.gross_total != null ? Number(hit.gross_total) : NaN
  const issuedFirst = params.get('time_basis') === 'issued'
  const dates = [
    { label: 'Emissione', value: hit.issued_at },
    { label: 'Acquisizione', value: hit.captured_at },
  ]
  return (
    <ListItem divider sx={{ py: 2, alignItems: 'start', display: 'grid', gap: 1.5, gridTemplateColumns: { xs: '1fr', md: 'minmax(0, 1fr) auto' } }}>
      <Stack spacing={0.75} sx={{ minWidth: 0, overflowWrap: 'anywhere' }}>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          {target
            ? <Link component={RouterLink} to={target} state={returnTo} underline="hover" fontWeight={700}>{title}</Link>
            : <Typography fontWeight={700}>{title}</Typography>}
          {related && <Chip size="small" color="info" variant="outlined" label="Documento collegato" />}
          {payment && <Chip size="small" label={payment} />}
          {Number.isFinite(amount) && <Typography fontWeight={700}>{currency.format(amount)}</Typography>}
        </Stack>
        {hit.settlement === 'MIXED' && (hit.cash_amount != null || hit.card_amount != null) && (
          <Typography variant="body2">
            {[
              hit.cash_amount != null && `Contanti ${currency.format(Number(hit.cash_amount))}`,
              hit.card_amount != null && `Carta / bancomat ${currency.format(Number(hit.card_amount))}`,
            ].filter(Boolean).join(' · ')}
          </Typography>
        )}
        {hit.subtitle && <Typography variant="body2" color="text.secondary">{hit.subtitle}</Typography>}
        {hit.association_source && <Typography variant="body2" color="text.secondary">{hit.association_source}</Typography>}
        {!!hit.highlights.length && !hit.document_type && <Typography variant="caption" color="text.secondary">{hit.highlights.join(' · ')}</Typography>}
        {(hit.table_code || hit.room_number || hit.transaction_id) && (
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
            {hit.table_code && <Chip component={RouterLink} clickable size="small" variant="outlined"
              to={relatedSearchPath(params, 'table_code', hit.table_code)}
              label={`Tavolo ${hit.table_code}`} title="Cerca tutti i documenti del tavolo nel periodo" />}
            {hit.room_number && <Chip component={RouterLink} clickable size="small" variant="outlined"
              to={relatedSearchPath(params, 'room_number', hit.room_number)}
              label={`Camera ${hit.room_number}`} title="Cerca tutti i documenti della camera nel periodo" />}
            {hit.transaction_id && <Link component={RouterLink} to={transactionDetailPath(hit.transaction_id)} variant="body2">Apri transazione</Link>}
          </Stack>
        )}
      </Stack>
      <Stack spacing={0.25} sx={{ textAlign: { md: 'right' }, fontVariantNumeric: 'tabular-nums' }}>
        {isDocument && (hit.captured_at || hit.issued_at)
          ? (issuedFirst ? dates : dates.reverse()).map(({ label, value }) => (
            <Typography key={label} variant="body2" color="text.secondary">
              {label} · {value ? formatDateTime(value) : 'Non disponibile'}
            </Typography>
          ))
          : <Typography variant="body2" color="text.secondary">{formatDateTime(hit.occurred_at)}</Typography>}
      </Stack>
    </ListItem>
  )
}

export function SearchPage() {
  const [params, setParams] = useSearchParams()
  const { query, structured, offset, limit, enabled, shortText, invalidRange } = searchRequest(params)
  const request = query.toString()
  const [applied, setApplied] = useState(request)
  const pending = applied !== request
  useEffect(() => {
    if (!pending) return
    const timer = window.setTimeout(() => setApplied(request), 380)
    return () => window.clearTimeout(timer)
  }, [pending, request])
  const result = useQuery({
    queryKey: scopedQueryKey('search', request),
    queryFn: ({ signal }) => api<Page<EvidenceHit>>(`/search?${request}`, { signal }),
    enabled: enabled && !pending,
  })

  function apply(next: URLSearchParams, typing = false) {
    if (!typing) setApplied(searchRequest(next).query.toString())
    setParams(next, { replace: pending && typing, preventScrollReset: true })
  }
  function filter(key: string, value: string, typing = false) {
    apply(changeSearchFilter(params, key, value), typing)
  }
  const timeBasis = query.get('time_basis')
  const associated = query.get('associated') === 'true'
  const data = result.data

  return (
    <>
      <PageHeader title="Ricerca globale" subtitle="Trova scontrini, comande e addebiti per tavolo, camera o orario. Puoi combinare più filtri." />
      <Card component="form" onSubmit={(event) => {
        event.preventDefault()
        setApplied(request)
      }} sx={{ display: 'grid', gap: 2, p: 2, mb: 2 }}>
        <TextField fullWidth size="small" label="Cerca nelle evidenze" placeholder="Articolo, importo, ordine, dispositivo o hash"
          value={params.get('q') ?? ''} onChange={(event) => filter('q', event.target.value, true)}
          error={shortText} helperText={shortText ? 'Inserisci almeno due caratteri o svuota il campo.' : undefined}
          slotProps={{
            htmlInput: { maxLength: 200 },
            input: { startAdornment: <InputAdornment position="start"><SearchOutlined /></InputAdornment> },
          }} />
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', sm: 'repeat(2, minmax(0, 1fr))', lg: 'repeat(4, minmax(0, 1fr))' }, gap: 1.5 }}>
          {fields.map(({ key, label, maxLength }) => (
            <TextField key={key} size="small" label={label} value={params.get(key) ?? ''}
              onChange={(event) => filter(key, event.target.value, true)} slotProps={{ htmlInput: { maxLength } }} />
          ))}
          <TextField select size="small" label="Pagamento" value={params.get('settlement') ?? 'all'}
            onChange={(event) => filter('settlement', event.target.value === 'all' ? '' : event.target.value)}>
            <MenuItem value="all">Tutti</MenuItem>
            {Object.entries(settlementLabels).map(([key, label]) => <MenuItem key={key} value={key}>{label}</MenuItem>)}
          </TextField>
          <TextField select size="small" label="Filtra per orario di" value={timeBasis}
            onChange={(event) => filter('time_basis', event.target.value)}>
            <MenuItem value="captured">Acquisizione</MenuItem>
            <MenuItem value="issued">Emissione</MenuItem>
          </TextField>
          <PeriodPicker params={params} onChange={apply} />
        </Box>
        {invalidRange && <Alert severity="warning">La fine del periodo deve essere successiva all’inizio.</Alert>}
        <Typography color="text.secondary" variant="caption">
          Orari italiani. {timeBasis === 'issued' && 'Se manca l’orario di emissione si usa quello di acquisizione. '}
          Per cercare tra due orari scegli il periodo personalizzato.
        </Typography>
        <Stack direction={{ xs: 'column', md: 'row' }} spacing={1} useFlexGap flexWrap="wrap" alignItems={{ md: 'center' }}>
          <FormControlLabel disabled={!structured} control={<Checkbox size="small" checked={structured && associated}
            onChange={(_, checked) => filter('associated', String(checked))} />} label="Includi documenti collegati" />
          <FormControlLabel control={<Checkbox size="small" checked={params.get('include_technical') === 'true'}
            onChange={(_, checked) => filter('include_technical', checked ? 'true' : '')} />} label="Includi evidenze tecniche" />
          <Stack direction="row" spacing={1} sx={{ ml: { md: 'auto' } }}>
            <Button type="button" onClick={() => apply(new URLSearchParams())} startIcon={<RestartAltOutlined />}>Azzera</Button>
            <Button type="submit" variant="contained" disabled={!enabled} startIcon={<SearchOutlined />}>Cerca</Button>
          </Stack>
        </Stack>
      </Card>
      <Card aria-busy={enabled && (pending || result.isLoading)}>
        {!enabled ? <EmptyState label={shortText || invalidRange ? 'Verifica i filtri di ricerca.' : 'Inserisci un riferimento, scegli un pagamento o limita il periodo.'} />
          : pending || result.isLoading ? <LoadingState label="Ricerca in corso…" />
            : result.error ? <ErrorState error={result.error} />
              : !data?.items.length ? <>
                <EmptyState label="Nessuna evidenza corrispondente." />
                {offset > 0 && <Button onClick={() => filter('offset', '0')}>Torna alla prima pagina</Button>}
              </> : <>
                <Box sx={{ px: 2, py: 1.5, bgcolor: 'action.hover' }}>
                  <Typography role="status" fontWeight={700}>{data.total} {data.total === 1 ? 'risultato' : 'risultati'}</Typography>
                  {structured && associated && <Typography variant="caption" color="text.secondary">
                    Sono inclusi i documenti collegati nello stesso periodo. Più stampe possono riferirsi alla stessa vendita.
                  </Typography>}
                </Box>
                <List disablePadding>
                  {data.items.map((hit) => <SearchResult key={`${hit.entity_type}-${hit.entity_id}`} hit={hit} params={params} />)}
                </List>
                <TablePagination component="div" count={data.total} page={Math.floor(offset / limit)} rowsPerPage={limit}
                  rowsPerPageOptions={[25, 50, 100]} labelRowsPerPage="Righe"
                  labelDisplayedRows={({ from, to, count }) => `${from}–${to} di ${count}`}
                  onPageChange={(_, page) => {
                    const next = new URLSearchParams(params)
                    next.set('offset', String(page * limit))
                    apply(next)
                  }}
                  onRowsPerPageChange={(event) => filter('limit', event.target.value)}
                  sx={{ '& .MuiTablePagination-toolbar': { flexWrap: 'wrap' } }} />
              </>}
      </Card>
    </>
  )
}
