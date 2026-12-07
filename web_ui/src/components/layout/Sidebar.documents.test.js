import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { ThemeProvider } from '@mui/material/styles';
import { createAppTheme } from '../../styles/themes';
import Sidebar from './Sidebar';

const renderSidebar = (props = {}) =>
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <Sidebar chats={[]} archivedChats={[]} getChatTitle={(c) => c.chat_name} user={null} {...props} />
    </ThemeProvider>
  );

test('Documents entry opens the page and marks the current page', () => {
  const onOpenDocuments = jest.fn();
  renderSidebar({ onOpenDocuments, documentsActive: true });
  const entry = screen.getByRole('button', { name: 'Documents' });
  expect(entry).toHaveAttribute('aria-current', 'page');
  fireEvent.click(entry);
  expect(onOpenDocuments).toHaveBeenCalled();
});

test('no Documents entry without a handler', () => {
  renderSidebar();
  expect(screen.queryByRole('button', { name: 'Documents' })).toBeNull();
});
