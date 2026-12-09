import React, { useState } from 'react';
import {
  Box,
  Button,
  IconButton,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import { Block as BlockIcon, ContentCopy as CopyIcon, LinkOutlined as LinkIcon } from '@mui/icons-material';
import { copyText } from '../chat/clipboard';
import { EmptyState, StatusDot, surfaceSx, tableHeadSx } from '../admin/adminUi';

export const STATUS_LABELS = { active: 'Active', expired: 'Expired', revoked: 'Revoked', used_up: 'Used up' };
const STATUS_TONES = { active: 'success', expired: 'neutral', revoked: 'danger', used_up: 'neutral' };

/** The absolute URL of an invite link (the API returns the path). */
export const inviteUrl = (link) => `${window.location.origin}${link}`;

export const formatDate = (iso) => {
  if (!iso) return '';
  const d = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
};

/** The link of a new invite, shown once with a copy button. */
export function InviteLink({ link }) {
  const [copied, setCopied] = useState(false);
  const url = inviteUrl(link);
  const copy = async () => {
    if (await copyText(url)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };
  return (
    <Box>
      <Typography sx={{ fontSize: 14, mb: 1 }}>
        Copy this link now. For safety it is shown only once and cannot be recovered later.
      </Typography>
      <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
        <TextField
          size="small"
          fullWidth
          value={url}
          slotProps={{ htmlInput: { readOnly: true, 'aria-label': 'Invitation link', onFocus: (e) => e.target.select() } }}
        />
        <Button variant="contained" startIcon={<CopyIcon />} onClick={copy}>
          {copied ? 'Copied' : 'Copy link'}
        </Button>
      </Box>
    </Box>
  );
}

/** A table of invitations with status and a revoke action. `showTeam` adds the team column. */
export function InvitesTable({
  invites,
  onRevoke,
  showTeam = false,
  label = 'Invitations',
  bare = false,
  emptyTitle = 'No open invitations',
  emptyText = 'Create an invitation link to let people join.',
  emptyAction = null,
}) {
  if (invites.length === 0) {
    return (
      <Box sx={bare ? undefined : surfaceSx}>
        <EmptyState icon={LinkIcon} title={emptyTitle} action={emptyAction}>
          {emptyText}
        </EmptyState>
      </Box>
    );
  }
  return (
    <TableContainer sx={bare ? undefined : { ...surfaceSx, overflowX: 'auto' }}>
      <Table sx={{ minWidth: 640, ...tableHeadSx }} aria-label={label}>
        <TableHead>
          <TableRow>
            <TableCell>Status</TableCell>
            {showTeam ? <TableCell>Team</TableCell> : null}
            <TableCell>Gives</TableCell>
            <TableCell>Uses</TableCell>
            <TableCell>Expires</TableCell>
            <TableCell>Note</TableCell>
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {(
            invites.map((invite) => (
              <TableRow key={invite.id}>
                <TableCell>
                  <StatusDot tone={STATUS_TONES[invite.status] || 'neutral'}>{STATUS_LABELS[invite.status] || invite.status}</StatusDot>
                </TableCell>
                {showTeam ? <TableCell>{invite.team_name || '-'}</TableCell> : null}
                <TableCell>
                  <Typography sx={{ fontSize: 13 }}>
                    {[invite.team_role_name ? `${invite.team_role_name} in team` : null, invite.site_role !== 'user' || !invite.team_id ? `${invite.site_role} on server` : null]
                      .filter(Boolean)
                      .join(', ')}
                  </Typography>
                </TableCell>
                <TableCell>
                  {invite.uses}
                  {invite.max_uses ? ` / ${invite.max_uses}` : ''}
                </TableCell>
                <TableCell>{formatDate(invite.expires_at)}</TableCell>
                <TableCell sx={{ maxWidth: 200 }}>
                  <Typography noWrap sx={{ fontSize: 13 }}>
                    {invite.note || ''}
                  </Typography>
                </TableCell>
                <TableCell align="right">
                  <Tooltip title={invite.status === 'active' ? 'Revoke' : 'Only active invitations can be revoked'}>
                    <span>
                      <IconButton
                        aria-label={`Revoke invitation ${invite.note || invite.id}`}
                        color="error"
                        disabled={invite.status !== 'active'}
                        onClick={() => onRevoke(invite)}
                      >
                        <BlockIcon fontSize="small" />
                      </IconButton>
                    </span>
                  </Tooltip>
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </TableContainer>
  );
}
