import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import Composer from './Composer';

jest.mock('./SpeechInput', () => ({ __esModule: true, default: () => null }));
jest.mock('./ModelPicker', () => ({ __esModule: true, default: () => null }));

const baseProps = (over = {}) => ({
  value: '',
  onChange: () => {},
  onKeyDown: () => {},
  placeholder: 'Message',
  isSmallMobile: false,
  attachedFiles: [],
  onRemoveAttachment: () => {},
  onFilesSelected: () => {},
  isDragging: false,
  onDrop: () => {},
  onDragOver: () => {},
  onDragLeave: () => {},
  researchMode: false,
  onToggleResearch: () => {},
  models: [],
  modelValue: '',
  onModelChange: () => {},
  modelDisabled: false,
  onTranscript: () => {},
  speechDisabled: false,
  speechLanguage: 'en-US',
  pauseWhileAssistantSpeaks: false,
  onSend: jest.fn(),
  canSend: true,
  connectionStatus: 'Connected',
  reconnectionError: null,
  sendBlockedReason: '',
  notice: null,
  onDismissNotice: () => {},
  autocomplete: null,
  ...over,
});

describe('Composer stop control', () => {
  test('the send button is a Stop button while a turn runs, and Stop sends the stop', async () => {
    const onStop = jest.fn();
    const props = baseProps({ isWorking: true, onStop });
    render(<Composer {...props} />);
    expect(screen.queryByRole('button', { name: 'Send message' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(onStop).toHaveBeenCalledTimes(1);
    expect(props.onSend).not.toHaveBeenCalled();
  });

  test('Esc does not stop the turn', async () => {
    const onStop = jest.fn();
    render(<Composer {...baseProps({ isWorking: true, onStop })} />);
    await userEvent.type(screen.getByRole('combobox', { name: 'Message Sparky' }), '{Escape}');
    screen.getByRole('button', { name: 'Stop' }).focus();
    await userEvent.keyboard('{Escape}');
    expect(onStop).not.toHaveBeenCalled();
  });

  test('when nothing runs the normal send button is back', async () => {
    const props = baseProps({ isWorking: false, onStop: jest.fn() });
    render(<Composer {...props} />);
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Send message' }));
    expect(props.onSend).toHaveBeenCalledTimes(1);
  });
});
