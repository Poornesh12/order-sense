import { Box } from '@mui/material';
import { useEffect, useState } from 'react';
import { Outlet, useSearchParams } from 'react-router';

import { useAppDispatch } from '../../hooks/store';
import { openConversation, toggleAssistant } from '../../redux/reducer/assistantSlice';

import AssistantDrawer from '../Assistant/AssistantDrawer';
import Header from './Header';
import Sidenav from './Sidenav';

/** `?assistant=<conversation id>` (links in notifications) opens the drawer on that conversation. */
function useAssistantLink() {
  const [params, setParams] = useSearchParams();
  const dispatch = useAppDispatch();
  const conversation = params.get('assistant');
  useEffect(() => {
    if (!conversation) return;
    dispatch(toggleAssistant(true));
    dispatch(openConversation(conversation));
    setParams(
      (p) => {
        p.delete('assistant');
        return p;
      },
      { replace: true },
    );
  }, [conversation, dispatch, setParams]);
}

export default function AppLayout() {
  useAssistantLink();
  const [mobileOpen, setMobileOpen] = useState(false);
  return (
    <Box sx={{ display: 'flex', minHeight: '100vh', bgcolor: 'background.default' }}>
      <Sidenav mobileOpen={mobileOpen} onClose={() => setMobileOpen(false)} />
      <Box sx={{ flexGrow: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
        <Header onMenu={() => setMobileOpen(true)} />
        <Box
          component="main"
          sx={{
            flexGrow: 1,
            px: { xs: 2, sm: 3, lg: 5 },
            py: { xs: 3, sm: 4 },
            maxWidth: 1400,
            width: '100%',
            mx: 'auto',
          }}
        >
          <Outlet />
        </Box>
      </Box>
      <AssistantDrawer />
    </Box>
  );
}
