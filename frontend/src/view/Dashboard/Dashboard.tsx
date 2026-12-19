import AltRouteRounded from '@mui/icons-material/AltRouteRounded';
import AutoAwesomeOutlined from '@mui/icons-material/AutoAwesomeOutlined';
import EventAvailableOutlined from '@mui/icons-material/EventAvailableOutlined';
import ReceiptLongOutlined from '@mui/icons-material/ReceiptLongOutlined';
import ShieldOutlined from '@mui/icons-material/ShieldOutlined';
import { Box, Card, CardContent, Chip, Stack, Typography } from '@mui/material';
import { alpha } from '@mui/material/styles';
import type { ReactNode } from 'react';

import { useCurrentUser } from '../../hooks/store';
import { brand } from '../../styles/theme';

const PERMISSION_LABELS: Record<string, string> = {
  'catalog:view': 'Browse routes & menus',
  'order:view': 'View orders',
  'order:edit': 'Build drafts',
  'order:place': 'Place orders',
  'order:cancel': 'Cancel orders',
  'insights:view': 'Insights',
  'assistant:use': 'Assistant',
  'admin:users': 'Manage users',
  'admin:knowledge': 'Knowledge base',
  'admin:events': 'Event monitoring',
};

function greeting(date: Date) {
  const h = date.getHours();
  return h < 12 ? 'Good morning' : h < 18 ? 'Good afternoon' : 'Good evening';
}

function ComingCard({ icon, title, body }: { icon: ReactNode; title: string; body: string }) {
  return (
    <Card sx={{ height: '100%' }}>
      <CardContent sx={{ p: 3 }}>
        <Box
          sx={(t) => ({
            width: 42,
            height: 42,
            borderRadius: 2.5,
            display: 'grid',
            placeItems: 'center',
            color: 'primary.dark',
            bgcolor: alpha(brand.lime, 0.16),
            mb: 2,
            ...t.applyStyles('dark', { color: 'primary.main' }),
          })}
        >
          {icon}
        </Box>
        <Typography variant="h6">{title}</Typography>
        <Typography sx={{ color: 'text.secondary', mt: 0.75, fontSize: 14.5 }}>{body}</Typography>
        <Chip size="small" label="Coming next" sx={{ mt: 2 }} variant="outlined" />
      </CardContent>
    </Card>
  );
}

export default function Dashboard() {
  const user = useCurrentUser();
  if (!user) return null;
  const today = new Date();
  const routes = user.role === 'admin' ? null : user.routes;

  return (
    <Box>
      <Card
        sx={{
          mb: 3,
          border: 'none',
          color: '#fff',
          overflow: 'hidden',
          position: 'relative',
          background: `radial-gradient(700px 300px at 100% 0%, ${alpha(brand.lime, 0.28)}, transparent 60%), linear-gradient(135deg, ${brand.navy}, ${brand.navyDeep})`,
        }}
      >
        <CardContent sx={{ p: { xs: 3, sm: 4.5 } }}>
          <Typography variant="overline" sx={{ color: 'primary.main' }}>
            {today.toLocaleDateString(undefined, {
              weekday: 'long',
              month: 'long',
              day: 'numeric',
            })}
          </Typography>
          <Typography variant="h4" component="h1" sx={{ mt: 0.5 }}>
            {greeting(today)}, {user.full_name.split(' ')[0]}
          </Typography>
          <Typography sx={{ color: 'rgba(255,255,255,0.72)', mt: 1, maxWidth: 560 }}>
            {routes
              ? `You're ordering for ${routes.length} route${routes.length === 1 ? '' : 's'}. Missing orders and drafts will show up here.`
              : 'You have access to every route. Missing orders and drafts will show up here.'}
          </Typography>
          <Stack direction="row" spacing={1} sx={{ mt: 2.5, flexWrap: 'wrap', gap: 1 }}>
            <Chip
              size="small"
              label={user.role.charAt(0).toUpperCase() + user.role.slice(1)}
              sx={{ bgcolor: 'rgba(255,255,255,0.12)', color: '#fff' }}
            />
            {routes?.map((r) => (
              <Chip
                key={r.id}
                size="small"
                label={r.code}
                sx={{ bgcolor: alpha(brand.lime, 0.2), color: 'primary.light' }}
              />
            ))}
          </Stack>
        </CardContent>
      </Card>

      <Box
        sx={{
          display: 'grid',
          gap: 3,
          gridTemplateColumns: { xs: '1fr', lg: '2fr 1fr' },
          alignItems: 'start',
        }}
      >
        <Box sx={{ display: 'grid', gap: 3, gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' } }}>
          <ComingCard
            icon={<EventAvailableOutlined />}
            title="Missing orders"
            body="Locations that still need an order for upcoming delivery dates, sorted by cutoff."
          />
          <ComingCard
            icon={<ReceiptLongOutlined />}
            title="Drafts & recent orders"
            body="Pick up where you left off and track what was placed and published."
          />
          <ComingCard
            icon={<AutoAwesomeOutlined />}
            title="Ordering assistant"
            body="Ask in plain language: build drafts, check cutoffs, answer policy questions."
          />
          <ComingCard
            icon={<ShieldOutlined />}
            title="Publishing alerts"
            body="Get told when an order couldn’t be sent to production and logistics."
          />
        </Box>

        <Stack spacing={3}>
          <Card>
            <CardContent sx={{ p: 3 }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2 }}>
                <AltRouteRounded sx={{ color: 'text.secondary' }} />
                <Typography variant="h6">Your routes</Typography>
              </Box>
              {routes === null ? (
                <Typography sx={{ color: 'text.secondary', fontSize: 14.5 }}>
                  Admins see all routes.
                </Typography>
              ) : routes.length === 0 ? (
                <Typography sx={{ color: 'text.secondary', fontSize: 14.5 }}>
                  No routes assigned yet. Ask an admin to give you access.
                </Typography>
              ) : (
                <Stack spacing={1}>
                  {routes.map((r) => (
                    <Box
                      key={r.id}
                      sx={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        p: 1.5,
                        borderRadius: 2.5,
                        bgcolor: 'action.hover',
                      }}
                    >
                      <Typography sx={{ fontWeight: 600, fontSize: 14.5 }}>{r.name}</Typography>
                      <Chip size="small" label={r.code} />
                    </Box>
                  ))}
                </Stack>
              )}
            </CardContent>
          </Card>
          <Card>
            <CardContent sx={{ p: 3 }}>
              <Typography variant="h6" sx={{ mb: 1.5 }}>
                What you can do
              </Typography>
              <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.75 }}>
                {user.permissions.map((p) => (
                  <Chip key={p} size="small" label={PERMISSION_LABELS[p] ?? p} variant="outlined" />
                ))}
              </Box>
            </CardContent>
          </Card>
        </Stack>
      </Box>
    </Box>
  );
}
