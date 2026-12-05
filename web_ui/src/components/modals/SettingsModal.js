import { useLoadErrorAlert } from '../../query/hooks/useLoadErrorAlert';
import React, { useState, useEffect, useCallback } from 'react';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  Box,
  Typography,
  IconButton,
  List,
  ListItemButton,
  ListItemText,
  Switch,
  Tabs,
  Tab,
  Select,
  MenuItem,
  LinearProgress,
  Chip,
  CircularProgress,
  TextField,
  Stack,
  ToggleButton,
  ToggleButtonGroup,
  useMediaQuery,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import {
  Close as CloseIcon,
  CheckCircle as CheckCircleIcon,
  Download as DownloadIcon,
  Delete as DeleteIcon,
  Refresh as RefreshIcon,
  Add as AddIcon,
  Edit as EditIcon,
} from '@mui/icons-material';
import { useSettings } from '../../hooks';
import { ACCENTS, resolveAccent } from '../../styles/themes';
import * as tts from '@diffusionstudio/vits-web';
import { useAuth } from '../auth/AuthProvider';
import { ConfirmDialog } from '../common';
import ConnectedAppsPane from './ConnectedAppsPane';
import {
  useUserMcpServers,
  useAddUserMcpServer,
  useUpdateUserMcpServer,
  useDeleteUserMcpServer,
  useReloadUserMcp,
} from '../../query/hooks/useUserMcpServers';

const SECTIONS = ['General', 'Appearance', 'Tools', 'Connected apps', 'Privacy'];
const CONNECTED_APPS_TAB = 3;

const EMPTY_MCP_FORM = {
  name: '',
  url: '',
  transport: 'streamable_http',
  bearerToken: '',
  description: '',
};

const SPEECH_LANGUAGES = [
  ['en-US', 'English (US)'],
  ['en-GB', 'English (UK)'],
  ['es-ES', 'Spanish'],
  ['fr-FR', 'French'],
  ['de-DE', 'German'],
  ['it-IT', 'Italian'],
  ['pt-BR', 'Portuguese (Brazil)'],
  ['ja-JP', 'Japanese'],
  ['ko-KR', 'Korean'],
  ['zh-CN', 'Chinese (Simplified)'],
];

/** One setting: label and description on the left, control on the right. */
function SettingRow({ label, description, children, id }) {
  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'center',
        flexWrap: 'wrap',
        gap: 1.5,
        py: 1.5,
        minHeight: 64,
        borderBottom: 1,
        borderColor: 'border.default',
      }}
    >
      <Box sx={{ flex: '1 1 200px', minWidth: 0 }}>
        <Typography id={id} sx={{ fontSize: 15, fontWeight: 500, lineHeight: 1.4 }}>
          {label}
        </Typography>
        {description ? (
          <Typography sx={{ fontSize: 13, color: 'text.muted', lineHeight: 1.45 }}>
            {description}
          </Typography>
        ) : null}
      </Box>
      {children ? (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flex: 'none' }}>{children}</Box>
      ) : null}
    </Box>
  );
}

function GroupHeading({ children }) {
  return (
    <Typography
      component="h3"
      sx={{ fontSize: 13, fontWeight: 500, color: 'text.muted', pt: 3, pb: 0.5 }}
    >
      {children}
    </Typography>
  );
}

/**
 * Settings modal - app configuration and preferences
 * @param {boolean} isOpen - Whether modal is open
 * @param {function} onClose - Callback to close modal
 * @param {function} onAppearanceChange - Called with {themeMode, accent} (either may be omitted) to re-theme live
 */
function SettingsModal({ isOpen, onClose, onAppearanceChange }) {
  const theme = useTheme();
  const isXs = useMediaQuery(theme.breakpoints.down('sm'));
  const [currentTab, setCurrentTab] = useState(0);
  const { settings, updateSetting, updateSettings } = useSettings();
  const { user } = useAuth();

  // Voice management state
  const [availableVoices, setAvailableVoices] = useState({});
  const [storedVoices, setStoredVoices] = useState([]);
  const [downloadingVoice, setDownloadingVoice] = useState(null);
  const [downloadProgress, setDownloadProgress] = useState(0);
  const [voicesLoading, setVoicesLoading] = useState(true);
  const [voicesDialogOpen, setVoicesDialogOpen] = useState(false);
  const [voiceToRemove, setVoiceToRemove] = useState(null);

  // User MCP extras: the server list is cached by TanStack Query; only the form state is local.
  const mcpQuery = useUserMcpServers({ enabled: isOpen && currentTab === 2 });
  const systemMcp = mcpQuery.system;
  const extraMcp = mcpQuery.extra;
  const addMcp = useAddUserMcpServer();
  const updateMcp = useUpdateUserMcpServer();
  const deleteMcp = useDeleteUserMcpServer();
  const reloadMcp = useReloadUserMcp();
  const mcpLoading = mcpQuery.isFetching;
  const mcpSaving = addMcp.isPending || updateMcp.isPending || deleteMcp.isPending || reloadMcp.isPending;
  const [mcpForm, setMcpForm] = useState(EMPTY_MCP_FORM);
  const [editingMcpName, setEditingMcpName] = useState(null);
  const [mcpToRemove, setMcpToRemove] = useState(null);

  // Only a failed first load or a failed Refresh raises the alert; a background refetch keeps the list.
  const loadUserMcp = useLoadErrorAlert(mcpQuery, (error) => error.message || 'Failed to load MCP servers');

  const requestNotificationPermission = async () => {
    if (!('Notification' in window)) {
      alert('Your browser does not support notifications');
      return;
    }

    if (Notification.permission !== 'granted') {
      await Notification.requestPermission();
    }
  };

  const handleSettingChange = (setting) => {
    const newValue = !settings[setting];
    updateSetting(setting, newValue);

    // Request notification permission if enabling notifications
    if (setting === 'notifications' && newValue) {
      requestNotificationPermission();
    }
  };

  const handleAppearanceChange = (changes) => {
    updateSettings(changes);
    if (onAppearanceChange) {
      onAppearanceChange(changes);
    }
  };

  const handleTestNotification = () => {
    if ('Notification' in window) {
      Notification.requestPermission().then((permission) => {
        if (permission === 'granted') {
          new Notification('Sparky', {
            body: 'Notifications are working.',
            icon: '/spark.svg',
          });
        }
      });
    } else {
      alert('Your browser does not support notifications');
    }
  };

  const handleTestSound = () => {
    // Test sound using Web Audio API directly
    try {
      const audioContext = new (window.AudioContext || window.webkitAudioContext)();
      const oscillator = audioContext.createOscillator();
      const gainNode = audioContext.createGain();
      oscillator.connect(gainNode);
      gainNode.connect(audioContext.destination);
      oscillator.frequency.value = 440;
      oscillator.type = 'sine';
      gainNode.gain.setValueAtTime(0.1, audioContext.currentTime);
      gainNode.gain.exponentialRampToValueAtTime(0.01, audioContext.currentTime + 0.2);
      oscillator.start(audioContext.currentTime);
      oscillator.stop(audioContext.currentTime + 0.2);
    } catch (error) {
      console.error('Error playing test sound:', error);
    }
  };

  // Download a voice
  const handleDownloadVoice = useCallback(async (voiceId) => {
    try {
      setDownloadingVoice(voiceId);
      setDownloadProgress(0);

      await tts.download(voiceId, (progress) => {
        const percent = Math.round((progress.loaded * 100) / progress.total);
        setDownloadProgress(percent);
      });

      // Update stored voices
      const stored = await tts.stored();
      setStoredVoices(stored);
      updateSetting('ttsDownloadedVoices', stored);

      // Set as default voice if this is the first voice
      if (stored.length === 1) {
        updateSetting('ttsVoiceId', voiceId);
      }

      setDownloadingVoice(null);
      setDownloadProgress(0);
    } catch (error) {
      console.error('Error downloading voice:', error);
      setDownloadingVoice(null);
      alert(`Failed to download voice: ${error.message}`);
    }
  }, [updateSetting]);

  // Load available and stored voices
  useEffect(() => {
    const loadVoices = async () => {
      try {
        setVoicesLoading(true);

        // Get available voices - returns an array of voice objects
        const voicesArray = await tts.voices();

        // Convert array to object for easier lookup: { voiceId: voiceMetadata }
        const voicesObj = {};
        if (Array.isArray(voicesArray)) {
          voicesArray.forEach((voice) => {
            if (voice && voice.key) {
              voicesObj[voice.key] = voice;
            }
          });
        }

        setAvailableVoices(voicesObj);

        // Get stored (downloaded) voices
        const stored = await tts.stored();
        setStoredVoices(stored);

        // If no voices are downloaded, download the default voice automatically
        if (stored.length === 0) {
          const defaultVoiceId = settings.ttsVoiceId || 'en_US-hfc_female-medium';

          // Check if default voice exists in available voices
          if (voicesObj[defaultVoiceId]) {
            try {
              await handleDownloadVoice(defaultVoiceId);
            } catch (error) {
              console.error('Error auto-downloading default voice:', error);
            }
          } else {
            console.warn(`Default voice ${defaultVoiceId} not found in available voices`);
          }
        }

        // Update settings with stored voices
        updateSetting('ttsDownloadedVoices', stored);

        setVoicesLoading(false);
      } catch (error) {
        console.error('Error loading voices:', error);
        setVoicesLoading(false);
      }
    };

    if (isOpen) {
      loadVoices();
    }
  }, [isOpen, handleDownloadVoice, settings.ttsVoiceId, updateSetting]);

  // Remove a voice (after confirmation)
  const handleRemoveVoice = async (voiceId) => {
    try {
      await tts.remove(voiceId);

      // Update stored voices
      const stored = await tts.stored();
      setStoredVoices(stored);
      updateSetting('ttsDownloadedVoices', stored);

      // If this was the selected voice, switch to default
      if (settings.ttsVoiceId === voiceId && stored.length > 0) {
        updateSetting('ttsVoiceId', stored[0]);
      }
    } catch (error) {
      console.error('Error removing voice:', error);
      alert(`Failed to remove voice: ${error.message}`);
    }
  };

  // Get voice display name
  const getVoiceDisplayName = (voiceId) => {
    // Try to get name from voice metadata first
    if (availableVoices[voiceId] && availableVoices[voiceId].name) {
      return availableVoices[voiceId].name;
    }

    // Fallback: Format: en_US-hfc_female-medium -> English (US) - Female - Medium
    const parts = voiceId.split('-');
    if (parts.length < 2) return voiceId;

    const [locale, ...rest] = parts;
    const [lang, country] = locale.split('_');
    const quality = rest[rest.length - 1];
    const voiceType = rest.slice(0, -1).join(' ');

    const langNames = {
      en: 'English',
      es: 'Spanish',
      fr: 'French',
      de: 'German',
      it: 'Italian',
      pt: 'Portuguese',
      ja: 'Japanese',
      ko: 'Korean',
      zh: 'Chinese',
      ru: 'Russian',
      nl: 'Dutch',
      pl: 'Polish',
      tr: 'Turkish',
      sv: 'Swedish',
      da: 'Danish',
      no: 'Norwegian',
      fi: 'Finnish',
    };

    const langName = langNames[lang] || lang.toUpperCase();
    const countryName = country ? ` (${country})` : '';

    return `${langName}${countryName} - ${voiceType.charAt(0).toUpperCase() + voiceType.slice(1)} - ${quality.charAt(0).toUpperCase() + quality.slice(1)}`;
  };

  const resetMcpForm = () => {
    setEditingMcpName(null);
    setMcpForm(EMPTY_MCP_FORM);
  };

  const handleReloadTools = async () => {
    if (!user?.id) return;
    try {
      await reloadMcp.mutateAsync();
    } catch (error) {
      alert(error.message || 'Failed to reload tools');
    }
  };

  const handleSaveMcp = async () => {
    try {
      const payload = {
        url: mcpForm.url.trim(),
        transport: mcpForm.transport,
        bearerToken: mcpForm.bearerToken || undefined,
        description: mcpForm.description || undefined,
      };
      if (editingMcpName) {
        await updateMcp.mutateAsync({ name: editingMcpName, payload });
      } else {
        await addMcp.mutateAsync({
          name: mcpForm.name.trim(),
          ...payload,
        });
      }
      resetMcpForm();
    } catch (error) {
      alert(error.message || 'Failed to save MCP server');
    }
  };

  const handleConfirmRemoveMcp = async () => {
    const server = mcpToRemove;
    if (!server) return;
    try {
      await deleteMcp.mutateAsync({ name: server.name });
      if (editingMcpName === server.name) {
        resetMcpForm();
      }
      setMcpToRemove(null);
    } catch (error) {
      setMcpToRemove(null);
      alert(error.message || 'Failed to delete server');
    }
  };

  const availableVoiceIds = Object.keys(availableVoices);
  const sortedVoiceIds = [...availableVoiceIds]
    .sort((a, b) => {
      // Prioritize English voices
      const aIsEn = a.startsWith('en_');
      const bIsEn = b.startsWith('en_');
      if (aIsEn && !bIsEn) return -1;
      if (!aIsEn && bIsEn) return 1;
      return a.localeCompare(b);
    })
    .slice(0, 30);

  const toolsFormOpen = currentTab === 2 && Boolean(user?.id);

  /* ---------------------------------------------------------------- panes */

  const renderGeneral = () => (
    <Box>
      <SettingRow label="Notifications" description="Get notified about new messages and updates">
        {settings.notifications && (
          <Button size="small" variant="outlined" onClick={handleTestNotification}>
            Send test
          </Button>
        )}
        <Switch
          checked={Boolean(settings.notifications)}
          onChange={() => handleSettingChange('notifications')}
          inputProps={{ 'aria-label': 'Notifications' }}
        />
      </SettingRow>

      <SettingRow label="Auto-save chats" description="Save chat history automatically">
        <Switch
          checked={Boolean(settings.autoSave)}
          onChange={() => handleSettingChange('autoSave')}
          inputProps={{ 'aria-label': 'Auto-save chats' }}
        />
      </SettingRow>

      <SettingRow label="Sound effects" description="Play sounds for messages and notifications">
        {settings.soundEffects && (
          <Button size="small" variant="outlined" onClick={handleTestSound}>
            Play test sound
          </Button>
        )}
        <Switch
          checked={Boolean(settings.soundEffects)}
          onChange={() => handleSettingChange('soundEffects')}
          inputProps={{ 'aria-label': 'Sound effects' }}
        />
      </SettingRow>

      <GroupHeading>Voice</GroupHeading>

      <SettingRow
        label="Auto-speak responses"
        description={
          settings.speechEnabled
            ? 'Read assistant responses aloud with VITS text-to-speech. Use the microphone in the composer to speak your message.'
            : 'Read assistant responses aloud with VITS text-to-speech'
        }
      >
        <Switch
          checked={Boolean(settings.speechEnabled)}
          onChange={() => handleSettingChange('speechEnabled')}
          inputProps={{ 'aria-label': 'Auto-speak responses' }}
        />
      </SettingRow>

      <SettingRow label="Speech language" description="Language used for speech">
        <Select
          size="small"
          value={settings.speechLanguage}
          onChange={(e) => updateSetting('speechLanguage', e.target.value)}
          inputProps={{ 'aria-label': 'Speech language' }}
          sx={{ minWidth: 200 }}
        >
          {SPEECH_LANGUAGES.map(([value, label]) => (
            <MenuItem key={value} value={value}>
              {label}
            </MenuItem>
          ))}
        </Select>
      </SettingRow>

      <SettingRow
        label="Text-to-speech voice"
        description="Voice models are 10 to 50 MB each and stored in your browser"
      >
        {voicesLoading ? (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <CircularProgress size={16} />
            <Typography sx={{ fontSize: 13, color: 'text.muted' }}>Loading voices</Typography>
          </Box>
        ) : storedVoices.length > 0 ? (
          <Select
            size="small"
            value={settings.ttsVoiceId || storedVoices[0] || 'en_US-hfc_female-medium'}
            onChange={(e) => updateSetting('ttsVoiceId', e.target.value)}
            inputProps={{ 'aria-label': 'Text-to-speech voice' }}
            sx={{ minWidth: 200, maxWidth: '100%' }}
          >
            {storedVoices.map((voiceId) => (
              <MenuItem key={voiceId} value={voiceId}>
                {getVoiceDisplayName(voiceId)}
              </MenuItem>
            ))}
          </Select>
        ) : (
          <Typography sx={{ fontSize: 13, color: 'text.muted' }}>No voices downloaded</Typography>
        )}
      </SettingRow>

      <SettingRow
        label="Downloaded voices"
        description={
          voicesLoading && availableVoiceIds.length === 0
            ? 'Loading voices'
            : availableVoiceIds.length > 0
              ? `${storedVoices.length} of ${availableVoiceIds.length} voices downloaded`
              : 'No voices available. Check your internet connection.'
        }
      >
        <Button
          variant="outlined"
          startIcon={<DownloadIcon />}
          onClick={() => setVoicesDialogOpen(true)}
        >
          Browse voices
        </Button>
      </SettingRow>
    </Box>
  );

  const renderAppearance = () => (
    <Box>
      <SettingRow
        id="theme-label"
        label="Theme"
        description="Follow your system setting or pick one."
      >
        <ToggleButtonGroup
          exclusive
          size="small"
          aria-label="Theme"
          value={settings.themeMode || 'system'}
          onChange={(e, value) => {
            if (value) handleAppearanceChange({ themeMode: value });
          }}
          sx={{
            '& .MuiToggleButton-root': {
              minHeight: 36,
              px: 2,
              textTransform: 'none',
              color: 'text.secondary',
              borderColor: 'border.strong',
              '&.Mui-selected': {
                bgcolor: 'surface.selected',
                color: 'text.primary',
                '&:hover': { bgcolor: 'surface.selected' },
              },
            },
          }}
        >
          <ToggleButton value="system">System</ToggleButton>
          <ToggleButton value="dark">Dark</ToggleButton>
          <ToggleButton value="light">Light</ToggleButton>
        </ToggleButtonGroup>
      </SettingRow>

      <SettingRow
        label="Accent"
        description="Used for the logo mark and the main action on each screen."
      >
        <Stack direction="row" role="radiogroup" aria-label="Accent">
          {ACCENTS.map((a) => {
            const selected = settings.accent === a.id;
            return (
              <Box
                key={a.id}
                component="button"
                type="button"
                role="radio"
                aria-checked={selected}
                aria-label={a.label}
                title={a.label}
                onClick={() => handleAppearanceChange({ accent: a.id })}
                sx={{
                  width: 44,
                  height: 44,
                  p: 0,
                  border: 0,
                  bgcolor: 'transparent',
                  borderRadius: '50%',
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  '&:focus-visible': { outline: 2, outlineStyle: 'solid', outlineColor: 'text.primary' },
                }}
              >
                <Box
                  component="span"
                  sx={{
                    width: 28,
                    height: 28,
                    borderRadius: '50%',
                    bgcolor: resolveAccent(theme.palette.mode, a.id).main,
                    border: 1,
                    borderColor: 'border.strong',
                    outline: selected ? 2 : 0,
                    outlineStyle: 'solid',
                    outlineColor: 'text.primary',
                    outlineOffset: 2,
                  }}
                />
              </Box>
            );
          })}
        </Stack>
      </SettingRow>
    </Box>
  );

  const renderTools = () => (
    <Box>
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 1,
          pt: 1,
        }}
      >
        <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
          Servers that give Sparky extra tools.
        </Typography>
        <Stack direction="row" spacing={1}>
          <Button
            size="small"
            startIcon={<RefreshIcon />}
            onClick={() => loadUserMcp()}
            disabled={mcpLoading || !user?.id}
          >
            Refresh
          </Button>
          <Button
            size="small"
            variant="outlined"
            startIcon={<RefreshIcon />}
            disabled={mcpSaving || !user?.id}
            onClick={handleReloadTools}
          >
            Reload tools
          </Button>
        </Stack>
      </Box>

      {!user?.id ? (
        <Typography sx={{ fontSize: 14, color: 'text.muted', py: 3 }}>
          Sign in to manage MCP servers.
        </Typography>
      ) : mcpLoading ? (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 4 }}>
          <CircularProgress size={32} />
        </Box>
      ) : (
        <>
          <GroupHeading>System servers</GroupHeading>
          {systemMcp.length === 0 && (
            <Typography sx={{ fontSize: 14, color: 'text.muted', py: 1.5 }}>
              No system servers configured
            </Typography>
          )}
          {systemMcp.map((server) => (
            <SettingRow
              key={server.name}
              label={server.name}
              description={
                server.description ||
                (server.transport === 'stdio' ? 'Built-in stdio server' : server.url || 'Remote')
              }
            >
              <Typography sx={{ fontSize: 13, color: 'text.muted' }}>Always on</Typography>
            </SettingRow>
          ))}

          <GroupHeading>Your remote MCP servers</GroupHeading>
          {extraMcp.length === 0 && (
            <Typography sx={{ fontSize: 14, color: 'text.muted', py: 1.5 }}>
              No personal servers yet. Add a remote HTTP or SSE MCP server below.
            </Typography>
          )}
          {extraMcp.map((server) => (
            <SettingRow
              key={server.name}
              label={server.name}
              description={server.description || server.url}
            >
              <IconButton
                aria-label={`Edit ${server.name}`}
                onClick={() => {
                  setEditingMcpName(server.name);
                  setMcpForm({
                    name: server.name,
                    url: server.url || '',
                    transport: server.transport || server.type || 'streamable_http',
                    bearerToken: server.bearerToken || '',
                    description: server.description || '',
                  });
                }}
              >
                <EditIcon fontSize="small" />
              </IconButton>
              <IconButton
                aria-label={`Remove ${server.name}`}
                color="error"
                disabled={mcpSaving}
                onClick={() => setMcpToRemove(server)}
              >
                <DeleteIcon fontSize="small" />
              </IconButton>
            </SettingRow>
          ))}

          <GroupHeading>{editingMcpName ? `Edit ${editingMcpName}` : 'Add remote MCP server'}</GroupHeading>
          <Stack spacing={2} sx={{ pt: 1, pb: 2 }}>
            <TextField
              label="Name"
              fullWidth
              disabled={Boolean(editingMcpName)}
              value={mcpForm.name}
              onChange={(e) => setMcpForm({ ...mcpForm, name: e.target.value })}
            />
            <TextField
              label="URL"
              fullWidth
              required
              value={mcpForm.url}
              onChange={(e) => setMcpForm({ ...mcpForm, url: e.target.value })}
              placeholder="https://example.com/mcp"
            />
            <TextField
              select
              label="Transport"
              fullWidth
              value={mcpForm.transport}
              onChange={(e) => setMcpForm({ ...mcpForm, transport: e.target.value })}
            >
              <MenuItem value="streamable_http">streamable_http</MenuItem>
              <MenuItem value="sse">sse</MenuItem>
              <MenuItem value="http">http</MenuItem>
            </TextField>
            <TextField
              label="Bearer token (optional)"
              fullWidth
              type="password"
              value={mcpForm.bearerToken}
              onChange={(e) => setMcpForm({ ...mcpForm, bearerToken: e.target.value })}
            />
            <TextField
              label="Description (optional)"
              fullWidth
              value={mcpForm.description}
              onChange={(e) => setMcpForm({ ...mcpForm, description: e.target.value })}
            />
            <Stack direction="row" spacing={1}>
              <Button
                variant="contained"
                startIcon={editingMcpName ? null : <AddIcon />}
                disabled={mcpSaving || !mcpForm.url.trim() || (!editingMcpName && !mcpForm.name.trim())}
                onClick={handleSaveMcp}
              >
                {editingMcpName ? 'Save' : 'Add server'}
              </Button>
              {editingMcpName && <Button onClick={resetMcpForm}>Cancel</Button>}
            </Stack>
          </Stack>
        </>
      )}
    </Box>
  );

  const renderPrivacy = () => (
    <Box>
      <SettingRow
        label="Usage analytics"
        description="Sparky does not currently collect usage analytics, so this setting has no effect yet. It is saved in this browser."
      >
        <Switch
          checked={Boolean(settings.analytics)}
          onChange={() => handleSettingChange('analytics')}
          inputProps={{ 'aria-label': 'Usage analytics' }}
        />
      </SettingRow>

      <GroupHeading>How your data is handled</GroupHeading>
      <Box
        component="ul"
        sx={{
          m: 0,
          py: 1,
          pl: 2.5,
          display: 'flex',
          flexDirection: 'column',
          gap: 1.5,
          fontSize: 14,
          lineHeight: 1.55,
          color: 'text.secondary',
        }}
      >
        <li>Conversations are stored in the database of this Sparky server.</li>
        <li>
          Your messages and any attached content are sent to the configured AI model provider to
          generate replies.
        </li>
        <li>
          Sparky compiles knowledge from conversations in the background. General facts are shared
          across this server&apos;s users. Preferences it learns about you are kept per account.
        </li>
        <li>
          Deleting a chat removes its conversation history and saved state. Knowledge already
          compiled from it is kept.
        </li>
        <li>The settings on this page are stored in this browser.</li>
      </Box>
    </Box>
  );

  const renderConnectedApps = () => <ConnectedAppsPane enabled={isOpen && currentTab === CONNECTED_APPS_TAB} />;

  const panes = [renderGeneral, renderAppearance, renderTools, renderConnectedApps, renderPrivacy];

  /* ---------------------------------------------------------------- voices dialog */

  const voicesDialog = (
    <Dialog
      open={voicesDialogOpen}
      onClose={() => setVoicesDialogOpen(false)}
      maxWidth="sm"
      fullWidth
      aria-labelledby="voices-title"
    >
      <DialogTitle
        id="voices-title"
        sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pr: 1 }}
      >
        Browse voices
        <IconButton aria-label="Close voices" onClick={() => setVoicesDialogOpen(false)}>
          <CloseIcon fontSize="small" />
        </IconButton>
      </DialogTitle>
      <DialogContent dividers>
        <Typography sx={{ fontSize: 13, color: 'text.muted', mb: 1 }}>
          {availableVoiceIds.length > 0
            ? `${storedVoices.length} of ${availableVoiceIds.length} voices downloaded. Voice models are 10 to 50 MB each and stored in your browser.`
            : 'Loading voices'}
        </Typography>
        {sortedVoiceIds.length > 0 ? (
          sortedVoiceIds.map((voiceId) => {
            const isDownloaded = storedVoices.includes(voiceId);
            const isDownloading = downloadingVoice === voiceId;
            const name = getVoiceDisplayName(voiceId);

            return (
              <Box
                key={voiceId}
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 1,
                  py: 0.5,
                  minHeight: 56,
                  borderBottom: 1,
                  borderColor: 'border.default',
                }}
              >
                <Box sx={{ flex: 1, minWidth: 0 }}>
                  <Typography sx={{ fontSize: 14 }}>{name}</Typography>
                  <Typography
                    sx={{
                      fontSize: 12,
                      color: 'text.muted',
                      fontFamily: theme.typography.fontFamilyMono,
                      overflowWrap: 'anywhere',
                    }}
                  >
                    {voiceId}
                  </Typography>
                </Box>

                {isDownloading ? (
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 110 }}>
                    <LinearProgress
                      variant="determinate"
                      value={downloadProgress}
                      aria-label={`Downloading ${name}`}
                      sx={{ flex: 1 }}
                    />
                    <Typography sx={{ fontSize: 12, color: 'text.muted' }}>
                      {downloadProgress}%
                    </Typography>
                  </Box>
                ) : isDownloaded ? (
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
                    <Chip
                      icon={<CheckCircleIcon />}
                      label="Downloaded"
                      size="small"
                      color="success"
                      variant="outlined"
                    />
                    <IconButton
                      aria-label={`Remove ${name}`}
                      onClick={() => setVoiceToRemove(voiceId)}
                    >
                      <DeleteIcon fontSize="small" />
                    </IconButton>
                  </Box>
                ) : (
                  <IconButton
                    aria-label={`Download ${name}`}
                    title="Download voice"
                    disabled={Boolean(downloadingVoice)}
                    onClick={() => handleDownloadVoice(voiceId)}
                  >
                    <DownloadIcon fontSize="small" />
                  </IconButton>
                )}
              </Box>
            );
          })
        ) : (
          <Typography sx={{ fontSize: 14, color: 'text.muted', textAlign: 'center', py: 3 }}>
            No voices available. Check your internet connection.
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button variant="outlined" onClick={() => setVoicesDialogOpen(false)}>
          Close
        </Button>
      </DialogActions>
    </Dialog>
  );

  /* ---------------------------------------------------------------- render */

  return (
    <>
      <Dialog
        open={isOpen}
        onClose={onClose}
        maxWidth="md"
        fullWidth
        fullScreen={isXs}
        aria-labelledby="settings-title"
        PaperProps={{
          sx: { height: { sm: 640 }, maxHeight: { sm: 'calc(100% - 64px)' } },
        }}
      >
        <DialogTitle
          id="settings-title"
          sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pr: 1 }}
        >
          Settings
          <IconButton aria-label="Close settings" onClick={onClose}>
            <CloseIcon fontSize="small" />
          </IconButton>
        </DialogTitle>

        <Box
          sx={{
            flex: 1,
            minHeight: 0,
            display: 'flex',
            flexDirection: { xs: 'column', sm: 'row' },
            borderTop: 1,
            borderColor: 'border.default',
          }}
        >
          {isXs ? (
            <Tabs
              value={currentTab}
              onChange={(e, value) => setCurrentTab(value)}
              variant="scrollable"
              scrollButtons="auto"
              aria-label="Settings sections"
              sx={{ flex: 'none', borderBottom: 1, borderColor: 'border.default' }}
            >
              {SECTIONS.map((label) => (
                <Tab key={label} label={label} />
              ))}
            </Tabs>
          ) : (
            <Box
              component="nav"
              aria-label="Settings sections"
              sx={{
                width: 200,
                flex: 'none',
                p: 1.5,
                borderRight: 1,
                borderColor: 'border.default',
                overflowY: 'auto',
              }}
            >
              <List disablePadding>
                {SECTIONS.map((label, index) => (
                  <ListItemButton
                    key={label}
                    selected={currentTab === index}
                    aria-current={currentTab === index ? 'page' : undefined}
                    onClick={() => setCurrentTab(index)}
                    sx={{
                      minHeight: 44,
                      mb: 0.5,
                      '&.Mui-selected, &.Mui-selected:hover': { bgcolor: 'surface.hover' },
                    }}
                  >
                    <ListItemText
                      primary={label}
                      primaryTypographyProps={{
                        fontSize: 14,
                        fontWeight: currentTab === index ? 600 : 500,
                      }}
                    />
                  </ListItemButton>
                ))}
              </List>
            </Box>
          )}

          <Box
            component="section"
            aria-label={SECTIONS[currentTab]}
            sx={{ flex: 1, minWidth: 0, minHeight: 0, overflowY: 'auto', px: { xs: 2, sm: 3 }, pb: 2 }}
          >
            {panes[currentTab]()}
          </Box>
        </Box>

        <DialogActions
          sx={{
            justifyContent: 'space-between',
            borderTop: 1,
            borderColor: 'border.default',
          }}
        >
          <Typography sx={{ fontSize: 13, color: 'text.muted' }}>
            Settings are saved automatically
          </Typography>
          <Button onClick={onClose} variant={toolsFormOpen ? 'outlined' : 'contained'}>
            Done
          </Button>
        </DialogActions>
      </Dialog>

      {voicesDialog}

      <ConfirmDialog
        open={Boolean(voiceToRemove)}
        title="Remove this voice?"
        message="The voice model is deleted from this browser. You can download it again later."
        confirmLabel="Remove"
        destructive
        onClose={() => setVoiceToRemove(null)}
        onConfirm={() => {
          const id = voiceToRemove;
          setVoiceToRemove(null);
          handleRemoveVoice(id);
        }}
      />

      <ConfirmDialog
        open={Boolean(mcpToRemove)}
        title={mcpToRemove ? `Remove ${mcpToRemove.name}?` : 'Remove server?'}
        message="Sparky stops using this MCP server and its tools. You can add it again later."
        confirmLabel="Remove"
        destructive
        busy={mcpSaving}
        onClose={() => setMcpToRemove(null)}
        onConfirm={handleConfirmRemoveMcp}
      />
    </>
  );
}

export default SettingsModal;
