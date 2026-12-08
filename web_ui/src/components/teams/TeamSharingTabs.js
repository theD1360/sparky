import React, { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  ButtonBase,
  Collapse,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import { Add as AddIcon, Delete as DeleteIcon, ExpandMore as ExpandMoreIcon } from '@mui/icons-material';
import { ConfirmDialog } from '../common';
import { safeHttpUrl } from '../../utils/brain';
import { announce } from '../chat/announce';
import {
  useCreateTeamCollection,
  useCreateTeamMcpServer,
  useCreateTeamNote,
  useDeleteTeamNote,
  useTeamKnowledge,
  useUpdateTeamNote,
  useDeleteTeamCollection,
  useDeleteTeamMcpServer,
  useDeleteTeamSkill,
  usePatchTeamSkill,
  useTeamCollections,
  useTeamMcpServers,
  useTeamSkill,
  useTeamSkills,
  useUpdateTeamMcpServer,
} from '../../query/hooks/useTeamSharing';
import { LoadError, Loading, errorText, surfaceSx } from '../admin/adminUi';
import AddSkillDialog from '../settings/AddSkillDialog';
import { SkillFiles, SkillText } from '../settings/SkillText';

const Intro = ({ children }) => (
  <Typography sx={{ fontSize: 13, color: 'text.muted', pt: 2, pb: 1 }}>{children}</Typography>
);

const ReadOnlyNote = ({ what, permission }) => (
  <Typography sx={{ fontSize: 13, color: 'text.muted', pb: 1 }}>
    {`You can use ${what} but not change them. That needs the ${permission} permission in this team.`}
  </Typography>
);

const List = ({ label, children }) => (
  <Box component="ul" aria-label={label} sx={{ ...surfaceSx, listStyle: 'none', m: 0, p: 0 }}>
    {children}
  </Box>
);

const Row = ({ children, last }) => (
  <Box
    component="li"
    sx={{ display: 'flex', alignItems: 'center', gap: 1.5, px: 2, py: 1.25, borderBottom: last ? 0 : 1, borderColor: 'border.default' }}
  >
    {children}
  </Box>
);

// -- documents -------------------------------------------------------------------------------

/** The team's document collections. Documents live on the Documents page; managers can add and delete collections here. */
export function TeamDocumentsTab({ teamId, teamName, canWrite, onOpenDocuments }) {
  const query = useTeamCollections(teamId);
  const create = useCreateTeamCollection();
  const remove = useDeleteTeamCollection();
  const [name, setName] = useState('');
  const [message, setMessage] = useState(null);
  const [toDelete, setToDelete] = useState(null);

  const handleCreate = async () => {
    setMessage(null);
    try {
      await create.mutateAsync({ teamId, name: name.trim() });
      announce(`${name.trim()} added`);
      setName('');
    } catch (e) {
      setMessage(errorText(e, 'Could not create the collection'));
    }
  };
  const handleDelete = async () => {
    const c = toDelete;
    setMessage(null);
    try {
      await remove.mutateAsync({ id: c.id });
      announce(`${c.name} deleted`);
    } catch (e) {
      setMessage(errorText(e, 'Could not delete the collection'));
    }
    setToDelete(null);
  };

  return (
    <Box>
      <Intro>
        Every member can read, search and cite these documents, and Sparky cites them with the team name. Adding, changing or removing them needs the
        team.documents.write permission.
      </Intro>
      {!canWrite ? <ReadOnlyNote what="the team's documents" permission="team.documents.write" /> : null}
      {message ? (
        <Alert severity="error" sx={{ mb: 1 }} onClose={() => setMessage(null)}>
          {message}
        </Alert>
      ) : null}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 2, alignItems: 'center' }}>
        <Button variant="outlined" onClick={() => onOpenDocuments && onOpenDocuments(teamId)} disabled={!onOpenDocuments}>
          Open in Documents
        </Button>
        {canWrite ? (
          <>
            <TextField size="small" label="New collection" value={name} onChange={(e) => setName(e.target.value)} inputProps={{ maxLength: 60 }} />
            <Button variant="contained" startIcon={<AddIcon />} onClick={handleCreate} disabled={!name.trim() || create.isPending}>
              Add collection
            </Button>
          </>
        ) : null}
      </Box>
      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load the team documents" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading team documents" />
      ) : query.collections.length === 0 ? (
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 2 }}>This team has no document collections yet.</Typography>
      ) : (
        <List label="Team collections">
          {query.collections.map((c, i) => (
            <Row key={c.id} last={i === query.collections.length - 1}>
              <Typography sx={{ flex: 1, fontSize: 14, fontWeight: 500 }}>{c.name}</Typography>
              <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{`${c.documents} ${c.documents === 1 ? 'document' : 'documents'}`}</Typography>
              {canWrite ? (
                <IconButton size="small" aria-label={`Delete ${c.name}`} onClick={() => setToDelete(c)}>
                  <DeleteIcon fontSize="small" />
                </IconButton>
              ) : null}
            </Row>
          ))}
        </List>
      )}
      <ConfirmDialog
        open={Boolean(toDelete)}
        title={toDelete ? `Delete ${toDelete.name}?` : 'Delete collection?'}
        message={
          toDelete
            ? `This deletes the collection and its ${toDelete.documents} ${toDelete.documents === 1 ? 'document' : 'documents'} (with the original files) for everyone in ${teamName}. This can't be undone.`
            : ''
        }
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onConfirm={handleDelete}
        onClose={() => setToDelete(null)}
      />
    </Box>
  );
}

// -- skills ----------------------------------------------------------------------------------

function TeamSkillRow({ teamId, skill, canManage, busy, last, onToggle, onDelete }) {
  const [open, setOpen] = useState(false);
  const detail = useTeamSkill(teamId, skill.name, { enabled: open });
  return (
    <Box component="li" sx={{ borderBottom: last ? 0 : 1, borderColor: 'border.default', px: 2 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <ButtonBase
          aria-expanded={open}
          aria-label={`${skill.name}, ${open ? 'hide' : 'show'} instructions`}
          onClick={() => setOpen((v) => !v)}
          sx={{ flex: 1, minWidth: 0, py: 1.25, textAlign: 'left', display: 'flex', gap: 1, alignItems: 'flex-start' }}
        >
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <Typography sx={{ fontSize: 15, fontWeight: 500, fontFamily: 'var(--sp-font-mono)' }} noWrap>
              {skill.name}
            </Typography>
            <Typography sx={{ fontSize: 13, color: 'text.muted' }}>{skill.description}</Typography>
          </Box>
          <ExpandMoreIcon fontSize="small" sx={{ color: 'text.muted', transform: open ? 'rotate(180deg)' : 'none' }} />
        </ButtonBase>
        {canManage ? (
          <>
            <Switch
              checked={Boolean(skill.enabled)}
              disabled={busy}
              onChange={(e) => onToggle(skill, e.target.checked)}
              slotProps={{ input: { role: 'switch', 'aria-label': `Use ${skill.name} in this team` } }}
            />
            <IconButton size="small" aria-label={`Delete ${skill.name}`} onClick={() => onDelete(skill)} disabled={busy}>
              <DeleteIcon fontSize="small" />
            </IconButton>
          </>
        ) : (
          <Typography sx={{ fontSize: 13, color: skill.enabled ? 'success.main' : 'text.muted' }}>{skill.enabled ? 'On' : 'Off'}</Typography>
        )}
      </Box>
      <Collapse in={open} unmountOnExit>
        <Box sx={{ pb: 2, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          {detail.isLoading ? (
            <Loading label="Loading skill" />
          ) : detail.isError ? (
            <Alert severity="error">{errorText(detail.error, 'Failed to load the skill')}</Alert>
          ) : detail.data ? (
            <>
              <SkillText text={detail.data.skill_md} />
              <SkillFiles files={detail.data.file_list} />
            </>
          ) : null}
        </Box>
      </Collapse>
    </Box>
  );
}

/** The team's skills: every member sees them and what is on; team.skills.manage adds, switches and removes. */
export function TeamSkillsTab({ teamId, teamName, canManage }) {
  const query = useTeamSkills(teamId);
  const patch = usePatchTeamSkill();
  const remove = useDeleteTeamSkill();
  const [adding, setAdding] = useState(false);
  const [toDelete, setToDelete] = useState(null);
  const [message, setMessage] = useState(null);

  const handleToggle = async (skill, on) => {
    setMessage(null);
    try {
      await patch.mutateAsync({ teamId, name: skill.name, flags: { enabled: on } });
      announce(`${skill.name} ${on ? 'on' : 'off'} for ${teamName}`);
    } catch (e) {
      setMessage(errorText(e, 'Could not change the skill'));
    }
  };
  const handleDelete = async () => {
    const s = toDelete;
    setMessage(null);
    try {
      await remove.mutateAsync({ teamId, name: s.name });
      announce(`${s.name} deleted`);
    } catch (e) {
      setMessage(errorText(e, 'Could not delete the skill'));
    }
    setToDelete(null);
  };

  return (
    <Box>
      <Intro>
        Skills are instructions Sparky follows for a kind of task. A team skill reaches every member once it is switched on. A member&apos;s own skill of the
        same name wins over it, and it wins over a server skill. When two of your teams have the same name, the team that comes first alphabetically wins.
      </Intro>
      {!canManage ? <ReadOnlyNote what="the team's skills" permission="team.skills.manage" /> : null}
      {message ? (
        <Alert severity="error" sx={{ mb: 1 }} onClose={() => setMessage(null)}>
          {message}
        </Alert>
      ) : null}
      {canManage ? (
        <Box sx={{ mb: 2 }}>
          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setAdding(true)}>
            Add skill
          </Button>
        </Box>
      ) : null}
      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load the team skills" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading team skills" />
      ) : query.skills.length === 0 ? (
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 2 }}>This team has no skills yet.</Typography>
      ) : (
        <List label="Team skills">
          {query.skills.map((s, i) => (
            <TeamSkillRow
              key={s.name}
              teamId={teamId}
              skill={s}
              canManage={canManage}
              busy={patch.isPending || remove.isPending}
              last={i === query.skills.length - 1}
              onToggle={handleToggle}
              onDelete={setToDelete}
            />
          ))}
        </List>
      )}
      {adding ? <AddSkillDialog open scope="team" teamId={teamId} onClose={() => setAdding(false)} /> : null}
      <ConfirmDialog
        open={Boolean(toDelete)}
        title={toDelete ? `Delete ${toDelete.name}?` : 'Delete skill?'}
        message={`The skill and its files are removed for everyone in ${teamName}.`}
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onConfirm={handleDelete}
        onClose={() => setToDelete(null)}
      />
    </Box>
  );
}

// -- MCP servers -----------------------------------------------------------------------------

const MASK = '***';

/** Add or edit a team server. Secrets are write-only: a saved token or header value is never shown, only replaced or removed. */
export function TeamMcpDialog({ open, server, teamId, onClose }) {
  const editing = Boolean(server);
  const create = useCreateTeamMcpServer();
  const update = useUpdateTeamMcpServer();
  const [form, setForm] = useState({ name: '', url: '', description: '', bearerToken: '' });
  const [tokenMode, setTokenMode] = useState('keep'); // keep | replace | remove (only when a token is saved)
  const [headers, setHeaders] = useState([]); // { key, value, saved }
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setForm({ name: server ? server.name : '', url: (server && server.url) || '', description: (server && server.description) || '', bearerToken: '' });
    setTokenMode('keep');
    setHeaders(server && server.headers ? Object.keys(server.headers).map((key) => ({ key, value: '', saved: true })) : []);
    setError('');
  }, [open, server]);

  const savedToken = Boolean(server && server.has_bearer_token);
  const busy = create.isPending || update.isPending;
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));
  const setHeader = (i, patch) => setHeaders((hs) => hs.map((h, j) => (j === i ? { ...h, ...patch } : h)));

  const body = () => {
    const out = { url: form.url.trim(), description: form.description.trim() || undefined };
    if (savedToken) {
      if (tokenMode === 'remove') out.bearerToken = '';
      else if (tokenMode === 'replace' && form.bearerToken) out.bearerToken = form.bearerToken;
      else out.bearerToken = MASK; // keep the stored token
    } else if (form.bearerToken) {
      out.bearerToken = form.bearerToken;
    }
    const pairs = headers.filter((h) => h.key.trim());
    if (pairs.length) {
      out.headers = Object.fromEntries(pairs.map((h) => [h.key.trim(), h.saved && !h.value ? MASK : h.value]));
    }
    return out;
  };

  const handleSave = async () => {
    setError('');
    try {
      if (editing) await update.mutateAsync({ teamId, name: server.name, body: body() });
      else await create.mutateAsync({ teamId, body: { name: form.name.trim(), ...body() } });
      announce(editing ? 'Server saved' : 'Server added');
      onClose();
    } catch (e) {
      setError(errorText(e, 'Could not save the server'));
    }
  };

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} fullWidth maxWidth="sm">
      <DialogTitle>{editing ? `Edit ${server.name}` : 'Add team MCP server'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <TextField label="Name" required={!editing} disabled={editing} value={form.name} onChange={set('name')} fullWidth />
          <TextField label="URL" required value={form.url} onChange={set('url')} placeholder="https://example.com/mcp" fullWidth />
          {savedToken && tokenMode !== 'replace' ? (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, p: 1.5, border: 1, borderColor: 'border.default', borderRadius: 1 }}>
              <Typography sx={{ flex: 1, fontSize: 14, color: tokenMode === 'remove' ? 'text.muted' : 'text.primary' }}>
                {tokenMode === 'remove' ? 'Token will be removed' : 'A token is saved (hidden)'}
              </Typography>
              <Button size="small" onClick={() => setTokenMode('replace')}>
                Replace
              </Button>
              {tokenMode === 'remove' ? (
                <Button size="small" onClick={() => setTokenMode('keep')}>
                  Undo
                </Button>
              ) : (
                <Button size="small" color="error" onClick={() => setTokenMode('remove')}>
                  Remove
                </Button>
              )}
            </Box>
          ) : (
            <TextField
              label={savedToken ? 'New bearer token' : 'Bearer token (optional)'}
              type="password"
              autoComplete="off"
              value={form.bearerToken}
              onChange={set('bearerToken')}
              fullWidth
            />
          )}
          <Box>
            <Typography sx={{ fontSize: 13, color: 'text.muted', pb: 0.5 }}>Headers (optional). Saved values are hidden.</Typography>
            {headers.map((h, i) => (
              <Box key={i} sx={{ display: 'flex', gap: 1, mb: 1 }}>
                <TextField size="small" label="Header name" value={h.key} onChange={(e) => setHeader(i, { key: e.target.value })} disabled={h.saved} />
                <TextField
                  size="small"
                  label={h.saved ? 'New value (leave empty to keep)' : 'Value'}
                  type="password"
                  autoComplete="off"
                  value={h.value}
                  onChange={(e) => setHeader(i, { value: e.target.value })}
                  sx={{ flex: 1 }}
                />
                <IconButton size="small" aria-label={`Remove header ${h.key || i + 1}`} onClick={() => setHeaders((hs) => hs.filter((_, j) => j !== i))}>
                  <DeleteIcon fontSize="small" />
                </IconButton>
              </Box>
            ))}
            <Button size="small" startIcon={<AddIcon />} onClick={() => setHeaders((hs) => [...hs, { key: '', value: '', saved: false }])}>
              Add header
            </Button>
          </Box>
          <TextField label="Description (optional)" value={form.description} onChange={set('description')} fullWidth />
          {error ? <Alert severity="error">{error}</Alert> : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button variant="contained" onClick={handleSave} disabled={busy || !form.url.trim() || (!editing && !form.name.trim())}>
          {editing ? 'Save' : 'Add'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The team's MCP servers: loaded into every member's tools. Secrets are never shown, to anyone. */
export function TeamMcpTab({ teamId, teamName, canManage }) {
  const query = useTeamMcpServers(teamId);
  const remove = useDeleteTeamMcpServer();
  const [dialog, setDialog] = useState({ open: false, server: null });
  const [toDelete, setToDelete] = useState(null);
  const [message, setMessage] = useState(null);

  const handleDelete = async () => {
    const s = toDelete;
    setMessage(null);
    try {
      await remove.mutateAsync({ teamId, name: s.name });
      announce(`${s.name} removed`);
    } catch (e) {
      setMessage(errorText(e, 'Could not remove the server'));
    }
    setToDelete(null);
  };

  return (
    <Box>
      <Intro>
        These servers give every member of the team extra tools. Their tokens and headers are write-only: nobody can read them back after saving, and
        members only see the server&apos;s address.
      </Intro>
      {!canManage ? <ReadOnlyNote what="the team's tools" permission="team.mcp.manage" /> : null}
      {message ? (
        <Alert severity="error" sx={{ mb: 1 }} onClose={() => setMessage(null)}>
          {message}
        </Alert>
      ) : null}
      {canManage ? (
        <Box sx={{ mb: 2 }}>
          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setDialog({ open: true, server: null })}>
            Add server
          </Button>
        </Box>
      ) : null}
      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load the team MCP servers" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading team servers" />
      ) : query.servers.length === 0 ? (
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 2 }}>This team has no MCP servers yet.</Typography>
      ) : (
        <List label="Team MCP servers">
          {query.servers.map((s, i) => (
            <Row key={s.name} last={i === query.servers.length - 1}>
              <Box sx={{ flex: 1, minWidth: 0 }}>
                <Typography sx={{ fontSize: 15, fontWeight: 500 }} noWrap>
                  {s.name}
                </Typography>
                <Typography sx={{ fontSize: 13, color: 'text.muted' }} noWrap title={s.url}>
                  {s.url}
                </Typography>
                {s.has_bearer_token || (s.headers && Object.keys(s.headers).length) ? (
                  <Typography sx={{ fontSize: 12, color: 'text.muted' }}>
                    {[s.has_bearer_token ? 'Token saved (hidden)' : '', s.headers && Object.keys(s.headers).length ? `Headers: ${Object.keys(s.headers).join(', ')} (hidden)` : '']
                      .filter(Boolean)
                      .join(' · ')}
                  </Typography>
                ) : null}
              </Box>
              {canManage ? (
                <>
                  <Button size="small" onClick={() => setDialog({ open: true, server: s })}>
                    Edit
                  </Button>
                  <Button size="small" color="error" onClick={() => setToDelete(s)} aria-label={`Remove ${s.name}`}>
                    Remove
                  </Button>
                </>
              ) : null}
            </Row>
          ))}
        </List>
      )}
      <TeamMcpDialog open={dialog.open} server={dialog.server} teamId={teamId} onClose={() => setDialog((d) => ({ ...d, open: false }))} />
      <ConfirmDialog
        open={Boolean(toDelete)}
        title={toDelete ? `Remove ${toDelete.name}?` : 'Remove server?'}
        message={`Its tools disappear for everyone in ${teamName}.`}
        confirmLabel="Remove"
        destructive
        busy={remove.isPending}
        onConfirm={handleDelete}
        onClose={() => setToDelete(null)}
      />
    </Box>
  );
}

// -- knowledge -------------------------------------------------------------------------------

const noteDate = (iso) => (iso ? new Date(iso).toLocaleDateString() : '');

/** Add or edit one team note. */
export function TeamNoteDialog({ open, note, teamId, teamName, onClose }) {
  const create = useCreateTeamNote();
  const update = useUpdateTeamNote();
  const [form, setForm] = useState({ title: '', text: '' });
  const [error, setError] = useState('');
  useEffect(() => {
    if (open) {
      setForm({ title: note ? note.title : '', text: note ? note.text : '' });
      setError('');
    }
  }, [open, note]);
  const busy = create.isPending || update.isPending;
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));
  const handleSave = async () => {
    setError('');
    const body = { title: form.title.trim(), text: form.text.trim() };
    try {
      if (note) await update.mutateAsync({ teamId, noteId: note.id, body });
      else await create.mutateAsync({ teamId, body });
      announce(note ? 'Note saved' : 'Note added');
      onClose();
    } catch (e) {
      setError(errorText(e, 'Could not save the note'));
    }
  };
  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} fullWidth maxWidth="sm">
      <DialogTitle>{note ? 'Edit note' : 'Add a note for the team'}</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
            {`Every member of ${teamName} can read this, and Sparky can use it in their chats. Do not put private details or secrets here.`}
          </Typography>
          <TextField label="Title" required value={form.title} onChange={set('title')} inputProps={{ maxLength: 200 }} fullWidth />
          <TextField label="Note" required multiline minRows={4} value={form.text} onChange={set('text')} inputProps={{ maxLength: 2000 }} fullWidth />
          {error ? <Alert severity="error">{error}</Alert> : null}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button variant="contained" onClick={handleSave} disabled={busy || !form.title.trim() || !form.text.trim()}>
          Save
        </Button>
      </DialogActions>
    </Dialog>
  );
}

/** The team's knowledge: notes every member can read and Sparky can use; team.knowledge.write adds, edits and deletes them. */
export function TeamKnowledgeTab({ teamId, teamName, canWrite: canWriteProp }) {
  const [search, setSearch] = useState('');
  const query = useTeamKnowledge(teamId, search.trim());
  const remove = useDeleteTeamNote();
  const [dialog, setDialog] = useState({ open: false, note: null });
  const [toDelete, setToDelete] = useState(null);
  const [message, setMessage] = useState(null);
  const canWrite = canWriteProp !== undefined ? canWriteProp : query.canWrite;

  const handleDelete = async () => {
    const n = toDelete;
    setMessage(null);
    try {
      await remove.mutateAsync({ teamId, noteId: n.id });
      announce(`${n.title} deleted`);
    } catch (e) {
      setMessage(errorText(e, 'Could not delete the note'));
    }
    setToDelete(null);
  };

  return (
    <Box>
      <Intro>
        Notes the team keeps for itself. Every member can read and search them, and Sparky uses them as background in members&apos; chats, with the team and the
        author named. They never include anyone&apos;s private memory. Sparky only adds a note when someone with the permission asks it to.
      </Intro>
      {!canWrite ? <ReadOnlyNote what="the team's notes" permission="team.knowledge.write" /> : null}
      {message ? (
        <Alert severity="error" sx={{ mb: 1 }} onClose={() => setMessage(null)}>
          {message}
        </Alert>
      ) : null}
      <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 2, alignItems: 'center' }}>
        <TextField size="small" label="Search notes" value={search} onChange={(e) => setSearch(e.target.value)} />
        {canWrite ? (
          <Button variant="contained" startIcon={<AddIcon />} onClick={() => setDialog({ open: true, note: null })}>
            Add note
          </Button>
        ) : null}
      </Box>
      {query.isError && query.data === undefined ? (
        <LoadError error={query.error} fallback="Failed to load the team knowledge" onRetry={() => query.refetch()} />
      ) : query.isLoading ? (
        <Loading label="Loading team knowledge" />
      ) : query.notes.length === 0 ? (
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 2 }}>
          {search.trim() ? 'No notes match your search.' : 'This team has no notes yet.'}
        </Typography>
      ) : (
        <List label="Team notes">
          {query.notes.map((n, i) => (
            <Row key={n.id} last={i === query.notes.length - 1}>
              <Box sx={{ flex: 1, minWidth: 0 }}>
                <Typography sx={{ fontSize: 15, fontWeight: 500 }}>{n.title}</Typography>
                <Typography sx={{ fontSize: 14, whiteSpace: 'pre-wrap' }}>{n.text}</Typography>
                <Typography sx={{ fontSize: 12, color: 'text.muted' }}>{`By ${n.author} · ${noteDate(n.updated_at)}`}</Typography>
                {(n.sources || []).map((u) => ({ u, href: safeHttpUrl(u) })).filter((x) => x.href).map((x) => (
                  <Typography key={x.href} component="a" href={x.href} target="_blank" rel="noopener noreferrer" sx={{ display: 'block', fontSize: 12, overflowWrap: 'anywhere' }}>
                    {x.href}
                  </Typography>
                ))}
              </Box>
              {canWrite ? (
                <>
                  <Button size="small" onClick={() => setDialog({ open: true, note: n })} aria-label={`Edit ${n.title}`}>
                    Edit
                  </Button>
                  <IconButton size="small" aria-label={`Delete ${n.title}`} onClick={() => setToDelete(n)}>
                    <DeleteIcon fontSize="small" />
                  </IconButton>
                </>
              ) : null}
            </Row>
          ))}
        </List>
      )}
      <TeamNoteDialog open={dialog.open} note={dialog.note} teamId={teamId} teamName={teamName} onClose={() => setDialog((d) => ({ ...d, open: false }))} />
      <ConfirmDialog
        open={Boolean(toDelete)}
        title={toDelete ? `Delete ${toDelete.title}?` : 'Delete note?'}
        message={`The note is removed for everyone in ${teamName}. This can't be undone.`}
        confirmLabel="Delete"
        destructive
        busy={remove.isPending}
        onConfirm={handleDelete}
        onClose={() => setToDelete(null)}
      />
    </Box>
  );
}
