import { Box, Typography } from '@mui/material';

import { brand } from '../styles/theme';

export function LogoMark({ size = 32 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="9" fill={brand.lime} />
      <circle cx="10" cy="21" r="3.2" fill={brand.navy} />
      <circle cx="22" cy="11" r="3.2" fill={brand.navy} />
      <path
        d="M10 21c0-6 12-4 12-10"
        stroke={brand.navy}
        strokeWidth="2.4"
        fill="none"
        strokeLinecap="round"
      />
    </svg>
  );
}

export default function Logo({ inverted = false }: { inverted?: boolean }) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
      <LogoMark />
      <Typography
        component="span"
        sx={{
          fontWeight: 750,
          fontSize: '1.15rem',
          letterSpacing: '-0.02em',
          color: inverted ? '#fff' : 'text.primary',
        }}
      >
        Order
        <Box component="span" sx={{ color: 'primary.main' }}>
          Sense
        </Box>
      </Typography>
    </Box>
  );
}
