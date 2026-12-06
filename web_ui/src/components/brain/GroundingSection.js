import React, { useState } from 'react';
import { Alert, Box, Button, Typography } from '@mui/material';
import { useGrounding } from '../../query/hooks/useBrain';

const EXPLANATION =
  'Written by the runtime from string matching. It shows whether the commit hashes, file paths, ids and URLs in Sparky’s replies were found in a tool result, your message, earlier in the chat or its context; not whether what it said about them was right.';

const CLASS_LABELS = [
  ['tool', 'tool result'],
  ['user', 'your message'],
  ['earlier', 'earlier in the chat'],
  ['prompt', 'its context'],
  ['none', 'nowhere'],
];

/** "12%" for a 0-1 rate, "n/a" when there was nothing to rate. */
export function percent(rate) {
  return rate === null || rate === undefined ? 'n/a' : `${Math.round(rate * 100)}%`;
}

function SplitLine({ label, split }) {
  return (
    <Typography sx={{ fontSize: 13 }}>
      {`${label}: ${split.turns} ${split.turns === 1 ? 'turn' : 'turns'}, ${split.identifiers} identifiers, ${split.none} found nowhere (${percent(split.none_rate)})`}
    </Typography>
  );
}

/**
 * "Grounding": how many of the identifiers Sparky cited were found in a tool result, the rate of those found
 * nowhere, and the recent ones found nowhere. Collapsed until opened; nothing is fetched before that. Text only.
 */
function GroundingSection() {
  const [open, setOpen] = useState(false);
  const { data, isPending, isError, error, refetch } = useGrounding(open);

  return (
    <Box component="section" aria-label="Grounding" sx={{ borderBottom: 1, borderColor: 'border.default', px: { xs: 1.5, sm: 2 }, py: 0.75 }}>
      <Button size="small" onClick={() => setOpen((v) => !v)} aria-expanded={open} sx={{ textTransform: 'none' }}>
        {open ? 'Hide grounding' : 'Grounding'}
      </Button>
      {open && (
        <Box sx={{ pb: 1.5, maxHeight: 280, overflowY: 'auto' }}>
          <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{EXPLANATION}</Typography>
          {isPending && <Typography sx={{ fontSize: 13 }}>Loading the grounding record…</Typography>}
          {isError && (
            <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => refetch()}>Retry</Button>} sx={{ mt: 1 }}>
              {(error && (error.detail || error.message)) || 'Could not load the grounding record.'}
            </Alert>
          )}
          {data && data.turns === 0 && (
            <Typography sx={{ fontSize: 13, mt: 1 }}>No turns have been recorded yet.</Typography>
          )}
          {data && data.turns > 0 && (
            <>
              <Typography sx={{ fontSize: 13, mt: 1 }}>
                {`Last ${data.days} days: ${data.turns} turns recorded, ${data.turns_with_identifiers} with at least one identifier.`}
              </Typography>
              <Typography sx={{ fontSize: 13 }}>
                {`Identifiers cited: ${data.identifiers}. Found nowhere: ${percent(data.none_rate)}.`}
              </Typography>
              <Box component="ul" aria-label="Where identifiers were found" sx={{ m: 0, pl: 2.5, fontSize: 13 }}>
                {CLASS_LABELS.map(([key, label]) => (
                  <li key={key}>{`${label}: ${data.classes[key]}`}</li>
                ))}
              </Box>
              <SplitLine label="Turns without tool calls" split={data.without_tool_calls} />
              <SplitLine label="Turns with tool calls" split={data.with_tool_calls} />
              <Box component="section" aria-label="Recent ungrounded identifiers" sx={{ mt: 1.5 }}>
                <Typography component="h3" sx={{ fontSize: 13, fontWeight: 600 }}>
                  Recent identifiers found nowhere
                </Typography>
                {data.recent_none.length === 0 ? (
                  <Typography sx={{ fontSize: 13, color: 'text.muted' }}>None.</Typography>
                ) : (
                  <Box component="ul" sx={{ m: 0, pl: 2.5, fontSize: 13 }}>
                    {data.recent_none.map((item, i) => (
                      <li key={`${i}-${item.text}`}>{`${item.date}, ${item.chat}: ${item.text}`}</li>
                    ))}
                  </Box>
                )}
              </Box>
            </>
          )}
        </Box>
      )}
    </Box>
  );
}

export default GroundingSection;
