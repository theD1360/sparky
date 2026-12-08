import React, { useRef, useState } from 'react';
import { Alert, Box, Button, IconButton, TextField, Tooltip, Typography } from '@mui/material';
import {
  Add as AddIcon,
  ArrowDownward as DownIcon,
  ArrowUpward as UpIcon,
  DeleteOutline as RemoveIcon,
} from '@mui/icons-material';
import { useUpdatePlan } from '../../query/hooks/usePlans';

// The same limits the server enforces (knowledge_graph/plans.py); the server has the last word.
export const LIMITS = { title: 120, goal: 2000, step: 300, steps: 50, section: 6000 };

const SECTIONS = [
  { name: 'approach', label: 'Approach' },
  { name: 'risks', label: 'Risks' },
  { name: 'success_criteria', label: 'Success criteria' },
];

/** Problems of an edit form, keyed by field (`steps` for the list as a whole, `step-<key>` for one step). */
export function validateEdit(form) {
  const errors = {};
  if (!form.title.trim()) errors.title = 'Give the plan a title.';
  else if (form.title.trim().length > LIMITS.title) errors.title = `At most ${LIMITS.title} characters.`;
  if (!form.goal.trim()) errors.goal = 'Say what done looks like.';
  else if (form.goal.trim().length > LIMITS.goal) errors.goal = `At most ${LIMITS.goal} characters.`;
  SECTIONS.forEach(({ name }) => {
    if (form[name].length > LIMITS.section) errors[name] = `At most ${LIMITS.section} characters.`;
  });
  const filled = form.steps.filter((s) => s.text.trim());
  if (filled.length === 0) errors.steps = 'A plan needs at least one step.';
  else if (filled.length > LIMITS.steps) errors.steps = `A plan has at most ${LIMITS.steps} steps.`;
  form.steps.forEach((s) => {
    if (s.text.trim().length > LIMITS.step) errors[`step-${s.key}`] = `At most ${LIMITS.step} characters. Split it into two steps.`;
  });
  return errors;
}

/** The PUT body: every field, the steps in order. A step that has an id keeps that step's progress. */
export function editBody(form) {
  return {
    title: form.title.trim(),
    goal: form.goal.trim(),
    approach: form.approach.trim(),
    risks: form.risks.trim(),
    success_criteria: form.success_criteria.trim(),
    steps: form.steps
      .filter((s) => s.text.trim())
      .map((s) => (s.id ? { id: s.id, text: s.text.trim() } : { text: s.text.trim() })),
  };
}

/**
 * The edit mode of the Plan tab: the plan's fields and its steps (edit the text, add, remove, move up or down),
 * Save and Cancel. Saving makes a new version of the plan and calls `onSaved(plan)` with it; the step progress of
 * steps that are kept stays. Everything typed here is sent as plain text and shown later through the safe Markdown
 * renderer.
 */
function PlanEditor({ plan, onCancel, onSaved }) {
  const update = useUpdatePlan();
  const counter = useRef(0);
  const nextKey = () => {
    counter.current += 1;
    return `k${counter.current}`;
  };
  const [form, setForm] = useState(() => ({
    title: plan.title || '',
    goal: plan.goal || '',
    approach: plan.approach || '',
    risks: plan.risks || '',
    success_criteria: plan.success_criteria || '',
    steps: (plan.steps || []).map((s) => ({ key: nextKey(), id: s.id, text: s.text })),
  }));
  const [touched, setTouched] = useState(false);
  const [problem, setProblem] = useState('');

  const errors = validateEdit(form);
  const invalid = Object.keys(errors).length > 0;
  const shown = (name) => (touched ? errors[name] : undefined);
  const set = (patch) => setForm((f) => ({ ...f, ...patch }));
  const setStep = (key, text) => setForm((f) => ({ ...f, steps: f.steps.map((s) => (s.key === key ? { ...s, text } : s)) }));
  const move = (index, delta) =>
    setForm((f) => {
      const steps = [...f.steps];
      const to = index + delta;
      if (to < 0 || to >= steps.length) return f;
      [steps[index], steps[to]] = [steps[to], steps[index]];
      return { ...f, steps };
    });
  const remove = (key) => setForm((f) => ({ ...f, steps: f.steps.filter((s) => s.key !== key) }));
  const add = () => setForm((f) => ({ ...f, steps: [...f.steps, { key: nextKey(), id: null, text: '' }] }));

  const save = async () => {
    setTouched(true);
    setProblem('');
    if (invalid) return;
    try {
      onSaved(await update.mutateAsync({ id: plan.id, body: editBody(form) }));
    } catch (e) {
      setProblem((e && (e.detail || e.message)) || 'Could not save the plan.');
    }
  };

  const busy = update.isPending;
  const progress = (plan.step_counts && (plan.step_counts.completed || 0) + (plan.step_counts.in_progress || 0)) || 0;

  return (
    <Box component="form" aria-label="Edit the plan" onSubmit={(e) => e.preventDefault()} sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Alert severity="info">
        Saving makes a new version of the plan. The earlier version stays in the version list.
        {progress > 0 ? ' Steps you keep (even reworded) keep their progress; a step you add starts pending.' : ''}
      </Alert>
      {problem && (
        <Alert severity="error" onClose={() => setProblem('')}>
          {problem}
        </Alert>
      )}
      <TextField
        label="Title"
        size="small"
        value={form.title}
        onChange={(e) => set({ title: e.target.value })}
        error={Boolean(shown('title'))}
        helperText={shown('title') || `${form.title.trim().length} of ${LIMITS.title}`}
        inputProps={{ maxLength: LIMITS.title * 2 }}
        fullWidth
      />
      <TextField
        label="Goal"
        size="small"
        multiline
        minRows={2}
        value={form.goal}
        onChange={(e) => set({ goal: e.target.value })}
        error={Boolean(shown('goal'))}
        helperText={shown('goal') || 'What done looks like. Markdown is fine.'}
        fullWidth
      />
      <Box component="fieldset" sx={{ border: 0, p: 0, m: 0, minWidth: 0 }}>
        <Typography component="legend" sx={{ fontSize: 14, fontWeight: 600, mb: 0.75 }}>
          Steps
        </Typography>
        {shown('steps') && (
          <Alert severity="error" sx={{ mb: 1 }}>
            {shown('steps')}
          </Alert>
        )}
        <Box component="ol" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
          {form.steps.map((step, index) => {
            const n = index + 1;
            return (
              <Box component="li" key={step.key} sx={{ display: 'flex', alignItems: 'flex-start', gap: 0.5 }}>
                <Typography sx={{ fontSize: 14, lineHeight: '40px', width: 24, flexShrink: 0, textAlign: 'right', color: 'text.muted' }}>
                  {`${n}.`}
                </Typography>
                <TextField
                  size="small"
                  multiline
                  value={step.text}
                  onChange={(e) => setStep(step.key, e.target.value)}
                  error={Boolean(shown(`step-${step.key}`))}
                  helperText={shown(`step-${step.key}`)}
                  inputProps={{ 'aria-label': `Step ${n}` }}
                  sx={{ flex: 1, minWidth: 0 }}
                />
                <Box sx={{ display: 'flex', flexShrink: 0 }}>
                  <Tooltip title="Move up">
                    <span>
                      <IconButton size="small" aria-label={`Move step ${n} up`} disabled={index === 0} onClick={() => move(index, -1)}>
                        <UpIcon fontSize="small" />
                      </IconButton>
                    </span>
                  </Tooltip>
                  <Tooltip title="Move down">
                    <span>
                      <IconButton size="small" aria-label={`Move step ${n} down`} disabled={index === form.steps.length - 1} onClick={() => move(index, 1)}>
                        <DownIcon fontSize="small" />
                      </IconButton>
                    </span>
                  </Tooltip>
                  <Tooltip title="Remove">
                    <IconButton size="small" aria-label={`Remove step ${n}`} onClick={() => remove(step.key)}>
                      <RemoveIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                </Box>
              </Box>
            );
          })}
        </Box>
        <Button size="small" startIcon={<AddIcon />} onClick={add} disabled={form.steps.length >= LIMITS.steps} sx={{ mt: 1 }}>
          Add step
        </Button>
      </Box>
      {SECTIONS.map(({ name, label }) => (
        <TextField
          key={name}
          label={label}
          size="small"
          multiline
          minRows={2}
          value={form[name]}
          onChange={(e) => set({ [name]: e.target.value })}
          error={Boolean(shown(name))}
          helperText={shown(name) || 'Optional. Markdown is fine.'}
          fullWidth
        />
      ))}
      <Box sx={{ display: 'flex', gap: 1 }}>
        <Button variant="contained" disabled={busy} onClick={save}>
          {busy ? 'Saving...' : 'Save'}
        </Button>
        <Button color="inherit" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </Box>
    </Box>
  );
}

export default PlanEditor;
