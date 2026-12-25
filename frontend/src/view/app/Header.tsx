import AutoAwesomeRounded from '@mui/icons-material/AutoAwesomeRounded';
import AutoModeRounded from '@mui/icons-material/AutoModeRounded';
import BookmarkBorderRounded from '@mui/icons-material/BookmarkBorderRounded';
import HubOutlined from '@mui/icons-material/HubOutlined';
import KeyOutlined from '@mui/icons-material/KeyOutlined';
import LogoutOutlined from '@mui/icons-material/LogoutOutlined';
import MenuRounded from '@mui/icons-material/MenuRounded';
import {
  AppBar,
  Box,
  Button,
  ButtonBase,
  Divider,
  IconButton,
  ListItemIcon,
  Menu,
  MenuItem,
  Toolbar,
  Typography,
} from '@mui/material';
import { useState } from 'react';
import { useNavigate } from 'react-router';

import ColorModeToggle from '../../components/ColorModeToggle';
import NotificationBell from '../../components/NotificationBell';
import RoleChip from '../../components/RoleChip';
import UserAvatar from '../../components/UserAvatar';
import { useAppDispatch, useCan, useCurrentUser } from '../../hooks/store';
import { toggleAssistant } from '../../redux/reducer/assistantSlice';
import { logout } from '../../redux/reducer/authSlice';

export default function Header({ onMenu }: { onMenu: () => void }) {
  const user = useCurrentUser();
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const can = useCan();

  if (!user) return null;

  const signOut = async () => {
    setAnchor(null);
    await dispatch(logout());
    navigate('/login', { replace: true });
  };

  return (
    <AppBar
      position="sticky"
      elevation={0}
      color="transparent"
      sx={{
        backdropFilter: 'blur(12px)',
        bgcolor: 'rgba(var(--mui-palette-background-defaultChannel) / 0.8)',
        borderBottom: 1,
        borderColor: 'divider',
      }}
    >
      <Toolbar sx={{ gap: 1, minHeight: { xs: 60, sm: 68 } }}>
        <IconButton
          onClick={onMenu}
          sx={{ display: { md: 'none' } }}
          aria-label="Open navigation"
          edge="start"
        >
          <MenuRounded />
        </IconButton>
        <Box sx={{ flexGrow: 1 }} />
        {can('assistant:use') && (
          <Button
            variant="contained"
            color="secondary"
            startIcon={<AutoAwesomeRounded />}
            onClick={() => dispatch(toggleAssistant())}
            sx={{ mr: 0.5, borderRadius: 5, px: 2 }}
          >
            Assistant
          </Button>
        )}
        <NotificationBell />
        <ColorModeToggle />
        <ButtonBase
          onClick={(e) => setAnchor(e.currentTarget)}
          aria-label="Account menu"
          sx={{ borderRadius: 3, px: 1, py: 0.75, gap: 1.25, ml: 0.5 }}
        >
          <UserAvatar name={user.full_name} size={34} />
          <Box sx={{ textAlign: 'left', display: { xs: 'none', sm: 'block' } }}>
            <Typography sx={{ fontSize: 14, fontWeight: 600, lineHeight: 1.2 }}>
              {user.full_name}
            </Typography>
            <Typography sx={{ fontSize: 12, color: 'text.secondary', lineHeight: 1.3 }}>
              {user.email}
            </Typography>
          </Box>
        </ButtonBase>
        <Menu
          anchorEl={anchor}
          open={!!anchor}
          onClose={() => setAnchor(null)}
          anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
          transformOrigin={{ vertical: 'top', horizontal: 'right' }}
          slotProps={{ paper: { sx: { mt: 1, minWidth: 240, borderRadius: 3 } } }}
        >
          <Box sx={{ px: 2, py: 1.25 }}>
            <Typography sx={{ fontWeight: 600 }}>{user.full_name}</Typography>
            <Box sx={{ mt: 0.75 }}>
              <RoleChip role={user.role} />
            </Box>
          </Box>
          <Divider />
          <MenuItem
            onClick={() => {
              setAnchor(null);
              navigate('/account/password');
            }}
          >
            <ListItemIcon>
              <KeyOutlined fontSize="small" />
            </ListItemIcon>
            Change password
          </MenuItem>
          {can('assistant:use') && (
            <MenuItem
              onClick={() => {
                setAnchor(null);
                navigate('/settings/memory');
              }}
            >
              <ListItemIcon>
                <BookmarkBorderRounded fontSize="small" />
              </ListItemIcon>
              Assistant memory
            </MenuItem>
          )}
          {can('assistant:use') && (
            <MenuItem
              onClick={() => {
                setAnchor(null);
                navigate('/settings/access-tokens');
              }}
            >
              <ListItemIcon>
                <HubOutlined fontSize="small" />
              </ListItemIcon>
              Access tokens
            </MenuItem>
          )}
          {can('order:edit') && can('assistant:use') && (
            <MenuItem
              onClick={() => {
                setAnchor(null);
                navigate('/settings/autopilot');
              }}
            >
              <ListItemIcon>
                <AutoModeRounded fontSize="small" />
              </ListItemIcon>
              Autopilot
            </MenuItem>
          )}
          <MenuItem onClick={signOut}>
            <ListItemIcon>
              <LogoutOutlined fontSize="small" />
            </ListItemIcon>
            Sign out
          </MenuItem>
        </Menu>
      </Toolbar>
    </AppBar>
  );
}
