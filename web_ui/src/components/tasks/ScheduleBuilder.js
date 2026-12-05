import React, { useMemo } from 'react';
import { Autocomplete, Box, MenuItem, TextField, Typography } from '@mui/material';
import { PRESETS, WEEKDAYS, buildSchedule } from './scheduleModel';
import { formatDateTime } from './format';
import { useSchedulePreview } from '../../query/hooks/useScheduledTasks';

const MONTH_DAYS = Array.from({ length: 28 }, (_, i) => i + 1);

function timezones(current) {
  let list = [];
  try {
    list = Intl.supportedValuesOf('timeZone');
  } catch (error) {
    list = [];
  }
  const set = new Set(['UTC', ...list]);
  if (current) set.add(current);
  return Array.from(set);
}

const pad = (n) => String(n).padStart(2, '0');

/**
 * Schedule fields: a preset, the inputs it needs, the time zone, and the server's preview of the next
 * three runs. Controlled: `value` is the state from scheduleModel, `onChange(next)` gets the whole state.
 */
function ScheduleBuilder({ value, onChange }) {
  const set = (fields) => onChange({ ...value, ...fields });
  const zones = useMemo(() => timezones(value.timezone), [value.timezone]);
  const built = useMemo(() => buildSchedule(value), [value]);
  const preview = useSchedulePreview(built.schedule);

  const presets = value.preset === 'interval' ? [...PRESETS, { id: 'interval', label: 'Repeating interval' }] : PRESETS;
  const [hour, minute] = (value.time || '09:00').split(':');

  let previewNode = null;
  if (built.error) {
    previewNode = <Typography role="alert" sx={{ fontSize: 13, color: 'error.main' }}>{built.error}</Typography>;
  } else if (preview.isError) {
    const message = (preview.error && (preview.error.detail || preview.error.message)) || 'That schedule is not valid.';
    previewNode = <Typography role="alert" sx={{ fontSize: 13, color: 'error.main' }}>{message}</Typography>;
  } else if (preview.data) {
    previewNode = (
      <Box>
        {preview.data.human_schedule && (
          <Typography sx={{ fontSize: 13, fontWeight: 500 }}>{preview.data.human_schedule}</Typography>
        )}
        <Typography sx={{ fontSize: 12, color: 'text.muted', mt: 0.5 }}>Next runs</Typography>
        <Box component="ul" sx={{ m: 0, pl: 2.5, fontSize: 13, color: 'text.secondary' }}>
          {(preview.data.next_runs || []).map((iso) => (
            <li key={iso}>{formatDateTime(iso, value.timezone)}</li>
          ))}
        </Box>
      </Box>
    );
  } else if (preview.isFetching || preview.pending) {
    previewNode = <Typography sx={{ fontSize: 13, color: 'text.muted' }}>Checking the schedule…</Typography>;
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <TextField select label="Repeats" size="small" fullWidth value={value.preset} onChange={(e) => set({ preset: e.target.value })}>
        {presets.map((p) => (
          <MenuItem key={p.id} value={p.id}>{p.label}</MenuItem>
        ))}
      </TextField>

      {value.preset === 'interval' && (
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
          This task repeats at a fixed interval. Pick another option to change it to a clock schedule.
        </Typography>
      )}

      {value.preset === 'weekly' && (
        <TextField select label="Day of the week" size="small" fullWidth value={value.weekday} onChange={(e) => set({ weekday: Number(e.target.value) })}>
          {WEEKDAYS.map((name, i) => (
            <MenuItem key={name} value={i}>{name}</MenuItem>
          ))}
        </TextField>
      )}

      {value.preset === 'monthly' && (
        <TextField select label="Day of the month" size="small" fullWidth value={value.monthDay} onChange={(e) => set({ monthDay: Number(e.target.value) })} helperText="Days 29 to 31 are left out so every month has the day.">
          {MONTH_DAYS.map((d) => (
            <MenuItem key={d} value={d}>{d}</MenuItem>
          ))}
        </TextField>
      )}

      {['daily', 'weekdays', 'weekly', 'monthly'].includes(value.preset) && (
        <TextField
          label="Time"
          type="time"
          size="small"
          fullWidth
          value={value.time}
          onChange={(e) => set({ time: e.target.value })}
          slotProps={{ inputLabel: { shrink: true } }}
        />
      )}

      {value.preset === 'hourly' && (
        <TextField
          label="Minutes past the hour"
          type="number"
          size="small"
          fullWidth
          value={Number(minute)}
          onChange={(e) => {
            const m = Math.max(0, Math.min(59, Number(e.target.value) || 0));
            set({ time: `${hour || '00'}:${pad(m)}` });
          }}
          slotProps={{ htmlInput: { min: 0, max: 59 } }}
        />
      )}

      {value.preset === 'once' && (
        <TextField
          label="Date and time"
          type="datetime-local"
          size="small"
          fullWidth
          value={value.onceAt}
          onChange={(e) => set({ onceAt: e.target.value })}
          slotProps={{ inputLabel: { shrink: true } }}
        />
      )}

      {value.preset === 'custom' && (
        <TextField
          label="Cron expression"
          size="small"
          fullWidth
          value={value.cron}
          onChange={(e) => set({ cron: e.target.value })}
          placeholder="0 9 * * 1-5"
          helperText="Five fields: minute, hour, day of month, month, day of week."
          slotProps={{ htmlInput: { spellCheck: false, autoCapitalize: 'off', style: { fontFamily: 'var(--sp-font-mono)' } } }}
        />
      )}

      <Autocomplete
        size="small"
        disableClearable
        options={zones}
        value={value.timezone}
        onChange={(e, tz) => set({ timezone: tz })}
        renderInput={(params) => <TextField {...params} label="Time zone" />}
      />

      <Box aria-live="polite" sx={{ minHeight: 40 }}>{previewNode}</Box>
    </Box>
  );
}

export default ScheduleBuilder;
