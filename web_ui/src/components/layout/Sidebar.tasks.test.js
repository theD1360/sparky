import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { ThemeProvider } from '@mui/material/styles';
import { createAppTheme } from '../../styles/themes';
import Sidebar from './Sidebar';

const chat = (id, scheduled) => ({
  chat_id: id,
  chat_name: id,
  updated_at: new Date().toISOString(),
  scheduled_task: scheduled ? { task_id: 't', run_id: 'r' } : null,
});

const renderSidebar = (props = {}) =>
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <Sidebar
        chats={[chat('normal chat'), chat('run chat', true)]}
        archivedChats={[]}
        currentChatId={null}
        getChatTitle={(c) => c.chat_name}
        onSelectChat={() => {}}
        onNewChat={() => {}}
        onOpenTasks={() => {}}
        user={{ username: 'diego' }}
        {...props}
      />
    </ThemeProvider>
  );

test('scheduled chats sit in a collapsed Scheduled section', () => {
  renderSidebar();
  expect(screen.getByText('normal chat')).toBeInTheDocument();
  expect(screen.queryByText('run chat')).toBeNull();
  const toggle = screen.getByRole('button', { name: /Scheduled \(1\)/ });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(toggle);
  expect(screen.getByText('run chat')).toBeInTheDocument();
});

test('the open chat is never hidden inside the collapsed section', () => {
  renderSidebar({ currentChatId: 'run chat' });
  expect(screen.getByText('run chat')).toBeInTheDocument();
});

test('Tasks entry opens the page and shows the dot: red for a failure', () => {
  const onOpenTasks = jest.fn();
  const { rerender } = renderSidebar({ onOpenTasks });
  expect(screen.queryByTestId('tasks-dot')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Tasks' }));
  expect(onOpenTasks).toHaveBeenCalled();
  rerender(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <Sidebar chats={[]} archivedChats={[]} getChatTitle={(c) => c.chat_name} onOpenTasks={onOpenTasks} tasksIndicator="failed" user={null} />
    </ThemeProvider>
  );
  expect(screen.getByTestId('tasks-dot')).toBeInTheDocument();
  expect(screen.getByText('A task run failed')).toBeInTheDocument();
});

test('the Scheduled group shows a dot while it holds an unseen finished run', () => {
  const chats = [chat('normal chat'), { ...chat('run chat', true), scheduled_task: { task_id: 't', run_id: 'r-new' } }];
  const { rerender } = renderSidebar({ chats, unseenRunIds: new Set(['someone-else']) });
  expect(screen.queryByTestId('scheduled-dot')).toBeNull();
  rerender(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <Sidebar chats={chats} archivedChats={[]} getChatTitle={(c) => c.chat_name} unseenRunIds={new Set(['r-new'])} user={null} />
    </ThemeProvider>
  );
  expect(screen.getByTestId('scheduled-dot')).toBeInTheDocument();
});
