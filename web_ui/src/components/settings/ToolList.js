import React from 'react';
import { Box } from '@mui/material';

/** "1 tool" / "42 tools". */
export const toolCount = (n) => `${n} ${n === 1 ? 'tool' : 'tools'}`;

/** A compact list of tools: name in monospace, description muted on the same line (full text in the title). */
export default function ToolList({ tools, label }) {
  if (!tools || tools.length === 0) return null;
  return (
    <Box component="ul" aria-label={label} sx={{ listStyle: 'none', m: 0, p: 0, py: 0.5 }}>
      {tools.map((tool) => (
        <Box
          component="li"
          key={tool.name}
          title={tool.description ? `${tool.name} — ${tool.description}` : tool.name}
          sx={{ display: 'flex', alignItems: 'baseline', gap: 1, py: 0.5, minWidth: 0 }}
        >
          <Box
            component="code"
            sx={{
              fontFamily: 'fontFamilyMono',
              fontSize: 13,
              flex: '0 1 auto',
              maxWidth: '55%',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {tool.name}
          </Box>
          {tool.description ? (
            <Box
              component="span"
              sx={{
                fontSize: 13,
                color: 'text.muted',
                flex: '1 1 0',
                minWidth: 0,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {tool.description}
            </Box>
          ) : null}
        </Box>
      ))}
    </Box>
  );
}
