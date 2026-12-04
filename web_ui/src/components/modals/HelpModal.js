import React, { useState } from 'react';
import {
  Box,
  Collapse,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  Button,
  Typography,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import {
  Close as CloseIcon,
  ExpandMore as ExpandMoreIcon,
  ExpandLess as ExpandLessIcon,
} from '@mui/icons-material';
import { useAuth } from '../auth/AuthProvider';

/** Small bordered key cap. */
function Kbd({ children, wide }) {
  const theme = useTheme();
  return (
    <Box
      component="kbd"
      sx={{
        display: 'inline-block',
        flex: 'none',
        minWidth: wide ? 76 : undefined,
        textAlign: 'center',
        fontFamily: theme.typography.fontFamilyMono,
        fontSize: 12,
        lineHeight: 1.5,
        color: 'text.secondary',
        border: 1,
        borderColor: 'border.strong',
        borderRadius: '6px',
        px: 1,
        py: '2px',
      }}
    >
      {children}
    </Box>
  );
}

function Keys({ keys }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
      {keys.map((k, i) =>
        k === 'or' ? (
          <Typography key={i} component="span" sx={{ fontSize: 13, color: 'text.muted' }}>
            or
          </Typography>
        ) : (
          <Kbd key={i}>{k}</Kbd>
        )
      )}
    </Box>
  );
}

function Code({ children }) {
  const theme = useTheme();
  return (
    <Box component="span" sx={{ fontFamily: theme.typography.fontFamilyMono, fontSize: 13 }}>
      {children}
    </Box>
  );
}

/** Collapsible data-driven section. */
function Section({ title, count, children }) {
  const [open, setOpen] = useState(false);
  return (
    <Box sx={{ borderTop: 1, borderColor: 'border.default' }}>
      <Box
        component="button"
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        sx={{
          width: '100%',
          minHeight: 48,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          border: 0,
          bgcolor: 'transparent',
          color: 'text.primary',
          font: 'inherit',
          fontSize: 14,
          cursor: 'pointer',
          px: 0,
          textAlign: 'left',
        }}
      >
        <span>
          {title}
          {count !== undefined && (
            <Box component="span" sx={{ color: 'text.muted', ml: 1, fontSize: 13 }}>
              {count}
            </Box>
          )}
        </span>
        {open ? (
          <ExpandLessIcon fontSize="small" sx={{ color: 'text.muted' }} />
        ) : (
          <ExpandMoreIcon fontSize="small" sx={{ color: 'text.muted' }} />
        )}
      </Box>
      <Collapse in={open} unmountOnExit>
        <Box sx={{ pb: 2 }}>{children}</Box>
      </Collapse>
    </Box>
  );
}

function ItemList({ items, empty }) {
  if (!items || items.length === 0) {
    return (
      <Typography sx={{ fontSize: 14, color: 'text.muted' }}>{empty}</Typography>
    );
  }
  return (
    <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 1 }}>
      {items}
    </Box>
  );
}

function HelpModal({ isOpen, onClose, resources, prompts, toolUses }) {
  const theme = useTheme();
  const { user } = useAuth();

  // The admin shortcut is shown to everyone unless we can tell the user is not an admin.
  const knownNonAdmin = Boolean(user && Array.isArray(user.roles) && !user.roles.includes('admin'));

  const shortcuts = [
    { label: 'Send message', keys: ['Enter', 'or', 'Ctrl+S'] },
    { label: 'New line in a message', keys: ['Shift+Enter'] },
    { label: 'Open help', keys: ['Ctrl+H'] },
    ...(knownNonAdmin ? [] : [{ label: 'Open the admin dashboard', keys: ['Ctrl+Shift+A'] }]),
    { label: 'Close a dialog or menu', keys: ['Esc'] },
    { label: 'Move through suggestions', keys: ['↑', '↓'] },
  ];

  const mono = { fontFamily: theme.typography.fontFamilyMono, fontSize: 13 };

  const promptItems = (prompts || []).slice(0, 5).map((prompt, index) => (
    <li key={index}>
      <Typography component="span" sx={{ ...mono, color: 'text.primary' }}>
        /{prompt.name}
      </Typography>
      {prompt.description && (
        <Typography component="span" sx={{ fontSize: 14, color: 'text.muted' }}>
          {' '}
          {prompt.description}
        </Typography>
      )}
    </li>
  ));
  if (prompts && prompts.length > 5) {
    promptItems.push(
      <li key="more">
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>and {prompts.length - 5} more</Typography>
      </li>
    );
  }

  const resourceItems = (resources || []).slice(0, 5).map((resource, index) => (
    <li key={index}>
      <Typography component="span" sx={{ ...mono, color: 'text.primary', overflowWrap: 'anywhere' }}>
        @{resource.uri}
      </Typography>
      {resource.description && (
        <Typography component="span" sx={{ fontSize: 14, color: 'text.muted' }}>
          {' '}
          {resource.description}
        </Typography>
      )}
    </li>
  ));
  if (resources && resources.length > 5) {
    resourceItems.push(
      <li key="more">
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>and {resources.length - 5} more</Typography>
      </li>
    );
  }

  const toolItems = (toolUses || [])
    .slice(-5)
    .reverse()
    .map((toolUse, index) => (
      <li key={index}>
        <Typography component="span" sx={{ ...mono, color: 'text.primary' }}>
          {toolUse.name}
        </Typography>
        {toolUse.args && (
          <Typography component="span" sx={{ ...mono, color: 'text.muted', overflowWrap: 'anywhere' }}>
            {' '}
            {JSON.stringify(toolUse.args).substring(0, 50)}...
          </Typography>
        )}
      </li>
    ));

  const tips = [
    { key: '/', text: <>Type <Code>/</Code> to see the prompts available as slash commands</> },
    { key: '@', text: <>Type <Code>@</Code> to reference a resource in your message</> },
    {
      key: '/research',
      text: (
        <>
          Start a message with <Code>/research &lt;question&gt;</Code> for a cited research report, or
          turn on the Research toggle in the composer
        </>
      ),
    },
  ];

  return (
    <Dialog
      open={Boolean(isOpen)}
      onClose={onClose}
      maxWidth="sm"
      fullWidth
      scroll="paper"
      aria-labelledby="help-title"
    >
      <DialogTitle
        id="help-title"
        sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pr: 1 }}
      >
        Help
        <IconButton aria-label="Close help" onClick={onClose}>
          <CloseIcon fontSize="small" />
        </IconButton>
      </DialogTitle>

      <DialogContent>
        <Typography component="h3" sx={{ fontSize: 13, fontWeight: 500, color: 'text.muted', pb: 0.5 }}>
          Keyboard shortcuts
        </Typography>
        <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0 }}>
          {shortcuts.map((s) => (
            <Box
              component="li"
              key={s.label}
              sx={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 2,
                minHeight: 52,
                borderTop: 1,
                borderColor: 'border.default',
              }}
            >
              <Typography sx={{ fontSize: 15 }}>{s.label}</Typography>
              <Keys keys={s.keys} />
            </Box>
          ))}
        </Box>

        <Typography
          component="h3"
          sx={{
            fontSize: 13,
            fontWeight: 500,
            color: 'text.muted',
            pt: 3,
            pb: 1.5,
            borderTop: 1,
            borderColor: 'border.default',
            mt: 0,
          }}
        >
          Tips
        </Typography>
        <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          {tips.map((tip) => (
            <Box component="li" key={tip.key} sx={{ display: 'flex', alignItems: 'baseline', gap: 1.75 }}>
              <Kbd wide>{tip.key}</Kbd>
              <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>{tip.text}</Typography>
            </Box>
          ))}
        </Box>

        <Box sx={{ mt: 3 }}>
          <Section title="Available commands" count={prompts ? prompts.length : 0}>
            <ItemList items={promptItems} empty="No prompts available" />
          </Section>
          <Section title="Available resources" count={resources ? resources.length : 0}>
            <ItemList items={resourceItems} empty="No resources available" />
          </Section>
          <Section title="Recent tool activity" count={toolUses ? Math.min(toolUses.length, 5) : 0}>
            <ItemList items={toolItems} empty="No tool activity yet" />
          </Section>
          <Box sx={{ borderTop: 1, borderColor: 'border.default' }} />
        </Box>
      </DialogContent>

      <DialogActions>
        <Button variant="outlined" onClick={onClose}>
          Close
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export default HelpModal;
