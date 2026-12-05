import React from 'react';
import { render, screen } from '@testing-library/react';
import { ThemeProvider } from '@mui/material/styles';
import { createAppTheme } from '../../styles/themes';
import Sidebar from './Sidebar';

const chat = (id, unread = 0, extra = {}) => ({
  chat_id: id,
  chat_name: id,
  updated_at: new Date().toISOString(),
  unread_count: unread,
  unread: unread > 0,
  ...extra,
});

const renderSidebar = (props = {}) =>
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <Sidebar
        chats={[chat('quiet'), chat('loud', 1)]}
        archivedChats={[]}
        currentChatId={null}
        getChatTitle={(c) => c.chat_name}
        onSelectChat={() => {}}
        onNewChat={() => {}}
        user={{ username: 'diego' }}
        {...props}
      />
    </ThemeProvider>
  );

test('an unread chat shows a dot, an accessible label and a bold title; a read one does not', () => {
  renderSidebar();
  const loud = screen.getByRole('button', { name: /^loud/ });
  expect(loud).toHaveTextContent('Unread messages');
  expect(screen.getAllByTestId('unread-dot')).toHaveLength(1);
  expect(screen.getByText('loud')).toHaveStyle('font-weight: 600');
  expect(screen.getByRole('button', { name: /^quiet/ })).not.toHaveTextContent('Unread messages');
  expect(screen.queryByTestId('unread-badge')).toBeNull();
});

test('a count badge appears from two messages and caps at 9+', () => {
  renderSidebar({ chats: [chat('a', 3), chat('b', 12)] });
  const badges = screen.getAllByTestId('unread-badge').map((n) => n.textContent);
  expect(badges.sort()).toEqual(['3', '9+']);
});

test('the open chat never shows as unread', () => {
  renderSidebar({ currentChatId: 'loud' });
  expect(screen.queryByTestId('unread-dot')).toBeNull();
});

test('legacy rows without unread fields render as read', () => {
  renderSidebar({ chats: [{ chat_id: 'old', chat_name: 'old', updated_at: new Date().toISOString() }] });
  expect(screen.queryByTestId('unread-dot')).toBeNull();
});

test('the collapsed Scheduled section shows a dot when a scheduled chat is unread', () => {
  renderSidebar({ chats: [chat('run', 1, { scheduled_task: { task_id: 't', run_id: 'r' } })] });
  expect(screen.getByTestId('scheduled-unread-dot')).toBeInTheDocument();
});
