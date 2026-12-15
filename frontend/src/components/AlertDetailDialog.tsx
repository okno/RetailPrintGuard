import {
  Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Divider,
  FormControl, InputLabel, Link, MenuItem, Select, Stack, TextField, Typography,
} from '@mui/material'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link as RouterLink } from 'react-router-dom'
import { ALERT_SEVERITY_LABELS, ALERT_STATUS_LABELS } from '../alertFilters'
import { api, scopedQueryKey, session } from '../api/client'
import { formatDateTime } from '../format'
import { documentDetailPath, transactionDetailPath } from '../routes'
import type { AlertRecord } from '../types'
import { ErrorState, LoadingState } from './State'
import { statusColor } from './StatusChip'

const money = new Intl.NumberFormat('it-IT', { style: 'currency', currency: 'EUR' })
const events: Record<string, string> = {
  ALERT_OPENED: 'Apertura', ALERT_CREATED: 'Creazione', ALERT_UPDATED: 'Aggiornamento',
  ALERT_JOB_EXCLUDED: 'Acquisizione esclusa', ALERT_AUTO_FALSE_POSITIVE: 'Falso positivo automatico',
  ALERT_AUTO_JUSTIFIED_EMPLOYEE_DISCOUNT: 'Giustificazione automatica per sconto dipendenti',
  ALERT_AUTO_SUPERSEDED: 'Superato da una nuova analisi',
  ALERT_AUTO_RULE_VERSION_SUPERSEDED: 'Superato da una nuova versione della regola',
  ALERT_AUTO_REOPENED_AFTER_JOB_REVIEW: 'Riapertura dopo verifica',
}

function originalRecord(record: Record<string, unknown>) {
  return <Box component="details" sx={{ mt: 1 }}>
    <summary>Dati tecnici</summary>
    <Box component="pre" sx={{ fontSize: 12, overflowWrap: 'anywhere', whiteSpace: 'pre-wrap' }}>
      {JSON.stringify(record, null, 2)}
    </Box>
  </Box>
}

function Evidence({ evidence }: { evidence: AlertRecord['evidence'] }) {
  if (!evidence.length) return <Typography color="text.secondary">Nessuna evidenza registrata.</Typography>
  return <Stack component="ol" spacing={1.5} sx={{ m: 0, pl: 3 }}>
    {evidence.map((entry, index) => <Box component="li" key={String(entry.id ?? index)}>
      <Typography>{String(entry.summary || entry.type || 'Evidenza')}</Typography>
      {typeof entry.document_id === 'string' && <Link component={RouterLink} to={documentDetailPath(entry.document_id)}>
        Apri il documento di questa evidenza
      </Link>}
      {originalRecord(entry)}
    </Box>)}
  </Stack>
}

function History({ history }: { history: AlertRecord['history'] }) {
  if (!history.length) return <Typography color="text.secondary">Nessun evento registrato.</Typography>
  return <Stack component="ol" spacing={1.5} sx={{ m: 0, pl: 3 }}>
    {history.map((event, index) => {
      const kind = String(event.event_type || 'Evento')
      const previous = String(event.previous_status || '')
      const next = String(event.new_status || '')
      return <Box component="li" key={String(event.sequence ?? index)}>
        <Typography fontWeight={600}>{events[kind] ?? kind}
          {typeof event.occurred_at === 'string' && <> · {formatDateTime(event.occurred_at)}</>}
        </Typography>
        {next && <Typography variant="body2">
          {previous && previous !== next && <>{ALERT_STATUS_LABELS[previous] ?? previous} → </>}
          {ALERT_STATUS_LABELS[next] ?? next}
        </Typography>}
        {typeof event.note === 'string' && event.note && <Typography sx={{ whiteSpace: 'pre-wrap' }}>{event.note}</Typography>}
        {typeof event.reason === 'string' && event.reason !== event.note && <Typography>{event.reason}</Typography>}
        {originalRecord(event)}
      </Box>
    })}
  </Stack>
}

export function AlertDetailDialog({ record, onClose, canReview }: {
  record: AlertRecord
  onClose: () => void
  canReview: boolean
}) {
  const [note, setNote] = useState('')
  const [action, setAction] = useState('note')
  const detailKey = scopedQueryKey('alert', record.id)
  const client = useQueryClient()
  const detail = useQuery({ queryKey: detailKey, queryFn: () => api<AlertRecord>(`/alerts/${record.id}`) })
  const update = useMutation({
    mutationFn: (body: { status?: string; note: string; resolution_reason?: string; assigned_to_me?: boolean }) =>
      api<AlertRecord>(`/alerts/${record.id}`, { method: 'PATCH', body: JSON.stringify(body) }),
    onSuccess: async (value) => {
      await client.cancelQueries({ queryKey: detailKey, exact: true })
      client.setQueryData(detailKey, value)
      setNote('')
      setAction('note')
      await Promise.all(['alerts', 'dashboard', 'transactions', 'transaction'].map((key) =>
        client.invalidateQueries({ queryKey: [key] })))
    },
  })
  const alert = detail.data
  const trimmedNote = note.trim()
  const archived = alert && ['FALSE_POSITIVE', 'JUSTIFIED', 'CLOSED'].includes(alert.status)
  const canTakeCharge = alert && !archived && (alert.status !== 'UNDER_REVIEW' || alert.assigned_to !== session().user?.id)
  function recordDecision() {
    if (!trimmedNote || !alert) return
    if (action === 'note') update.mutate({ note: trimmedNote })
    else if (action === 'UNDER_REVIEW' && archived) {
      update.mutate({ status: action, assigned_to_me: true, note: trimmedNote })
    } else {
      update.mutate({ status: action, resolution_reason: trimmedNote, note: trimmedNote })
    }
  }

  return <Dialog open onClose={update.isPending ? undefined : onClose} aria-labelledby="alert-detail-title" fullWidth maxWidth="md">
    <DialogTitle id="alert-detail-title">Analisi alert · {record.rule_code}</DialogTitle>
    <DialogContent dividers sx={{ overflowWrap: 'anywhere' }}>
      {detail.isLoading ? <LoadingState /> : detail.error ? <ErrorState error={detail.error} /> : alert &&
        <Stack spacing={2} divider={<Divider />}>
          <Box>
            <Stack direction="row" spacing={1} sx={{ mb: 1 }}>
              <Chip size="small" variant="outlined" color={statusColor(alert.severity)} label={ALERT_SEVERITY_LABELS[alert.severity] ?? alert.severity} />
              <Chip size="small" variant="outlined" color={statusColor(alert.status)} label={ALERT_STATUS_LABELS[alert.status] ?? alert.status} />
            </Stack>
            <Typography variant="h2">{alert.description}</Typography>
            <Typography sx={{ mt: 1 }}>{alert.explanation}</Typography>
          </Box>
          <Box>
            <Typography>Apertura alert · {formatDateTime(alert.opened_at)}</Typography>
            {record.occurred_at && <Typography>Data transazione · {formatDateTime(record.occurred_at)}</Typography>}
            <Typography>Punteggio {alert.score}/100 · Confidenza {alert.confidence}%</Typography>
            {alert.economic_difference != null && <Typography>Differenza economica · {money.format(Number(alert.economic_difference))}</Typography>}
            {alert.device_ids.length > 0 && <Typography>Dispositivi · {alert.device_ids.join(', ')}</Typography>}
            {alert.assigned_to && <Typography>Assegnatario · {alert.assigned_to === session().user?.id ? 'Tu' : alert.assigned_to}</Typography>}
            {alert.acknowledged_at && <Typography>Presa in carico · {formatDateTime(alert.acknowledged_at)}</Typography>}
            {alert.closed_at && <Typography>Chiusura · {formatDateTime(alert.closed_at)}</Typography>}
            {alert.resolution_reason && <Typography>Motivazione · {alert.resolution_reason}</Typography>}
            {alert.transaction_id && <Link component={RouterLink} to={transactionDetailPath(alert.transaction_id)}>Apri la transazione</Link>}
            {alert.document_ids.length > 0 && <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1.5, mt: 1 }}>
              {alert.document_ids.map((id) => <Link key={id} component={RouterLink} to={documentDetailPath(id)}>Documento {id}</Link>)}
            </Box>}
          </Box>
          <Box><Typography variant="h2" sx={{ mb: 1 }}>Evidenze</Typography><Evidence evidence={alert.evidence} /></Box>
          <Box><Typography variant="h2" sx={{ mb: 1 }}>Storico</Typography><History history={alert.history} /></Box>
          {canReview && <Stack spacing={1.5}>
            <FormControl size="small" disabled={update.isPending}>
              <InputLabel id="alert-action-label">Azione di revisione</InputLabel>
              <Select labelId="alert-action-label" label="Azione di revisione" value={action} onChange={(event) => setAction(event.target.value)}>
                <MenuItem value="note">Aggiungi nota</MenuItem>
                {['CONFIRMED', 'FALSE_POSITIVE', 'JUSTIFIED', 'CLOSED'].filter((value) => value !== alert.status && (!archived || value !== 'CONFIRMED')).map((value) =>
                  <MenuItem key={value} value={value}>{ALERT_STATUS_LABELS[value]}</MenuItem>)}
                {archived && <MenuItem value="UNDER_REVIEW">Riapri e prendi in carico</MenuItem>}
              </Select>
            </FormControl>
            <TextField fullWidth multiline minRows={2} label="Nota del revisore" value={note}
              onChange={(event) => setNote(event.target.value)} slotProps={{ htmlInput: { maxLength: 4000 } }} disabled={update.isPending} />
          </Stack>}
          {update.error && <ErrorState error={update.error} />}
          {update.isSuccess && <Typography role="status">Aggiornamento registrato nello storico.</Typography>}
        </Stack>}
    </DialogContent>
    <DialogActions sx={{ flexWrap: 'wrap' }}>
      <Button onClick={onClose} disabled={update.isPending}>Chiudi</Button>
      {canReview && alert && !detail.error && <>
        {canTakeCharge && <Button onClick={() => update.mutate({ assigned_to_me: true, status: 'UNDER_REVIEW', note: trimmedNote })} disabled={update.isPending}>Prendi in carico</Button>}
        <Button variant="contained" onClick={recordDecision} disabled={!trimmedNote || update.isPending}>Registra</Button>
      </>}
    </DialogActions>
  </Dialog>
}
