import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Box, Typography, Button } from '@mui/material';
import ChatBubbleOutlineIcon from '@mui/icons-material/ChatBubbleOutline';
import TerminalOutlinedIcon from '@mui/icons-material/TerminalOutlined';
import HubOutlinedIcon from '@mui/icons-material/HubOutlined';
import AttachFileOutlinedIcon from '@mui/icons-material/AttachFileOutlined';
import { useAuth } from '../components/auth/AuthProvider';
import { SparkMark } from '../components/common';

const FEATURES = [
  {
    Icon: ChatBubbleOutlineIcon,
    title: 'Conversations',
    description: 'Chat with an agent that keeps the context of each conversation.',
  },
  {
    Icon: TerminalOutlinedIcon,
    title: 'Tools',
    description: 'Web fetch, search, files, git and shell through MCP servers.',
  },
  {
    Icon: HubOutlinedIcon,
    title: 'Memory',
    description: 'Builds a knowledge graph from past chats and research, in the background.',
  },
  {
    Icon: AttachFileOutlinedIcon,
    title: 'Files and resources',
    description: 'Attach files and reference resources with @ while you type.',
  },
];

function Home() {
  const navigate = useNavigate();
  const { isAuthenticated } = useAuth();

  return (
    <Box
      sx={{
        minHeight: '100vh',
        bgcolor: 'background.default',
        color: 'text.primary',
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      <Box component="header" sx={{ px: 3, borderBottom: 1, borderColor: 'border.default' }}>
        <Box
          sx={{
            maxWidth: 1080,
            mx: 'auto',
            minHeight: 72,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 1.5,
          }}
        >
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
            <SparkMark size={22} />
            <Typography component="span" sx={{ fontWeight: 600, fontSize: 16, letterSpacing: '-0.01em' }}>
              Sparky
            </Typography>
          </Box>
          <Box component="nav" sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            {isAuthenticated ? (
              <Button variant="outlined" onClick={() => navigate('/chat')}>
                Open chat
              </Button>
            ) : (
              <>
                <Button variant="text" onClick={() => navigate('/login')}>
                  Log in
                </Button>
                <Button variant="outlined" onClick={() => navigate('/register')}>
                  Sign up
                </Button>
              </>
            )}
          </Box>
        </Box>
      </Box>

      <Box
        component="main"
        sx={{
          flex: 1,
          px: 3,
          pt: { xs: 8, md: 12 },
          pb: { xs: 8, md: 9 },
        }}
      >
        <Box
          sx={{
            maxWidth: 1080,
            mx: 'auto',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: { xs: 9, md: 12 },
          }}
        >
          <Box
            component="section"
            sx={{
              maxWidth: 720,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              textAlign: 'center',
              gap: 3,
            }}
          >
            <Typography
              variant="h1"
              sx={{
                m: 0,
                fontSize: 'clamp(36px, 6vw, 52px)',
                fontWeight: 600,
                letterSpacing: '-0.025em',
                lineHeight: 1.15,
              }}
            >
              An agent that remembers your work
            </Typography>
            <Typography sx={{ color: 'text.secondary', fontSize: 18, maxWidth: 560 }}>
              Chat, research with cited sources, and run tools. Sparky keeps what it learns for next time.
            </Typography>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 1.5, pt: 1 }}>
              <Button
                variant="contained"
                onClick={() => navigate(isAuthenticated ? '/chat' : '/login')}
              >
                Start chatting
              </Button>
              {!isAuthenticated && (
                <Button variant="outlined" onClick={() => navigate('/login')}>
                  Log in
                </Button>
              )}
            </Box>
          </Box>

          <Box
            component="section"
            aria-labelledby="home-features"
            sx={{
              width: '100%',
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
              pt: 5,
              borderTop: 1,
              borderColor: 'border.default',
            }}
          >
            <Typography
              id="home-features"
              component="h2"
              sx={{ fontSize: 13, fontWeight: 500, color: 'text.muted', textAlign: 'center' }}
            >
              What Sparky can do
            </Typography>
            <Box
              sx={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
                gap: '40px 32px',
              }}
            >
              {FEATURES.map(({ Icon, title, description }) => (
                <Box key={title} sx={{ display: 'flex', flexDirection: 'column', gap: 1.25 }}>
                  <Icon aria-hidden="true" sx={{ fontSize: 20, color: 'text.muted' }} />
                  <Typography component="h3" sx={{ m: 0, fontSize: 15, fontWeight: 600 }}>
                    {title}
                  </Typography>
                  <Typography sx={{ m: 0, fontSize: 14, color: 'text.secondary' }}>
                    {description}
                  </Typography>
                </Box>
              ))}
            </Box>
          </Box>
        </Box>
      </Box>

      <Box
        component="footer"
        sx={{ display: 'flex', justifyContent: 'center', py: 3.5, px: 3, borderTop: 1, borderColor: 'border.default' }}
      >
        <Typography component="span" sx={{ fontSize: 12, color: 'text.muted' }}>
          Sparky
        </Typography>
      </Box>
    </Box>
  );
}

export default Home;
