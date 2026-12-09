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
  TuneOutlined as GeneralIcon,
  PaletteOutlined as AppearanceIcon,
  BuildOutlined as ToolsIcon,
  AutoAwesomeOutlined as SkillsIcon,
  ExtensionOutlined as AppsIcon,
  GroupsOutlined as TeamsIcon,
  ShieldOutlined as PrivacyIcon,
} from '@mui/icons-material';
import { useSettings } from '../../hooks';
import { ACCENTS, resolveAccent } from '../../styles/themes';
import * as tts from '@diffusionstudio/vits-web';
import { useAuth } from '../auth/AuthProvider';
import { ConfirmDialog } from '../common';
import { NameAvatar } from '../admin/adminUi';
import ConnectedAppsPane from './ConnectedAppsPane';
import ToolsPane from '../settings/ToolsPane';
import SkillsPane from '../settings/SkillsPane';
import TeamsPane from '../settings/TeamsPane';
import { useNavigate } from 'react-router-dom';

const SECTIONS = ['General', 'Appearance', 'Tools', 'Skills', 'Connected apps', 'Teams', 'Privacy'];
const SECTION_ICONS = [GeneralIcon, AppearanceIcon, ToolsIcon, SkillsIcon, AppsIcon, TeamsIcon, PrivacyIcon];
const SKILLS_TAB = 3;
const CONNECTED_APPS_TAB = 4;
const TEAMS_TAB = 5;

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

/** One setting: title and helper text on the left, control on the right. Lives inside a SettingCard. */
function SettingRow({ label, description, children, id }) {
  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'center',
        flexWrap: 'wrap',
        gap: 1.5,
        px: 2.25,
        py: 1.5,
        minHeight: 64,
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

/** A bordered card that holds setting rows separated by dividers. */
function SettingCard({ children }) {
  return (
    <Box
      sx={{
        border: 1,
        borderColor: 'border.default',
        borderRadius: '14px',
        bgcolor: 'surface.paper',
        overflow: 'hidden',
        '& > * + *': { borderTop: 1, borderColor: 'border.default' },
      }}
    >
      {children}
    </Box>
  );
}

/** A section header with its card. */
function SettingGroup({ title, children }) {
  return (
    <Box component="section" sx={{ mb: 3 }}>
      {title ? (
        <Typography component="h3" sx={{ fontSize: 13, fontWeight: 600, color: 'text.muted', mb: 1.25 }}>
          {title}
        </Typography>
      ) : null}
      <SettingCard>{children}</SettingCard>
    </Box>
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
  const navigate = useNavigate();

  // Voice management state
  const [availableVoices, setAvailableVoices] = useState({});
  const [storedVoices, setStoredVoices] = useState([]);
  const [downloadingVoice, setDownloadingVoice] = useState(null);
  const [downloadProgress, setDownloadProgress] = useState(0);
  const [voicesLoading, setVoicesLoading] = useState(true);
  const [voicesDialogOpen, setVoicesDialogOpen] = useState(false);
  const [voiceToRemove, setVoiceToRemove] = useState(null);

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
      <SettingGroup title="Notifications">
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
      </SettingGroup>

      <SettingGroup title="Chats">
      <SettingRow label="Auto-save chats" description="Save chat history automatically">
        <Switch
          checked={Boolean(settings.autoSave)}
          onChange={() => handleSettingChange('autoSave')}
          inputProps={{ 'aria-label': 'Auto-save chats' }}
        />
      </SettingRow>
      </SettingGroup>

      <SettingGroup title="Voice">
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
      </SettingGroup>
    </Box>
  );

  const renderAppearance = () => (
    <Box>
      <SettingGroup title="Appearance">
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
      </SettingGroup>
    </Box>
  );

  const renderTools = () => <ToolsPane enabled={isOpen && currentTab === 2} />;

  const renderSkills = () => (
    <SkillsPane
      enabled={isOpen && currentTab === SKILLS_TAB}
      onOpenChat={(chatId) => {
        onClose();
        navigate(`/chat/${encodeURIComponent(chatId)}`);
      }}
    />
  );

  const renderPrivacy = () => (
    <Box>
      <SettingGroup title="Analytics">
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
      </SettingGroup>

      <SettingGroup title="How your data is handled">
      <Box
        component="ul"
        sx={{
          m: 0,
          py: 2,
          pl: 5,
          pr: 2.25,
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
      </SettingGroup>
    </Box>
  );

  const renderConnectedApps = () => <ConnectedAppsPane enabled={isOpen && currentTab === CONNECTED_APPS_TAB} />;

  const renderTeams = () => (
    <TeamsPane
      enabled={isOpen && currentTab === TEAMS_TAB}
      onOpenDocuments={(teamId) => {
        onClose();
        navigate(`/documents?team=${encodeURIComponent(teamId)}`);
      }}
    />
  );

  const panes = [renderGeneral, renderAppearance, renderTools, renderSkills, renderConnectedApps, renderTeams, renderPrivacy];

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
        fullWidth
        fullScreen={isXs}
        aria-label="Settings"
        PaperProps={{
          sx: {
            maxWidth: { sm: 920 },
            width: { sm: 'calc(100% - 32px)' },
            height: { sm: 640 },
            maxHeight: { sm: 'calc(100% - 64px)' },
            overflow: 'hidden',
          },
        }}
      >
        <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: { xs: 'column', sm: 'row' } }}>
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
              sx={{
                width: 240,
                flex: 'none',
                boxSizing: 'border-box',
                bgcolor: 'surface.sidebar',
                borderRight: 1,
                borderColor: 'border.default',
                px: 1.5,
                py: 2.5,
                display: 'flex',
                flexDirection: 'column',
                gap: 2.25,
                overflowY: 'auto',
              }}
            >
              {user ? (
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, px: 1, minWidth: 0 }}>
                  <NameAvatar name={user.username || user.email || '?'} size={40} />
                  <Box sx={{ minWidth: 0 }}>
                    <Typography noWrap sx={{ fontWeight: 600, fontSize: 14 }}>
                      {user.username}
                    </Typography>
                    {user.email ? (
                      <Typography noWrap sx={{ fontSize: 12, color: 'text.muted' }}>
                        {user.email}
                      </Typography>
                    ) : null}
                  </Box>
                </Box>
              ) : null}
              <Box component="nav" aria-label="Settings sections">
                <List disablePadding>
                  {SECTIONS.map((label, index) => {
                    const Icon = SECTION_ICONS[index];
                    const active = currentTab === index;
                    return (
                      <ListItemButton
                        key={label}
                        selected={active}
                        aria-current={active ? 'page' : undefined}
                        onClick={() => setCurrentTab(index)}
                        sx={{
                          minHeight: 40,
                          mb: 0.25,
                          gap: 1.25,
                          borderRadius: '10px',
                          color: active ? 'text.primary' : 'text.secondary',
                          '&.Mui-selected, &.Mui-selected:hover': { bgcolor: 'surface.hover' },
                        }}
                      >
                        <Icon sx={{ fontSize: 20, color: active ? 'primary.main' : 'text.muted' }} />
                        <ListItemText
                          primary={label}
                          primaryTypographyProps={{ fontSize: 14, fontWeight: active ? 600 : 500 }}
                        />
                      </ListItemButton>
                    );
                  })}
                </List>
              </Box>
            </Box>
          )}

          <Box sx={{ flex: 1, minWidth: 0, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
            <Box sx={{ display: 'flex', alignItems: 'center', px: { xs: 2, sm: 3.5 }, pt: 2.5, pb: 1.5 }}>
              <Typography id="settings-title" component="h2" sx={{ fontSize: 20, fontWeight: 600, flexGrow: 1 }}>
                {SECTIONS[currentTab]}
              </Typography>
              <IconButton aria-label="Close settings" onClick={onClose} sx={{ color: 'text.muted' }}>
                <CloseIcon fontSize="small" />
              </IconButton>
            </Box>
            <Box
              component="section"
              aria-label={SECTIONS[currentTab]}
              sx={{ flex: 1, minWidth: 0, minHeight: 0, overflowY: 'auto', px: { xs: 2, sm: 3.5 }, pb: 2 }}
            >
              {panes[currentTab]()}
            </Box>
            <Box
              sx={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 1,
                px: { xs: 2, sm: 3.5 },
                py: 1.75,
                borderTop: 1,
                borderColor: 'border.default',
              }}
            >
              <Typography sx={{ fontSize: 13, color: 'text.muted', display: 'inline-flex', alignItems: 'center', gap: 0.75 }}>
                <CheckCircleIcon sx={{ fontSize: 16, color: 'success.main' }} />
                Settings are saved automatically
              </Typography>
              <Button onClick={onClose} variant={toolsFormOpen ? 'outlined' : 'contained'}>
                Done
              </Button>
            </Box>
          </Box>
        </Box>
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
    </>
  );
}

export default SettingsModal;
