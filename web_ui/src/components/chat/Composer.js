import React from 'react';
import { Box, CircularProgress, IconButton, InputBase, ButtonBase, Tooltip } from '@mui/material';
import { alpha } from '@mui/material/styles';
import {
  Add as AddIcon,
  ArrowUpward as ArrowUpIcon,
  Check as CheckIcon,
  Close as CloseIcon,
  ErrorOutline as ErrorIcon,
  InsertDriveFileOutlined as FileIcon,
  Search as SearchIcon,
  Stop as StopIcon,
} from '@mui/icons-material';
import AutocompleteDropdown from './AutocompleteDropdown';
import ModelPicker from './ModelPicker';
import SpeechInput from './SpeechInput';
import { pulseSx } from './animations';
import { AttachmentDescription, AttachmentMenu, AttachmentThumb } from './attachments';

function AttachmentChip({ file, onRemove }) {
  const failed = Boolean(file.error);
  const ready = !file.uploading && !failed;
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5, maxWidth: 260 }}>
    <Box
      title={file.error || file.name}
      sx={{
        display: 'flex',
        alignItems: 'center',
        gap: 0.75,
        maxWidth: 220,
        height: 36,
        pl: 1.25,
        pr: 0.5,
        border: '1px solid',
        borderColor: failed ? 'error.main' : 'border.strong',
        borderRadius: '999px',
        fontSize: 13,
        color: failed ? 'error.main' : 'text.secondary',
      }}
    >
      {file.uploading ? (
        <CircularProgress size={14} thickness={5} aria-label="Uploading" />
      ) : failed ? (
        <ErrorIcon sx={{ fontSize: 16 }} />
      ) : (
        <AttachmentThumb file={file} size={24} fallback={<FileIcon sx={{ fontSize: 16 }} />} />
      )}
      <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
        {file.name}
        {failed ? ' (failed)' : ''}
      </Box>
      {ready && <AttachmentMenu file={file} />}
      <IconButton size="small" aria-label={`Remove ${file.name}`} onClick={() => onRemove(file.id)} sx={{ width: 28, height: 28 }}>
        <CloseIcon sx={{ fontSize: 16 }} />
      </IconButton>
    </Box>
    {ready && <AttachmentDescription description={file.description} sx={{ pl: 1.25 }} />}
    </Box>
  );
}

function ConnectionStatus({ status, error }) {
  if (status === 'Connected') return null;
  const label = status === 'Disconnected' || status === 'Error' ? 'Disconnected' : 'Reconnecting…';
  const pulsing = label === 'Reconnecting…';
  return (
    <Box
      role="status"
      title={error || undefined}
      sx={{ display: 'flex', alignItems: 'center', gap: 0.75, color: 'text.muted', fontSize: 12, whiteSpace: 'nowrap' }}
    >
      <Box
        aria-hidden
        sx={{
          width: 7,
          height: 7,
          borderRadius: '50%',
          bgcolor: pulsing ? 'warning.main' : 'error.main',
          ...(pulsing ? pulseSx('0s') : {}),
        }}
      />
      {label}
    </Box>
  );
}

/**
 * The composer: attachment chips, multiline input, tools row (attach, Research, model, mic, send),
 * disclaimer line with connection status, and the autocomplete popup.
 */
function Composer({
  value,
  onChange,
  onKeyDown,
  inputRef,
  placeholder,
  isSmallMobile,
  attachedFiles,
  onRemoveAttachment,
  onFilesSelected,
  isDragging,
  onDrop,
  onDragOver,
  onDragLeave,
  researchMode,
  onToggleResearch,
  models,
  modelValue,
  onModelChange,
  modelDisabled,
  onTranscript,
  speechDisabled,
  speechLanguage,
  pauseWhileAssistantSpeaks,
  onSend,
  canSend,
  isWorking = false,
  onStop,
  connectionStatus,
  reconnectionError,
  sendBlockedReason,
  notice,
  onDismissNotice,
  autocomplete,
}) {
  const fileInputRef = React.useRef(null);
  const listboxId = React.useId();
  const autocompleteOpen = Boolean(autocomplete && autocomplete.items.length > 0);

  return (
    <Box
      sx={{
        width: '100%',
        maxWidth: 740,
        mx: 'auto',
        boxSizing: 'border-box',
        px: { xs: 1.5, sm: 3 },
        pb: 'max(env(safe-area-inset-bottom), 12px)',
        pt: 1,
        flexShrink: 0,
      }}
    >
      <Box sx={{ position: 'relative' }}>
        {autocomplete && autocomplete.items.length > 0 && (
          <AutocompleteDropdown
            id={listboxId}
            items={autocomplete.items}
            selectedIndex={autocomplete.selectedIndex}
            onSelect={autocomplete.onSelect}
            type={autocomplete.type}
          />
        )}
        {notice && (
          <Box
            role="alert"
            sx={{
              display: 'flex',
              alignItems: 'flex-start',
              gap: 1,
              mb: 1,
              pl: 1.75,
              pr: 0.5,
              py: 0.5,
              borderRadius: '14px',
              border: '1px solid',
              borderColor: (theme) => alpha(theme.palette.error.main, 0.45),
              fontSize: 14,
              lineHeight: 1.5,
              color: 'text.primary',
              overflowWrap: 'anywhere',
            }}
          >
            <ErrorIcon sx={{ fontSize: 20, mt: '9px', color: 'error.main', flexShrink: 0 }} />
            <Box component="span" sx={{ flex: 1, py: '8px' }}>
              {notice}
            </Box>
            {onDismissNotice && (
              <IconButton size="small" aria-label="Dismiss message" onClick={onDismissNotice}>
                <CloseIcon sx={{ fontSize: 18 }} />
              </IconButton>
            )}
          </Box>
        )}
        <Box
          onDrop={onDrop}
          onDragOver={onDragOver}
          onDragEnter={onDragOver}
          onDragLeave={onDragLeave}
          sx={{
            bgcolor: 'surface.raised',
            border: '1px solid',
            borderColor: 'border.strong',
            outline: isDragging ? '2px dashed' : 'none',
            outlineColor: 'border.strong',
            outlineOffset: 2,
            borderRadius: '24px',
            '&:focus-within': { borderColor: 'text.muted' },
            p: '14px 12px 8px 18px',
            display: 'flex',
            flexDirection: 'column',
            gap: 1,
          }}
        >
          {attachedFiles.length > 0 && (
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
              {attachedFiles.map((file) => (
                <AttachmentChip key={file.id} file={file} onRemove={onRemoveAttachment} />
              ))}
            </Box>
          )}
          <InputBase
            inputRef={inputRef}
            value={value}
            onChange={onChange}
            onKeyDown={onKeyDown}
            placeholder={isDragging ? 'Drop files to attach' : placeholder}
            multiline
            minRows={1}
            maxRows={isSmallMobile ? 5 : 10}
            fullWidth
            inputProps={{
              'aria-label': 'Message Sparky',
              role: 'combobox',
              'aria-autocomplete': 'list',
              'aria-haspopup': 'listbox',
              'aria-expanded': autocompleteOpen,
              'aria-controls': autocompleteOpen ? listboxId : undefined,
              'aria-activedescendant': autocompleteOpen ? `${listboxId}-option-${autocomplete.selectedIndex}` : undefined,
            }}
            sx={{ fontSize: 16, lineHeight: 1.5, color: 'text.primary', py: '4px', pr: 1 }}
          />
          <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, ml: '-8px', minWidth: 0 }}>
              <IconButton aria-label="Attach files" onClick={() => fileInputRef.current && fileInputRef.current.click()} sx={{ borderRadius: '50%' }}>
                <AddIcon />
              </IconButton>
              <input ref={fileInputRef} type="file" multiple hidden onChange={onFilesSelected} />
              <ButtonBase
                onClick={onToggleResearch}
                aria-pressed={researchMode}
                sx={{
                  height: 36,
                  px: 1.75,
                  gap: 1,
                  borderRadius: '999px',
                  border: '1px solid',
                  // On: filled, primary text, muted border and a check (no accent colour). Off: outline only.
                  borderColor: researchMode ? 'text.muted' : 'border.strong',
                  fontSize: 14,
                  color: researchMode ? 'text.primary' : 'text.secondary',
                  bgcolor: researchMode ? 'surface.selected' : 'transparent',
                  '&:hover': { bgcolor: researchMode ? 'surface.selected' : 'surface.hover' },
                }}
              >
                {researchMode ? <CheckIcon sx={{ fontSize: 16 }} /> : <SearchIcon sx={{ fontSize: 16 }} />}
                Research
              </ButtonBase>
            </Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, minWidth: 0 }}>
              {models.length > 0 || modelValue ? (
                <ModelPicker
                  models={models}
                  value={modelValue}
                  onChange={onModelChange}
                  disabled={modelDisabled}
                  onPicked={() => inputRef?.current?.focus()}
                />
              ) : null}
              <SpeechInput
                onTranscript={onTranscript}
                disabled={speechDisabled}
                language={speechLanguage}
                pauseWhileAssistantSpeaks={pauseWhileAssistantSpeaks}
              />
              {isWorking && onStop ? (
                // While a turn runs the send button is a Stop button. Esc is not bound to it: only a click
                // (or Enter / Space on the focused button) stops. Sending a message with Enter still replaces the turn.
                <Tooltip title="Stop">
                  <span>
                    <IconButton
                      aria-label="Stop"
                      onClick={onStop}
                      sx={{
                        borderRadius: '50%',
                        bgcolor: 'primary.main',
                        color: 'primary.contrastText',
                        '&:hover': { bgcolor: 'primary.main', opacity: 0.88 },
                      }}
                    >
                      <StopIcon />
                    </IconButton>
                  </span>
                </Tooltip>
              ) : (
                <Tooltip title={!canSend && sendBlockedReason ? sendBlockedReason : 'Send message'}>
                  <span>
                    <IconButton
                      aria-label="Send message"
                      onClick={onSend}
                      disabled={!canSend}
                      sx={{
                        borderRadius: '50%',
                        bgcolor: 'primary.main',
                        color: 'primary.contrastText',
                        '&:hover': { bgcolor: 'primary.main', opacity: 0.88 },
                        '&.Mui-disabled': { bgcolor: 'surface.selected', color: 'text.muted' },
                      }}
                    >
                      <ArrowUpIcon />
                    </IconButton>
                  </span>
                </Tooltip>
              )}
            </Box>
          </Box>
        </Box>
      </Box>
      <Box
        sx={{
          mt: 1,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          position: 'relative',
          minHeight: 20,
          fontSize: 12,
          color: 'text.muted',
          textAlign: 'center',
        }}
      >
        <Box sx={{ position: { sm: 'absolute' }, left: { sm: 0 }, mr: { xs: 1.5, sm: 0 } }}>
          <ConnectionStatus status={connectionStatus} error={reconnectionError} />
        </Box>
        <span>Sparky can make mistakes. Check sources for anything important.</span>
      </Box>
    </Box>
  );
}

export default Composer;
