import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ThemeProvider, createTheme } from '@mui/material/styles';
import ModelPicker from './ModelPicker';
import Composer from './Composer';

jest.mock('./SpeechInput', () => ({ __esModule: true, default: () => null }));

const theme = createTheme();
const wrap = (ui) => <ThemeProvider theme={theme}>{ui}</ThemeProvider>;

const MODELS = [
  { id: 'a', display_name: 'Alpha' },
  { id: 'b', display_name: 'Beta' },
];

function Harness({ switching = false, onPicked }) {
  const inputRef = React.useRef(null);
  const [disabled, setDisabled] = React.useState(false);
  return (
    <Composer
      value=""
      onChange={() => {}}
      onKeyDown={() => {}}
      placeholder="Message"
      isSmallMobile={false}
      attachedFiles={[]}
      onRemoveAttachment={() => {}}
      onFilesSelected={() => {}}
      isDragging={false}
      onDrop={() => {}}
      onDragOver={() => {}}
      onDragLeave={() => {}}
      researchMode={false}
      onToggleResearch={() => {}}
      models={MODELS}
      modelValue="a"
      onModelChange={() => switching && setDisabled(true)}
      modelDisabled={disabled}
      inputRef={inputRef}
      onTranscript={() => {}}
      speechDisabled={false}
      speechLanguage="en-US"
      pauseWhileAssistantSpeaks={false}
      onSend={() => {}}
      canSend
      connectionStatus="Connected"
      reconnectionError={null}
      sendBlockedReason=""
      notice={null}
      onDismissNotice={() => {}}
      autocomplete={null}
      onPickedSpy={onPicked}
    />
  );
}

const input = () => screen.getByRole('combobox', { name: 'Message Sparky' });
const trigger = () => screen.getByRole('button', { name: /^Model:/ });

describe('model picker focus', () => {
  test('picking an option focuses the message input', async () => {
    render(wrap(<Harness />));
    await userEvent.click(trigger());
    await userEvent.click(screen.getByRole('option', { name: 'Beta' }));
    await waitFor(() => expect(input()).toHaveFocus());
  });

  test('picking with the keyboard focuses the message input', async () => {
    render(wrap(<Harness />));
    await userEvent.click(trigger());
    await userEvent.tab();
    screen.getByRole('option', { name: 'Beta' }).focus();
    await userEvent.keyboard('{Enter}');
    await waitFor(() => expect(input()).toHaveFocus());
  });

  test('picking while the trigger becomes disabled still focuses the input', async () => {
    render(wrap(<Harness switching />));
    await userEvent.click(trigger());
    await userEvent.click(screen.getByRole('option', { name: 'Beta' }));
    await waitFor(() => expect(trigger()).toBeDisabled());
    await waitFor(() => expect(input()).toHaveFocus());
  });

  test('Escape returns focus to the trigger', async () => {
    render(wrap(<Harness />));
    await userEvent.click(trigger());
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(trigger()).toHaveFocus());
    expect(input()).not.toHaveFocus();
  });
});

describe('ModelPicker onPicked', () => {
  test('fires after picking, not on click-away or Escape', async () => {
    const onPicked = jest.fn();
    render(wrap(<ModelPicker models={MODELS} value="a" onChange={() => {}} onPicked={onPicked} />));
    await userEvent.click(screen.getByRole('button', { name: /^Model:/ }));
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull());
    await userEvent.click(screen.getByRole('button', { name: /^Model:/ }));
    // eslint-disable-next-line testing-library/no-node-access
    await userEvent.click(document.querySelector('.MuiBackdrop-root'));
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull());
    expect(onPicked).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole('button', { name: /^Model:/ }));
    await userEvent.click(screen.getByRole('option', { name: 'Beta' }));
    await waitFor(() => expect(onPicked).toHaveBeenCalledTimes(1));
  });
});
