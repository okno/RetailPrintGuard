import { NotificationsActiveOutlined, NotificationsOffOutlined, VolumeUpOutlined } from '@mui/icons-material'
import {
  Alert, Box, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle,
  FormControlLabel, Stack, Switch, TextField, Typography,
} from '@mui/material'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { ApiError, scopedQueryKey } from '../api/client'
import { patternDuration, patternFields, saveBeeper, testBeeper, validField, type BeeperProfile } from '../beepers'
import { ErrorState } from './State'

const seconds = new Intl.NumberFormat('it-IT', { maximumFractionDigits: 1 })

interface BeeperProps {
  label: string
  profile: BeeperProfile
}

export function DeviceBeeper({ label, profile }: BeeperProps) {
  const [editing, setEditing] = useState<BeeperProfile | null>(null)
  const [saved, setSaved] = useState(false)
  return (
    <Box sx={{ mt: 2, pt: 2, borderTop: 1, borderColor: 'divider' }}>
      <Stack direction="row" spacing={1.5} alignItems="center" useFlexGap sx={{ flexWrap: 'wrap' }}>
        {profile.enabled ? <NotificationsActiveOutlined color="success" /> : <NotificationsOffOutlined color="disabled" />}
        <Box sx={{ flex: '1 1 155px' }}>
          <Typography variant="body2" fontWeight={700}>Beeper {profile.enabled ? 'attivo' : 'disattivato'}</Typography>
          <Typography variant="body2" color="text.secondary">
            {profile.count === 1 ? '1 suono' : `${profile.count} suoni`} da {profile.on_ms} ms
            {profile.count > 1 && ` · pausa ${profile.off_ms} ms`}
          </Typography>
        </Box>
        <Button size="small" variant="outlined" aria-label={`Configura beeper per ${label}`}
          onClick={() => { setSaved(false); setEditing(profile) }}>Configura beeper</Button>
      </Stack>
      {saved && <Alert severity="success" sx={{ mt: 1 }} onClose={() => setSaved(false)}>Impostazioni beeper salvate.</Alert>}
      {editing && <BeeperDialog label={label} profile={editing} onClose={(didSave) => {
        setEditing(null)
        setSaved(didSave)
      }} />}
    </Box>
  )
}

function BeeperDialog({ label, profile, onClose }: BeeperProps & { onClose: (saved: boolean) => void }) {
  const queryClient = useQueryClient()
  const queryKey = scopedQueryKey('beepers')
  const [enabled, setEnabled] = useState(profile.enabled)
  const [values, setValues] = useState({
    count: String(profile.count), on_ms: String(profile.on_ms), off_ms: String(profile.off_ms),
  })
  const [busy, setBusy] = useState<'test' | 'save' | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [tested, setTested] = useState(false)
  const [cooldown, setCooldown] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const pattern = { count: Number(values.count), on_ms: Number(values.on_ms), off_ms: Number(values.off_ms) }
  const valid = patternFields.every(field => validField(field, values[field.key]))
  const changed = enabled !== profile.enabled || patternFields.some(({ key }) => profile[key] !== pattern[key])
  const duration = patternDuration(pattern)
  const needsConfirmation = valid && duration > 10_000 && !confirmed
  const conflict = error instanceof ApiError && error.status === 409

  useEffect(() => {
    if (!cooldown) return
    const timer = window.setTimeout(() => setCooldown(false), 5000)
    return () => window.clearTimeout(timer)
  }, [cooldown])

  async function send(action: 'test' | 'save') {
    if (busy || !valid || (needsConfirmation && (action === 'test' || enabled))) return
    setBusy(action)
    setError(null)
    setTested(false)
    try {
      if (action === 'test') {
        setCooldown(true)
        const result = await testBeeper(profile.device_id, pattern)
        setTested(result.status === 'sent')
        return
      }
      const saved = await saveBeeper(profile, enabled, pattern)
      await queryClient.cancelQueries({ queryKey })
      queryClient.setQueryData<BeeperProfile[]>(queryKey, current =>
        current?.map(item => item.device_id === saved.device_id ? saved : item))
      onClose(true)
    } catch (reason) {
      setError(reason)
      if (reason instanceof ApiError && reason.status === 409) {
        void queryClient.invalidateQueries({ queryKey })
      }
    } finally {
      setBusy(null)
    }
  }

  return (
    <Dialog open fullWidth maxWidth="sm" onClose={() => { if (!busy) onClose(false) }}>
      <DialogTitle>Beeper · {label}</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={2.5}>
          <FormControlLabel label="Suona all’arrivo di una comanda" control={
            <Switch checked={enabled} disabled={!!busy} onChange={(_, checked) => setEnabled(checked)} />
          } />
          <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(3, 1fr)' }, gap: 2 }}>
            {patternFields.map(field => {
              const invalid = !validField(field, values[field.key])
              return <TextField key={field.key} type="number" size="small" label={field.label}
                value={values[field.key]} disabled={!!busy} error={invalid}
                helperText={invalid && field.step === 100 ? 'Da 0 a 25.500, a passi di 100' : field.hint}
                slotProps={{ htmlInput: { min: field.min, max: field.max, step: field.step, inputMode: 'numeric' } }}
                onChange={event => {
                  setValues({ ...values, [field.key]: event.target.value })
                  setTested(false)
                  setConfirmed(false)
                  if (!conflict) setError(null)
                }} />
            })}
          </Box>
          <Box>
            <Typography variant="body2" fontWeight={700} aria-live="polite">
              Durata stimata {valid ? `${seconds.format(duration / 1000)} s` : '—'}
            </Typography>
            <Typography variant="body2" color="text.secondary">Durata e pausa si regolano a passi di 100 ms.</Typography>
          </Box>
          {valid && duration > 10_000 && <Alert severity="warning">
            <FormControlLabel label="Confermo la sequenza superiore a 10 secondi" control={
              <Checkbox checked={confirmed} disabled={!!busy} onChange={(_, checked) => setConfirmed(checked)} />
            } />
          </Alert>}
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'center' }}>
            <Button variant="outlined" startIcon={<VolumeUpOutlined />} sx={{ flexShrink: 0 }}
              disabled={!!busy || cooldown || !valid || needsConfirmation} onClick={() => void send('test')}>
              {busy === 'test' ? 'Invio in corso…' : 'Prova beeper'}
            </Button>
            <Typography variant="body2" color="text.secondary">
              La prova usa i valori qui indicati, anche a beeper disattivato, senza salvare né stampare una comanda.
            </Typography>
          </Stack>
          {tested && <Alert severity="success">Comando di prova inviato alla stampante.</Alert>}
          {conflict ? <Alert severity="warning">Configurazione modificata da un altro utente. Chiudi e riapri per caricare i nuovi valori.</Alert>
            : !!error && <ErrorState error={error} />}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button disabled={!!busy} onClick={() => onClose(false)}>Chiudi</Button>
        <Button variant="contained" disabled={!!busy || !valid || !changed || conflict || (enabled && needsConfirmation)}
          onClick={() => void send('save')}>{busy === 'save' ? 'Salvataggio…' : 'Salva'}</Button>
      </DialogActions>
    </Dialog>
  )
}
