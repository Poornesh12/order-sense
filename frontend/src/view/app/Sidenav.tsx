import {
  Box,
  Drawer,
  List,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Typography,
} from '@mui/material';
import { NavLink, useLocation } from 'react-router';

import Logo from '../../components/Logo';
import { useCan } from '../../hooks/store';
import { brand } from '../../styles/theme';
import { NAV_ITEMS } from './navigation';

export const SIDENAV_WIDTH = 252;

function NavContent({ onNavigate }: { onNavigate?: () => void }) {
  const can = useCan();
  const { pathname } = useLocation();
  const items = NAV_ITEMS.filter((i) => can(i.permission));
  const sections = [...new Set(items.map((i) => i.section))];

  return (
    <Box
      component="nav"
      aria-label="Main navigation"
      sx={{
        height: '100%',
        display: 'flex',
        flexDirection: 'column',
        background: `linear-gradient(180deg, ${brand.navy} 0%, ${brand.navyDeep} 100%)`,
        color: 'rgba(255,255,255,0.86)',
        px: 1.75,
        py: 2.5,
      }}
    >
      <Box sx={{ px: 1, mb: 3.5 }}>
        <Logo inverted />
      </Box>
      {sections.map((section) => (
        <Box key={section} sx={{ mb: 2.5 }}>
          <Typography
            variant="overline"
            sx={{ px: 1.5, color: 'rgba(255,255,255,0.42)', display: 'block', mb: 0.75 }}
          >
            {section}
          </Typography>
          <List disablePadding sx={{ display: 'grid', gap: 0.5 }}>
            {items
              .filter((i) => i.section === section)
              .map((item) => {
                const active =
                  item.path === '/'
                    ? pathname === '/'
                    : item.path === '/orders'
                      ? pathname.startsWith('/orders') && pathname !== '/orders/new'
                      : pathname.startsWith(item.path);
                return (
                  <ListItemButton
                    key={item.path}
                    component={NavLink}
                    to={item.path}
                    onClick={onNavigate}
                    selected={active}
                    sx={{
                      py: 1,
                      color: 'inherit',
                      position: 'relative',
                      '&:hover': { bgcolor: 'rgba(255,255,255,0.06)' },
                      '&.Mui-selected': {
                        bgcolor: 'rgba(165,207,79,0.14)',
                        color: '#fff',
                        '&:hover': { bgcolor: 'rgba(165,207,79,0.2)' },
                        '&::before': {
                          content: '""',
                          position: 'absolute',
                          left: -14,
                          top: 8,
                          bottom: 8,
                          width: 4,
                          borderRadius: '0 4px 4px 0',
                          bgcolor: brand.lime,
                        },
                      },
                    }}
                  >
                    <ListItemIcon
                      sx={{ minWidth: 38, color: active ? brand.lime : 'rgba(255,255,255,0.6)' }}
                    >
                      {item.icon}
                    </ListItemIcon>
                    <ListItemText
                      primary={item.label}
                      slotProps={{
                        primary: { sx: { fontWeight: active ? 650 : 500, fontSize: 14.5 } },
                      }}
                    />
                  </ListItemButton>
                );
              })}
          </List>
        </Box>
      ))}
      <Box sx={{ flexGrow: 1 }} />
      <Box
        sx={{
          mx: 0.5,
          p: 1.75,
          borderRadius: 3,
          bgcolor: 'rgba(255,255,255,0.05)',
          border: '1px solid rgba(255,255,255,0.08)',
        }}
      >
        <Typography sx={{ fontSize: 13, fontWeight: 600, color: '#fff' }}>
          Commissary ordering
        </Typography>
        <Typography sx={{ fontSize: 12, color: 'rgba(255,255,255,0.55)', mt: 0.25 }}>
          Fresh food, on every route, before every cutoff.
        </Typography>
      </Box>
    </Box>
  );
}

interface Props {
  mobileOpen: boolean;
  onClose: () => void;
}

export default function Sidenav({ mobileOpen, onClose }: Props) {
  const paper = { width: SIDENAV_WIDTH, border: 'none', bgcolor: brand.navyDeep };
  return (
    <>
      <Drawer
        variant="temporary"
        open={mobileOpen}
        onClose={onClose}
        sx={{ display: { xs: 'block', md: 'none' } }}
        slotProps={{ paper: { sx: paper } }}
      >
        <NavContent onNavigate={onClose} />
      </Drawer>
      <Drawer
        variant="permanent"
        open
        sx={{ display: { xs: 'none', md: 'block' }, width: SIDENAV_WIDTH, flexShrink: 0 }}
        slotProps={{ paper: { sx: paper } }}
      >
        <NavContent />
      </Drawer>
    </>
  );
}
