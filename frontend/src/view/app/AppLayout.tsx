import { Box } from '@mui/material';
import { useState } from 'react';
import { Outlet } from 'react-router';

import AssistantDrawer from '../Assistant/AssistantDrawer';
import Header from './Header';
import Sidenav from './Sidenav';

export default function AppLayout() {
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
