import { DateRangeOutlined } from '@mui/icons-material'
import {
  Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField, Typography,
} from '@mui/material'
import { useState } from 'react'
import { formatDateTime } from '../format'
import { apiPeriodParams, presetPeriod, romeCalendarDays, romeCalendarRange, type PeriodPreset } from '../period'

const presets = [
  ['all', 'Tutto'], ['today', 'Oggi'], ['yesterday', 'Ieri'], ['week', 'Ultimi 7 giorni'],
] as const

type DayRange = ReturnType<typeof romeCalendarDays>
type Draft = DayRange & { preset: PeriodPreset; edited: boolean }

function periodLabel(from: string | null, to: string | null, days: DayRange) {
  if (!from && !to) return 'Tutto'
  const wholeDays = romeCalendarRange(days.firstDay, days.lastDay)
  if (from && to && wholeDays
    && Date.parse(from) === Date.parse(wholeDays.from) && Date.parse(to) === Date.parse(wholeDays.to)) {
    const first = days.firstDay.split('-').reverse().join('/')
    const last = days.lastDay.split('-').reverse().join('/')
    return first === last ? first : `${first} – ${last}`
  }
  return [
    from && `dal ${formatDateTime(from)}`,
    to && `al ${formatDateTime(to)} (escluso)`,
  ].filter(Boolean).join(' ')
}

export function AlertPeriodDialog({ params, onChange }: {
  params: URLSearchParams
  onChange: (next: URLSearchParams) => void
}) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const applied = apiPeriodParams(params)
  const from = applied.get('from')
  const to = applied.get('to')
  const days = romeCalendarDays(from, to)
  const label = periodLabel(from, to, days)
  const range = draft && romeCalendarRange(draft.firstDay, draft.lastDay)
  const invalid = draft?.edited && draft.preset !== 'all' && !range

  function open() {
    const preset = presets.find(([key]) => key === params.get('period'))?.[0]
    setDraft({ ...days, preset: from || to ? preset ?? 'custom' : 'all', edited: false })
  }

  function selectPreset(preset: Exclude<PeriodPreset, 'custom'>) {
    const bounds = preset === 'all' ? { from: null, to: null } : presetPeriod(preset)
    setDraft({ ...romeCalendarDays(bounds.from, bounds.to), preset, edited: true })
  }

  function apply() {
    if (!draft || invalid) return
    if (draft.edited) {
      const next = new URLSearchParams(params)
      next.set('period', draft.preset)
      next.set('offset', '0')
      if (range) {
        next.set('from', range.from)
        next.set('to', range.to)
      } else {
        next.delete('from')
        next.delete('to')
      }
      onChange(next)
    }
    setDraft(null)
  }

  return <>
    <Button
      variant="outlined" startIcon={<DateRangeOutlined />} aria-haspopup="dialog"
      onClick={open} sx={{ textTransform: 'none' }}
    >
      Periodo · {label}
    </Button>
    <Dialog open={draft !== null} onClose={() => setDraft(null)} maxWidth="sm" fullWidth aria-labelledby="alert-period-title">
      <DialogTitle id="alert-period-title">Periodo della transazione</DialogTitle>
      {draft && <DialogContent dividers>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          I giorni selezionati sono inclusi, in ora italiana.
        </Typography>
        <Stack direction="row" gap={1} flexWrap="wrap" sx={{ mb: 2.5 }}>
          {presets.map(([value, name]) => <Button key={value} size="small"
            variant={draft.preset === value ? 'contained' : 'outlined'}
            aria-pressed={draft.preset === value} onClick={() => selectPreset(value)}
          >{name}</Button>)}
        </Stack>
        <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 2 }}>
          <TextField type="date" label="Dal giorno" value={draft.firstDay} size="small"
            slotProps={{ inputLabel: { shrink: true } }}
            onChange={(event) => setDraft({ ...draft, firstDay: event.target.value, preset: 'custom', edited: true })}
          />
          <TextField type="date" label="Al giorno" value={draft.lastDay} size="small"
            slotProps={{ inputLabel: { shrink: true } }}
            onChange={(event) => setDraft({ ...draft, lastDay: event.target.value, preset: 'custom', edited: true })}
          />
        </Box>
        {invalid && <Typography role="status" variant="body2" color="error" sx={{ mt: 1 }}>
          {draft.firstDay > draft.lastDay && draft.lastDay
            ? 'Il giorno finale deve coincidere o seguire quello iniziale.' : 'Inserisci entrambe le date valide.'}
        </Typography>}
      </DialogContent>}
      <DialogActions>
        <Button onClick={() => setDraft(null)}>Annulla</Button>
        <Button onClick={apply} variant="contained" disabled={Boolean(invalid)}>Applica</Button>
      </DialogActions>
    </Dialog>
  </>
}
