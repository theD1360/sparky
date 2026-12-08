import React, { useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Autocomplete,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  FormLabel,
  Radio,
  RadioGroup,
  TextField,
  useMediaQuery,
} from '@mui/material';
import ScheduleBuilder from './ScheduleBuilder';
import { buildSchedule, defaultScheduleState, stateFromSchedule } from './scheduleModel';
import { useModels } from '../../query/hooks/useModels';
import { useCreateScheduledTask, useUpdateScheduledTask } from '../../query/hooks/useScheduledTasks';

export const MAX_PROMPT_CHARS = 8000;
/** A task whose prompt is the plan command runs a saved plan unattended. */
const isPlanRun = (prompt) => /^\s*\/execute[-_]plan\b/.test(prompt || '');
const DEFAULT_MODEL = { id: '', label: 'Default model' };

function initialForm(task, prefill) {
  if (task) {
    return {
      name: task.name || '',
      prompt: task.prompt || '',
      schedule: stateFromSchedule(task.schedule),
      model: task.model || '',
      chatMode: task.chat_mode || 'fresh',
    };
  }
  const p = prefill || {};
  return {
    name: p.name || '',
    prompt: p.prompt || '',
    schedule: defaultScheduleState(p.schedule || {}),
    model: '',
    chatMode: 'fresh',
  };
}

/**
 * The PATCH body of an edit: only what the user changed. `enabled` is never sent (pausing and resuming
 * have their own endpoints; a stale value must not undo them), and `schedule` only when the builder state
 * differs from the task's, so renaming a finished one-time task does not re-validate its past time.
 */
export function changedFields(task, form, schedule) {
  const initial = initialForm(task);
  const patch = {};
  if (form.name.trim() !== initial.name) patch.name = form.name.trim();
  if (form.prompt.trim() !== initial.prompt.trim()) patch.prompt = form.prompt.trim();
  if (JSON.stringify(form.schedule) !== JSON.stringify(initial.schedule)) patch.schedule = schedule;
  if (form.model !== initial.model) patch.model = form.model || null;
  if (form.chatMode !== initial.chatMode) patch.chat_mode = form.chatMode;
  return patch;
}

/**
 * Create or edit a task. `task` edits it; otherwise `prefill` ({ name, prompt, schedule: partial builder
 * state }) seeds a new one. Closes itself through `onClose` after a successful save.
 */
function TaskDialog({ open, task, prefill, onClose, onSaved }) {
  const fullScreen = useMediaQuery((theme) => theme.breakpoints.down('sm'));
  const { models } = useModels();
  const create = useCreateScheduledTask();
  const update = useUpdateScheduledTask();
  const [form, setForm] = useState(() => initialForm(task, prefill));
  const [error, setError] = useState('');
  const [touched, setTouched] = useState(false);

  // Each time the dialog opens it starts from the task or prefill it was given.
  useEffect(() => {
    if (open) {
      setForm(initialForm(task, prefill));
      setError('');
      setTouched(false);
    }
  }, [open, task, prefill]);

  const options = useMemo(
    () => [DEFAULT_MODEL, ...models.map((m) => ({ id: m.id, label: m.display_name || m.id }))],
    [models]
  );
  const selected = options.find((o) => o.id === form.model) || (form.model ? { id: form.model, label: form.model } : DEFAULT_MODEL);

  const set = (fields) => setForm((f) => ({ ...f, ...fields }));
  const built = buildSchedule(form.schedule);
  const nameError = touched && !form.name.trim() ? 'Give the task a name.' : '';
  const promptError = touched && !form.prompt.trim() ? 'Write what Sparky should do.' : '';
  const busy = create.isPending || update.isPending;

  const submit = async (event) => {
    event.preventDefault();
    setTouched(true);
    setError('');
    // An untouched schedule is not re-validated: a finished one-time task keeps its past time.
    const scheduleChanged = !task || JSON.stringify(form.schedule) !== JSON.stringify(initialForm(task).schedule);
    if (!form.name.trim() || !form.prompt.trim() || (scheduleChanged && built.error)) return;
    const spec = task ? changedFields(task, form, built.schedule) : {
      name: form.name.trim(),
      prompt: form.prompt.trim(),
      schedule: built.schedule,
      enabled: true,
      model: form.model || null,
      chat_mode: form.chatMode,
    };
    try {
      if (task && Object.keys(spec).length === 0) {
        onClose();
        return;
      }
      const saved = task ? await update.mutateAsync({ id: task.id, spec }) : await create.mutateAsync(spec);
      if (onSaved) onSaved(saved);
      onClose();
    } catch (e) {
      setError((e && (e.detail || e.message)) || 'Could not save the task.');
    }
  };

  return (
    <Dialog
      open={open}
      onClose={busy ? undefined : onClose}
      fullScreen={fullScreen}
      fullWidth
      maxWidth="sm"
      aria-labelledby="task-dialog-title"
    >
      <form onSubmit={submit} noValidate>
        <DialogTitle id="task-dialog-title">{task ? 'Edit task' : 'New task'}</DialogTitle>
        <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2, pt: '8px !important' }}>
          {error && <Alert severity="error">{error}</Alert>}
          <TextField
            label="Name"
            size="small"
            fullWidth
            required
            autoFocus
            value={form.name}
            onChange={(e) => set({ name: e.target.value })}
            error={Boolean(nameError)}
            helperText={nameError}
            slotProps={{ htmlInput: { maxLength: 120 } }}
          />
          <TextField
            label="What should Sparky do?"
            size="small"
            fullWidth
            required
            multiline
            minRows={3}
            maxRows={10}
            value={form.prompt}
            onChange={(e) => set({ prompt: e.target.value })}
            error={Boolean(promptError)}
            helperText={
              promptError ||
              (isPlanRun(form.prompt)
                ? 'Runs an approved plan with nobody to approve anything. A draft plan is not run. '
                : '') + `${form.prompt.length} of ${MAX_PROMPT_CHARS}`
            }
            slotProps={{ htmlInput: { maxLength: MAX_PROMPT_CHARS } }}
          />
          <ScheduleBuilder value={form.schedule} onChange={(schedule) => set({ schedule })} />
          <Autocomplete
            size="small"
            disableClearable
            options={options}
            value={selected}
            isOptionEqualToValue={(a, b) => a.id === b.id}
            getOptionLabel={(o) => o.label}
            onChange={(e, o) => set({ model: o.id })}
            renderInput={(params) => <TextField {...params} label="Model" />}
          />
          <FormControl>
            <FormLabel id="task-chat-mode-label" sx={{ fontSize: 13 }}>Where results go</FormLabel>
            <RadioGroup
              aria-labelledby="task-chat-mode-label"
              value={form.chatMode}
              onChange={(e) => set({ chatMode: e.target.value })}
            >
              <FormControlLabel value="fresh" control={<Radio />} label="A new chat for each run" />
              <FormControlLabel value="continue" control={<Radio />} label="Keep adding to the same chat" />
            </RadioGroup>
          </FormControl>
        </DialogContent>
        <DialogActions>
          <Button variant="outlined" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={busy}>
            {busy ? 'Saving…' : task ? 'Save' : 'Create task'}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}

export default TaskDialog;
