import { Box, CircularProgress } from '@mui/material';

import { LogoMark } from './Logo';

export default function SplashScreen() {
  return (
    <Box
      sx={{
        height: '100vh',
        display: 'grid',
        placeItems: 'center',
        bgcolor: 'background.default',
      }}
    >
      <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2.5 }}>
        <LogoMark size={44} />
        <CircularProgress size={22} thickness={5} />
      </Box>
    </Box>
  );
}
