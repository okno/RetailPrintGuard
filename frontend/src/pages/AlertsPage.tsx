import { DownloadOutlined, RefreshOutlined } from '@mui/icons-material'
import {
  Box, Button, Card, Chip, FormControl, InputLabel, MenuItem, Select, Stack, Table,
  TableBody, TableCell, TableHead, TablePagination, TableRow, TableSortLabel, TextField, Typography,
} from '@mui/material'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  ALERT_COLUMNS, ALERT_SEVERITY_LABELS, ALERT_STATUS_LABELS, DEFAULT_ALERT_VIEW,
  alertApiSearchParams, alertSortFromParams, alertSortParams, alertStatuses, type AlertColumn,
} from '../alertFilters'
import { api, downloadApi, scopedQueryKey, session } from '../api/client'
import { AlertDetailDialog } from '../components/AlertDetailDialog'
import { AlertPeriodDialog } from '../components/AlertPeriodDialog'
import { PageHeader } from '../components/PageHeader'
import { EmptyState, ErrorState, LoadingState } from '../components/State'
import { statusColor } from '../components/StatusChip'
import { documentDeviceOptions } from '../documentPresentation'
import { formatDateTime } from '../format'
import type { AlertRecord, Device, FraudRule, Page } from '../types'

const columns = Object.keys(ALERT_COLUMNS) as AlertColumn[]
const pageSizes = [25, 50, 100]
const views = { operational: 'Operativi', archive: 'Archivio', all: 'Tutti' }
type SelectOption = { value: string; label: string }
function options(labels: Record<string, string>): SelectOption[] {
  return Object.entries(labels).map(([value, label]) => ({ value, label }))
}

function AlertSelect({ label, value, choices, onChange, all }: {
  label: string; value: string; choices: SelectOption[]; onChange: (value: string) => void; all?: string
}) {
  const id = `alert-filter-${label}`
  return <FormControl size="small">
    <InputLabel id={id} shrink>{label}</InputLabel>
    <Select labelId={id} label={label} displayEmpty value={value} onChange={(event) => onChange(String(event.target.value))}>
      {all && <MenuItem value="">{all}</MenuItem>}
      {value && !choices.some((choice) => choice.value === value) && <MenuItem value={value}>{value}</MenuItem>}
      {choices.map((choice) => <MenuItem key={choice.value} value={choice.value}>{choice.label}</MenuItem>)}
    </Select>
  </FormControl>
}

function cell(column: AlertColumn, alert: AlertRecord, showDetail: () => void): ReactNode {
  switch (column) {
    case 'occurred_at': return alert.occurred_at ? formatDateTime(alert.occurred_at) : '—'
    case 'opened_at': return formatDateTime(alert.opened_at)
    case 'score': return `${alert.score}/100`
    case 'confidence': return `${alert.confidence}%`
    case 'status': return <Chip size="small" variant="outlined" color={statusColor(alert.status)} label={ALERT_STATUS_LABELS[alert.status] ?? alert.status} />
    case 'severity': return <Chip size="small" variant="outlined" color={statusColor(alert.severity)} label={ALERT_SEVERITY_LABELS[alert.severity] ?? alert.severity} />
    case 'description': return <Button variant="text" onClick={(event) => { event.stopPropagation(); showDetail() }}
      sx={{ p: 0, minWidth: 0, textAlign: 'left', textTransform: 'none', justifyContent: 'flex-start' }}>
      {alert.description || 'Apri alert'}
    </Button>
    case 'rule_code': return alert.rule_code
  }
}

export function AlertsPage() {
  const [params, setParams] = useSearchParams()
  const [selected, setSelected] = useState<AlertRecord>()
  const size = Number(params.get('limit'))
  const limit = pageSizes.includes(size) ? size : 25
  const parsedOffset = Number(params.get('offset'))
  const offset = Number.isSafeInteger(parsedOffset) && parsedOffset > 0 ? Math.floor(parsedOffset / limit) * limit : 0
  const request = alertApiSearchParams(params, limit, offset)
  const sort = alertSortFromParams(params)
  const roles = session().user?.roles ?? []
  const canReview = roles.some((role) => ['ADMIN', 'AUDITOR', 'OPERATOR'].includes(role))
  const canExport = roles.some((role) => ['ADMIN', 'AUDITOR'].includes(role))
  const query = useQuery({
    queryKey: scopedQueryKey('alerts', request.toString()),
    queryFn: () => api<Page<AlertRecord>>(`/alerts?${request.toString()}`),
  })
  const devices = useQuery({ queryKey: scopedQueryKey('devices'), queryFn: () => api<Device[]>('/devices'), staleTime: 30_000 })
  const rules = useQuery({ queryKey: scopedQueryKey('rules'), queryFn: () => api<FraudRule[]>('/rules'), staleTime: 30_000 })
  const csv = useMutation({
    mutationFn: async () => {
      const selection = new URLSearchParams(request)
      selection.delete('limit')
      selection.delete('offset')
      await downloadApi(`/alerts/export.csv?${selection}`, 'alert-antifrode.csv')
    },
  })

  const total = query.data?.total
  useEffect(() => {
    if (total === undefined || offset === 0 || offset < total) return
    const next = new URLSearchParams(params)
    next.set('offset', String(Math.floor(Math.max(total - 1, 0) / limit) * limit))
    setParams(next, { replace: true })
  }, [total, offset, limit, params, setParams])

  const view = params.get('view') ?? DEFAULT_ALERT_VIEW
  const deviceId = params.get('device_id') ?? ''
  const deviceOptions = documentDeviceOptions(devices.data, deviceId).map(({ id, label }) => ({ value: id, label: label === id ? id : `${label} · ${id}` }))
  const ruleOptions = (rules.data ?? []).map(({ code, name }) => ({ value: code, label: name === code ? code : `${name} · ${code}` }))

  function filter(key: string, value: string) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    if (key === 'view' && !alertStatuses(value).includes(next.get('status') ?? '')) next.delete('status')
    next.set('offset', '0')
    setParams(next)
  }

  function goToPage(page: number, rows = limit) {
    const next = new URLSearchParams(params)
    next.set('offset', String(page * rows))
    next.set('limit', String(rows))
    setParams(next)
  }

  const items = query.data?.items ?? []
  return <>
    <PageHeader title="Alert antifrode" subtitle="Verifica le segnalazioni e consulta le transazioni, i documenti e lo storico delle decisioni." />
    <Card sx={{ p: 2, mb: 2 }}>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} sx={{ alignItems: { sm: 'center' }, justifyContent: 'space-between', mb: 2 }}>
        <Typography variant="h2">Filtri di revisione</Typography>
        <AlertPeriodDialog params={params} onChange={setParams} />
      </Stack>
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(2,minmax(0,1fr))', lg: 'repeat(3,minmax(0,1fr))' }, gap: 1.5 }}>
        <AlertSelect label="Vista" value={view} choices={options(views)} onChange={(v) => filter('view', v)} />
        <AlertSelect label="Stato" all="Tutti gli stati" value={params.get('status') ?? ''}
          choices={alertStatuses(view).map((value) => ({ value, label: ALERT_STATUS_LABELS[value] ?? value }))} onChange={(v) => filter('status', v)} />
        <AlertSelect label="Severità" all="Tutte le severità" value={params.get('severity') ?? ''}
          choices={options(ALERT_SEVERITY_LABELS)} onChange={(v) => filter('severity', v)} />
        {rules.error
          ? <TextField size="small" label="Regola" helperText="Elenco non disponibile. Inserisci il codice." value={params.get('rule') ?? ''} onChange={(e) => filter('rule', e.target.value)} />
          : <AlertSelect label="Regola" all="Tutte le regole" value={params.get('rule') ?? ''} choices={ruleOptions} onChange={(v) => filter('rule', v)} />}
        {devices.error
          ? <TextField size="small" label="Dispositivo" helperText="Elenco non disponibile. Inserisci il codice." value={deviceId} onChange={(e) => filter('device_id', e.target.value)} />
          : <AlertSelect label="Dispositivo" all="Tutti i dispositivi" value={deviceId} choices={deviceOptions} onChange={(v) => filter('device_id', v)} />}
        <TextField size="small" label="Codice operatore" value={params.get('operator_code') ?? ''} onChange={(event) => filter('operator_code', event.target.value)} />
      </Box>
    </Card>
    <Card>
      <Stack direction="row" sx={{ alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, p: 2 }}>
        <Typography variant="h2" aria-live="polite">
          {total === undefined || query.isError ? 'Segnalazioni' : `${total.toLocaleString('it-IT')} ${total === 1 ? 'segnalazione' : 'segnalazioni'}`}
        </Typography>
        <Stack direction="row" spacing={1}>
          <Button size="small" startIcon={<RefreshOutlined />} disabled={query.isFetching} onClick={() => query.refetch()}>Aggiorna</Button>
          {canExport && <Button size="small" startIcon={<DownloadOutlined />} variant="outlined" disabled={csv.isPending} onClick={() => csv.mutate()}>
            {csv.isPending ? 'Esportazione…' : 'Esporta CSV'}
          </Button>}
        </Stack>
      </Stack>
      {csv.error && <ErrorState error={csv.error} />}
      <Box sx={{ overflowX: 'auto' }}>
        <Table size="small" aria-label="Alert antifrode">
          <TableHead><TableRow>{columns.map((column) =>
            <TableCell key={column} scope="col" padding="none" sortDirection={sort.column === column ? sort.direction : false}>
              <TableSortLabel component="button" type="button" active={sort.column === column}
                direction={sort.column === column ? sort.direction : 'asc'} onClick={() => setParams(alertSortParams(params, column))}
                sx={{ width: '100%', minHeight: 48, px: 1.5, py: 1, whiteSpace: 'nowrap', '&:focus-visible': { outline: '2px solid currentColor', outlineOffset: '-2px' } }}>
                {ALERT_COLUMNS[column]}
              </TableSortLabel>
            </TableCell>)}</TableRow></TableHead>
          <TableBody>{query.isLoading || query.error || !items.length
            ? <TableRow><TableCell colSpan={columns.length}>{query.isLoading ? <LoadingState /> : query.error ? <ErrorState error={query.error} /> :
              <EmptyState label="Nessuna segnalazione per il periodo e i filtri selezionati." />}</TableCell></TableRow>
            : items.map((alert) => <TableRow key={alert.id} hover sx={{ cursor: 'pointer' }} onClick={() => setSelected(alert)}>
              {columns.map((column) => <TableCell key={column} sx={{ px: 1.5, overflowWrap: 'anywhere', minWidth: column === 'description' ? 200 : undefined }}>
                {cell(column, alert, () => setSelected(alert))}
              </TableCell>)}
            </TableRow>)}</TableBody>
        </Table>
      </Box>
      {total !== undefined && total > 0 && !query.error && offset < total && <TablePagination component="div" count={total}
        page={Math.floor(offset / limit)} rowsPerPage={limit} rowsPerPageOptions={pageSizes} labelRowsPerPage="Righe"
        labelDisplayedRows={({ from, to, count }) => `${from}–${to} di ${count}`}
        onPageChange={(_, page) => goToPage(page)} onRowsPerPageChange={(e) => goToPage(0, Number(e.target.value))} />}
    </Card>
    {selected && <AlertDetailDialog key={selected.id} record={selected} onClose={() => setSelected(undefined)} canReview={canReview} />}
  </>
}
