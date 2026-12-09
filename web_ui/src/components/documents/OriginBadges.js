import React from 'react';
import { Box, Chip, Tooltip } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { PlanStatusChip, planStatusLabel } from '../planning/PlanParts';

/** "Written by Sparky" (and "Unreviewed" in a warning tone) for documents Sparky saved; nothing for uploads. */
export function OriginBadges({ item }) {
  if (!item) return null;
  if (item.source === 'chat_upload') {
    return (
      <>
        <Chip size="small" variant="outlined" label="Chat attachment" />
        {item.kept === false && <Chip size="small" color="warning" variant="outlined" label="Not kept — deleted with its chat" />}
      </>
    );
  }
  if (item.source !== 'generated') return null;
  return (
    <>
      <Chip size="small" variant="outlined" label="Written by Sparky" />
      {item.kind === 'plan' ? (
        <PlanStatusChip status={item.plan_status || 'draft'} />
      ) : (
        item.reviewed === false && <Chip size="small" color="warning" variant="outlined" label="Unreviewed" />
      )}
    </>
  );
}

/** The single compact status for a list row or hit, or null (plain uploads have none). */
export function originLabel(item) {
  if (!item) return null;
  if (item.kind === 'plan') {
    const status = item.plan_status || 'draft';
    return { text: `Plan · ${planStatusLabel(status)}`, warn: status === 'draft', tip: status === 'draft' ? 'Not used as a source until you approve it' : undefined };
  }
  if (item.source === 'generated') {
    return item.reviewed === false ? { text: 'Sparky · Unreviewed', warn: true } : { text: 'Sparky' };
  }
  if (item.source === 'chat_upload') {
    return item.kept === false
      ? { text: 'Attachment · not kept', warn: true, tip: 'Deleted with its chat unless you keep it' }
      : { text: 'Attachment' };
  }
  return null;
}

/** One small tinted label (no outline) summarising where a document came from. */
export function OriginLabel({ item }) {
  const info = originLabel(item);
  if (!info) return null;
  const label = (
    <Box
      component="span"
      sx={(theme) => ({
        flexShrink: 0,
        whiteSpace: 'nowrap',
        fontSize: 11.5,
        lineHeight: 1,
        fontWeight: 500,
        px: 0.875,
        py: 0.5,
        borderRadius: '6px',
        color: info.warn ? 'warning.main' : 'text.muted',
        bgcolor: info.warn ? alpha(theme.palette.warning.main, 0.14) : 'surface.hover',
      })}
    >
      {info.text}
    </Box>
  );
  return info.tip ? <Tooltip title={info.tip}>{label}</Tooltip> : label;
}

export default OriginBadges;

/** A chip with the team's name for a document or collection a team shares; nothing for personal ones. */
export function TeamBadge({ item }) {
  if (!item || !item.team_id) return null;
  return <Chip size="small" color="primary" variant="outlined" label={`Team: ${item.team_name || 'team'}`} />;
}
