import React from 'react';
import { render, screen } from '@testing-library/react';
import { ThemeProvider } from '@mui/material/styles';
import { createAppTheme } from '../../styles/themes';
import ToolMessage from './ToolMessage';
import AutocompleteDropdown from './AutocompleteDropdown';

const renderWithTheme = (ui) =>
  render(<ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>{ui}</ThemeProvider>);

const step = (name, args, state = 'done') => ({ name, args, state, result: 'ok', callId: 'c1' });

test('reading a skill shows a "Used skill" chip in the turn\'s tool list', () => {
  renderWithTheme(<ToolMessage step={step('read_file', { file_path: '/skills/built-in/deep-dive/SKILL.md' })} />);
  expect(screen.getByText('Used skill: deep-dive')).toBeInTheDocument();
  expect(screen.getByText('built-in')).toBeInTheDocument();
  expect(screen.queryByText('/skills/built-in/deep-dive/SKILL.md')).toBeNull();
});

test('any other file read stays a plain tool step', () => {
  renderWithTheme(<ToolMessage step={step('read_file', { file_path: '/README.md' })} />);
  expect(screen.getByText('read_file')).toBeInTheDocument();
  expect(screen.getByText('/README.md')).toBeInTheDocument();
  expect(screen.queryByText(/Used skill/)).toBeNull();
});

test('a skill the user pinned shows the same chip', () => {
  renderWithTheme(<ToolMessage step={step('use_skill', { name: 'pdf-forms', pinned: true })} />);
  expect(screen.getByText('Used skill: pdf-forms')).toBeInTheDocument();
  expect(screen.getByText('pinned by you')).toBeInTheDocument();
});

test('the slash menu marks skills and lists their descriptions', () => {
  renderWithTheme(
    <AutocompleteDropdown
      id="menu"
      type="prompt"
      selectedIndex={0}
      onSelect={() => {}}
      items={[
        { name: 'deep-dive', description: 'Explore a topic', kind: 'skill' },
        { name: 'ask', description: 'Ask a question' },
      ]}
    />
  );
  expect(screen.getAllByRole('option')).toHaveLength(2);
  expect(screen.getByText('/deep-dive')).toBeInTheDocument();
  expect(screen.getByText('Explore a topic')).toBeInTheDocument();
  expect(screen.getAllByText('skill')).toHaveLength(1); // prompts carry no tag
});
