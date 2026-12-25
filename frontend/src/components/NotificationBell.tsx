import NotificationsNoneRounded from '@mui/icons-material/NotificationsNoneRounded';
import {
  Badge,
  Box,
  Button,
  Divider,
  IconButton,
  List,
  ListItemButton,
  Popover,
  Tooltip,
  Typography,
} from '@mui/material';
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router';

import { urls } from '../config/config';
import { useApi } from '../hooks/useApi';
import type { PageResult } from '../utils/api';
import api from '../utils/axiosInstance';
import { formatDateTime } from '../utils/format';

export interface NotificationRow {
  id: number;
  type: string;
  title: string;
  body: string;
  link: string | null;
  read_at: string | null;
  created_at: string;
}

const POLL_MS = 60_000;

/** The header bell (spec 05, Req 7.2): unread count, polled every minute, and a list panel. */
export default function NotificationBell() {
  const navigate = useNavigate();
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const list = useApi<PageResult<NotificationRow> & { unread: number }>(urls.notifications(), {
    page_size: 20,
  });
  const { reload } = list;
  useEffect(() => {
    const t = setInterval(reload, POLL_MS);
    return () => clearInterval(t);
  }, [reload]);

  const unread = list.data?.unread ?? 0;
  const open = async (n: NotificationRow) => {
    setAnchor(null);
    if (!n.read_at) await api.post(urls.notificationRead(n.id));
    reload();
    if (n.link) navigate(n.link);
  };
  const readAll = async () => {
    await api.post(urls.notificationsReadAll());
    reload();
  };

  return (
    <>
      <Tooltip title="Notifications">
        <IconButton
          onClick={(e) => setAnchor(e.currentTarget)}
          aria-label={unread ? `Notifications (${unread} unread)` : 'Notifications'}
        >
          <Badge badgeContent={unread} color="error" max={99}>
            <NotificationsNoneRounded />
          </Badge>
        </IconButton>
      </Tooltip>
      <Popover
        open={!!anchor}
        anchorEl={anchor}
        onClose={() => setAnchor(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
        transformOrigin={{ vertical: 'top', horizontal: 'right' }}
        slotProps={{ paper: { sx: { width: 380, maxHeight: 480, mt: 1, borderRadius: 3 } } }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', px: 2, py: 1.25 }}>
          <Typography sx={{ fontWeight: 700, flexGrow: 1 }}>Notifications</Typography>
          <Button size="small" onClick={readAll} disabled={!unread}>
            Mark all read
          </Button>
        </Box>
        <Divider />
        {!list.data?.items.length && (
          <Typography sx={{ p: 3, color: 'text.secondary', fontSize: 14, textAlign: 'center' }}>
            Nothing new.
          </Typography>
        )}
        <List disablePadding>
          {list.data?.items.map((n) => (
            <ListItemButton
              key={n.id}
              onClick={() => open(n)}
              sx={{
                alignItems: 'flex-start',
                gap: 1.25,
                py: 1.25,
                borderBottom: 1,
                borderColor: 'divider',
              }}
              data-testid="notification"
            >
              <Box
                sx={{
                  width: 8,
                  height: 8,
                  mt: 0.9,
                  borderRadius: '50%',
                  flexShrink: 0,
                  bgcolor: n.read_at ? 'transparent' : 'primary.main',
                }}
              />
              <Box sx={{ minWidth: 0 }}>
                <Typography sx={{ fontSize: 14, fontWeight: n.read_at ? 500 : 700 }}>
                  {n.title}
                </Typography>
                {n.body && (
                  <Typography sx={{ fontSize: 13, color: 'text.secondary', mt: 0.25 }}>
                    {n.body}
                  </Typography>
                )}
                <Typography sx={{ fontSize: 12, color: 'text.disabled', mt: 0.5 }}>
                  {formatDateTime(n.created_at)}
                </Typography>
              </Box>
            </ListItemButton>
          ))}
        </List>
      </Popover>
    </>
  );
}
