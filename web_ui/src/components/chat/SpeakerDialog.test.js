import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import SpeakerDialog from './SpeakerDialog';

const setup = (props = {}) => {
  const handlers = { onSave: jest.fn(), onClear: jest.fn(), onClose: jest.fn() };
  render(<SpeakerDialog open {...handlers} {...props} />);
  return handlers;
};

describe('SpeakerDialog', () => {
  test('saves the trimmed name', () => {
    const { onSave } = setup();
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: '  Claude ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(onSave).toHaveBeenCalledWith('Claude');
  });

  test('Save is disabled without a name and Clear without a current speaker', () => {
    setup();
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Clear' })).toBeDisabled();
  });

  test('starts from the current speaker and Clear hands the chat back to the owner', () => {
    const { onClear } = setup({ speaker: 'Claude' });
    expect(screen.getByLabelText('Name')).toHaveValue('Claude');
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    expect(onClear).toHaveBeenCalled();
  });

  test('a name that means the owner or the system cannot be saved', () => {
    const { onSave } = setup();
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'The Owner' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(screen.getByText(/means you or Sparky/)).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
  });

  test('the name field is capped at 60 characters', () => {
    setup();
    expect(screen.getByLabelText('Name')).toHaveAttribute('maxlength', '60');
  });
});
