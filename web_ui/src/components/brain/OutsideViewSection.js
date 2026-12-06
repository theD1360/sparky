import React, { useState } from 'react';
import { Alert, Box, Button, Typography } from '@mui/material';
import { useOutsideView, useRunOutsideView } from '../../query/hooks/useBrain';
import { relativeTime } from '../../utils/relativeTime';

const HEADER =
  'A separate reviewer wrote these from recent chats without seeing Sparky’s views. They are a second opinion, not a measurement.';

/** Words for a "Run again" failure: the rate limit has its own sentence. */
export function runErrorMessage(error) {
  if (error && error.status === 429) return 'The outside view ran recently. Try again later.';
  return (error && (error.detail || error.message)) || 'Could not queue the outside view.';
}

function List({ title, items, empty, render }) {
  return (
    <Box component="section" aria-label={title} sx={{ mt: 1.5 }}>
      <Typography component="h3" sx={{ fontSize: 13, fontWeight: 600 }}>
        {title} <Box component="span" sx={{ color: 'text.muted', fontWeight: 400 }}>({items.length})</Box>
      </Typography>
      {items.length === 0 ? (
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{empty}</Typography>
      ) : (
        <Box component="ul" sx={{ m: 0, pl: 2.5, fontSize: 13 }}>
          {items.map((item, i) => (
            <li key={`${i}-${item.key}`}>{render(item)}</li>
          ))}
        </Box>
      )}
    </Box>
  );
}

/**
 * "Outside view": the latest run of the blind reviewer (when, how many chats) and its three lists, with a
 * "Run again" button that queues a new run. Collapsed until opened; nothing is fetched before that. Text only.
 */
function OutsideViewSection() {
  const [open, setOpen] = useState(false);
  const { data, isPending, isError, error, refetch } = useOutsideView(open);
  const run = useRunOutsideView();
  const [queued, setQueued] = useState(false);
  const info = data && data.run;

  const runAgain = async () => {
    setQueued(false);
    try {
      await run.mutateAsync();
      setQueued(true);
    } catch (e) {
      /* shown from run.error */
    }
  };

  return (
    <Box component="section" aria-label="Outside view" sx={{ borderBottom: 1, borderColor: 'border.default', px: { xs: 1.5, sm: 2 }, py: 0.75 }}>
      <Button size="small" onClick={() => setOpen((v) => !v)} aria-expanded={open} sx={{ textTransform: 'none' }}>
        {open ? 'Hide outside view' : 'Outside view'}
      </Button>
      {open && (
        <Box sx={{ pb: 1.5, maxHeight: 280, overflowY: 'auto' }}>
          <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{HEADER}</Typography>
          {isPending && <Typography sx={{ fontSize: 13 }}>Loading the outside view…</Typography>}
          {isError && (
            <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => refetch()}>Retry</Button>} sx={{ mt: 1 }}>
              {(error && (error.detail || error.message)) || 'Could not load the outside view.'}
            </Alert>
          )}
          {data && !info && (
            <Typography sx={{ fontSize: 13, mt: 1 }}>No outside view has been run yet.</Typography>
          )}
          {info && (
            <>
              <Typography sx={{ fontSize: 13, mt: 1 }}>
                {`Run ${relativeTime(info.created_at) || 'earlier'} from ${info.chat_count} recent ${info.chat_count === 1 ? 'chat' : 'chats'}.`}
              </Typography>
              {info.comparison_available ? (
                <>
                  <List
                    title="Matched"
                    items={info.matched.map((m) => ({ key: m.view.handle, ...m }))}
                    empty="Nothing matched yet."
                    render={(m) => `${m.observation.statement} (view ${m.view.handle})`}
                  />
                  <List
                    title="Unseen by Sparky"
                    items={info.unseen_by_you.map((o) => ({ key: o.statement, ...o }))}
                    empty="None."
                    render={(o) => o.statement}
                  />
                  <List
                    title="Unobserved"
                    items={info.unobserved.map((v) => ({ key: v.handle, ...v }))}
                    empty="None."
                    render={(v) => `${v.handle}: ${v.text}`}
                  />
                </>
              ) : (
                <List
                  title="Observations"
                  items={info.observations.map((o) => ({ key: o.statement, ...o }))}
                  empty="None."
                  render={(o) => o.statement}
                />
              )}
            </>
          )}
          <Box sx={{ mt: 1.5, display: 'flex', alignItems: 'center', gap: 1 }}>
            <Button size="small" variant="outlined" onClick={runAgain} disabled={run.isPending}>
              Run again
            </Button>
            {queued && (
              <Typography role="status" sx={{ fontSize: 13 }}>
                Queued. It takes a few minutes; open this again later.
              </Typography>
            )}
          </Box>
          {run.isError && (
            <Alert severity="warning" sx={{ mt: 1 }}>
              {runErrorMessage(run.error)}
            </Alert>
          )}
        </Box>
      )}
    </Box>
  );
}

export default OutsideViewSection;
