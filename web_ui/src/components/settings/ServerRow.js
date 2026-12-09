import React, { useState } from 'react';
import { Box, Collapse, IconButton, ButtonBase, Menu, MenuItem, Typography } from '@mui/material';
import {
  ExpandMore as ExpandMoreIcon,
  MoreVert as MoreVertIcon,
} from '@mui/icons-material';
import ToolList, { toolCount } from './ToolList';

const STATUS_LABEL = { connected: 'Connected', failed: 'Failed', not_loaded: 'Not loaded' };

const visuallyHidden = {
  position: 'absolute',
  width: 1,
  height: 1,
  overflow: 'hidden',
  clip: 'rect(0 0 0 0)',
  whiteSpace: 'nowrap',
};

/** 8px status dot with an accessible label. Unknown status (older server) renders nothing. */
export function StatusDot({ status }) {
  if (!STATUS_LABEL[status]) return <Box component="span" sx={{ width: 8, flex: 'none' }} />;
  const sx =
    status === 'connected'
      ? { bgcolor: 'success.main' }
      : status === 'failed'
        ? { bgcolor: 'error.main' }
        : { border: 1.5, borderColor: 'text.muted', boxSizing: 'border-box' };
  return (
    <Box
      component="span"
      sx={{ display: 'block', position: 'relative', width: 8, height: 8, borderRadius: '50%', flex: 'none', ...sx }}
    >
      <Box component="span" sx={visuallyHidden}>
        {STATUS_LABEL[status]}
      </Box>
    </Box>
  );
}

function Summary({ server }) {
  const tools = server.tools || [];
  if (server.status === 'failed') {
    return <Typography sx={{ fontSize: 13, color: 'error.main' }}>Failed</Typography>;
  }
  if (server.status === 'not_loaded') {
    return <Typography sx={{ fontSize: 13, color: 'text.muted' }}>Not loaded</Typography>;
  }
  if (server.status === 'connected') {
    return <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{toolCount(tools.length)}</Typography>;
  }
  return null;
}

/**
 * One MCP server: status dot, name, description, tool count. Click to expand the tool list (or the error).
 * Personal servers (`onEdit`/`onRemove`) get an options menu; system servers say "Always on"; a server
 * shared by a team (`team`, its name) says where it comes from and is read-only here.
 */
export default function ServerRow({ server, system = false, team = '', onEdit, onRemove, disabled = false }) {
  const [open, setOpen] = useState(false);
  const [anchor, setAnchor] = useState(null);
  const tools = server.tools || [];
  const failed = server.status === 'failed';
  const expandable = failed ? Boolean(server.error) : tools.length > 0;
  const subtitle =
    server.description || (server.transport === 'stdio' ? 'Built-in stdio server' : server.url || 'Remote');

  const body = (
    <>
      <Box sx={{ mt: 0.75 }}>
        <StatusDot status={server.status} />
      </Box>
      <Box sx={{ flex: 1, minWidth: 0, textAlign: 'left' }}>
        <Typography sx={{ fontSize: 15, fontWeight: 500, lineHeight: 1.4 }} noWrap>
          {server.name}
        </Typography>
        <Typography sx={{ fontSize: 13, color: 'text.muted', lineHeight: 1.45 }} noWrap title={subtitle}>
          {subtitle}
        </Typography>
      </Box>
      <Box sx={{ textAlign: 'right', flex: 'none' }}>
        <Summary server={server} />
        {system ? (
          <Typography sx={{ fontSize: 12, color: 'text.muted' }}>Always on</Typography>
        ) : null}
        {team ? <Typography sx={{ fontSize: 12, color: 'text.muted' }}>{`Team: ${team}`}</Typography> : null}
      </Box>
      {expandable ? (
        <ExpandMoreIcon
          fontSize="small"
          sx={{
            color: 'text.muted',
            transform: open ? 'rotate(180deg)' : 'none',
            transition: 'transform 150ms',
          }}
        />
      ) : null}
    </>
  );
  const rowSx = { display: 'flex', alignItems: 'flex-start', gap: 1.5, width: '100%', py: 1.5, minWidth: 0 };

  return (
    <Box sx={{ borderBottom: 1, borderColor: 'border.default' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
        {expandable ? (
          <ButtonBase
            aria-expanded={open}
            aria-label={`${server.name}, ${open ? 'collapse' : 'expand'} details`}
            onClick={() => setOpen((v) => !v)}
            sx={{
              ...rowSx,
              borderRadius: 1,
              '&:hover': { bgcolor: 'surface.hover' },
              '&.Mui-focusVisible': { outline: 2, outlineStyle: 'solid', outlineColor: 'text.primary' },
            }}
          >
            {body}
          </ButtonBase>
        ) : (
          <Box sx={rowSx}>{body}</Box>
        )}
        {onEdit || onRemove ? (
          <>
            <IconButton
              size="small"
              aria-label={`Options for ${server.name}`}
              aria-haspopup="menu"
              disabled={disabled}
              onClick={(e) => setAnchor(e.currentTarget)}
            >
              <MoreVertIcon fontSize="small" />
            </IconButton>
            <Menu anchorEl={anchor} open={Boolean(anchor)} onClose={() => setAnchor(null)}>
              <MenuItem
                onClick={() => {
                  setAnchor(null);
                  onEdit(server);
                }}
              >
                Edit
              </MenuItem>
              <MenuItem
                sx={{ color: 'error.main' }}
                onClick={() => {
                  setAnchor(null);
                  onRemove(server);
                }}
              >
                Remove
              </MenuItem>
            </Menu>
          </>
        ) : null}
      </Box>
      <Collapse in={open && expandable} unmountOnExit>
        <Box sx={{ pl: 2.5, pb: 1.5 }}>
          {failed ? (
            <Box
              role="alert"
              sx={{
                fontSize: 13,
                p: 1.25,
                borderRadius: 1,
                color: 'error.main',
                bgcolor: (t) => `${t.palette.error.main}14`,
                overflowWrap: 'anywhere',
              }}
            >
              {server.error}
            </Box>
          ) : (
            <ToolList tools={tools} label={`Tools of ${server.name}`} />
          )}
        </Box>
      </Collapse>
    </Box>
  );
}
