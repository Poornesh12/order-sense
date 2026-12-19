import { Box, Button, Typography } from '@mui/material';
import { Link } from 'react-router';

export default function PageNotFound() {
  return (
    <Box
      sx={{ display: 'grid', placeItems: 'center', minHeight: '60vh', textAlign: 'center', px: 2 }}
    >
      <Box>
        <Typography
          sx={{
            fontSize: { xs: 72, sm: 104 },
            fontWeight: 800,
            letterSpacing: '-0.05em',
            lineHeight: 1,
            color: 'primary.main',
          }}
        >
          404
        </Typography>
        <Typography variant="h5" sx={{ mt: 1.5 }}>
          This page took a different route
        </Typography>
        <Typography sx={{ color: 'text.secondary', mt: 1, mb: 3 }}>
          It doesn’t exist, or you don’t have access to it.
        </Typography>
        <Button component={Link} to="/" variant="contained">
          Back to dashboard
        </Button>
      </Box>
    </Box>
  );
}
