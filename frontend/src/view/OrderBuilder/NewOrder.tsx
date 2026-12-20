import ArrowForwardRounded from '@mui/icons-material/ArrowForwardRounded';
import LocationOnOutlined from '@mui/icons-material/LocationOnOutlined';
import {
  Alert,
  Box,
  Button,
  ButtonBase,
  Card,
  CardContent,
  Chip,
  LinearProgress,
  MenuItem,
  Skeleton,
  TextField,
  Typography,
} from '@mui/material';
import { alpha } from '@mui/material/styles';
import { useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router';

import PageHeader from '../../components/PageHeader';
import { urls } from '../../config/config';
import { useApi } from '../../hooks/useApi';
import { useNow } from '../../hooks/useNow';
import type { DeliveryDate, Location } from '../../redux/orderTypes';
import type { RouteRef } from '../../redux/types';
import { brand } from '../../styles/theme';
import { toApiError, type PageResult } from '../../utils/api';
import api from '../../utils/axiosInstance';
import { formatCutoff, formatDate, timeLeft, WEEKDAYS } from '../../utils/format';

function Step({ n, title, children }: { n: number; title: string; children: React.ReactNode }) {
  return (
    <Card>
      <CardContent sx={{ p: { xs: 2.5, sm: 3 } }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, mb: 2 }}>
          <Box
            sx={{
              width: 28,
              height: 28,
              borderRadius: '50%',
              display: 'grid',
              placeItems: 'center',
              fontWeight: 700,
              fontSize: 14,
              bgcolor: 'primary.main',
              color: 'primary.contrastText',
            }}
          >
            {n}
          </Box>
          <Typography variant="h6">{title}</Typography>
        </Box>
        {children}
      </CardContent>
    </Card>
  );
}

export default function NewOrder() {
  const navigate = useNavigate();
  const [search, setSearch] = useSearchParams();
  const routeId = search.get('route') ? Number(search.get('route')) : null;
  const locationId = search.get('location') ? Number(search.get('location')) : null;
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState<string | null>(null);
  const now = useNow();

  const routes = useApi<PageResult<RouteRef>>(urls.routes(), { page_size: 100 });
  const effectiveRoute =
    routeId ?? (routes.data?.items.length === 1 ? routes.data.items[0].id : null);
  const locations = useApi<PageResult<Location>>(effectiveRoute ? urls.locations() : null, {
    route_id: effectiveRoute,
    page_size: 100,
  });
  const dates = useApi<DeliveryDate[]>(locationId ? urls.locationDates(locationId) : null);
  const selected = locations.data?.items.find((l) => l.id === locationId);

  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(search);
    Object.entries(patch).forEach(([k, v]) => (v === null ? next.delete(k) : next.set(k, v)));
    setSearch(next, { replace: true });
  };

  const pick = async (d: DeliveryDate) => {
    if (d.order)
      return navigate(
        d.order.status === 'DRAFT' ? `/orders/${d.order.id}/edit` : `/orders/${d.order.id}`,
      );
    setCreating(d.delivery_date);
    setError(null);
    try {
      const res = await api.post(urls.orders(), {
        delivery_location_id: locationId,
        delivery_date: d.delivery_date,
      });
      navigate(`/orders/${res.data.result.id}/edit`);
    } catch (err) {
      setError(toApiError(err).message);
      setCreating(null);
      dates.reload();
    }
  };

  return (
    <Box sx={{ maxWidth: 1080 }}>
      <PageHeader
        overline="New order"
        title="Where and when?"
        subtitle="Pick a location and a delivery date. You can save drafts and come back before cutoff."
      />
      <Box sx={{ display: 'grid', gap: 3 }}>
        <Step n={1} title="Route and location">
          <TextField
            select
            label="Route"
            value={effectiveRoute ?? ''}
            onChange={(e) => set({ route: e.target.value, location: null })}
            sx={{ maxWidth: 360, mb: 2.5 }}
          >
            {routes.data?.items.map((r) => (
              <MenuItem key={r.id} value={r.id}>
                {r.code} · {r.name}
              </MenuItem>
            ))}
          </TextField>
          {locations.loading && <LinearProgress sx={{ mb: 2 }} />}
          <Box
            sx={{
              display: 'grid',
              gap: 1.5,
              gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr', md: '1fr 1fr 1fr' },
            }}
          >
            {locations.data?.items.map((l) => {
              const active = l.id === locationId;
              return (
                <ButtonBase
                  key={l.id}
                  onClick={() => set({ location: String(l.id) })}
                  sx={{
                    textAlign: 'left',
                    display: 'block',
                    p: 2,
                    borderRadius: 3,
                    border: 2,
                    borderColor: active ? 'primary.main' : 'divider',
                    bgcolor: active ? alpha(brand.lime, 0.1) : 'background.paper',
                    transition: 'border-color .15s, background-color .15s',
                    '&:hover': {
                      borderColor: active ? 'primary.main' : 'text.disabled',
                    },
                  }}
                >
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.5 }}>
                    <LocationOnOutlined
                      fontSize="small"
                      sx={{ color: active ? 'primary.dark' : 'text.secondary' }}
                    />
                    <Typography sx={{ fontWeight: 650, fontSize: 14.5 }}>{l.name}</Typography>
                  </Box>
                  <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                    {l.account.name} · {l.menu.name}
                  </Typography>
                  <Box sx={{ display: 'flex', gap: 0.5, mt: 1.25, flexWrap: 'wrap' }}>
                    {WEEKDAYS.map((w, i) => (
                      <Box
                        key={w}
                        sx={{
                          fontSize: 11,
                          fontWeight: 650,
                          px: 0.75,
                          py: 0.25,
                          borderRadius: 1,
                          bgcolor: l.delivery_weekdays.includes(i + 1)
                            ? 'secondary.main'
                            : 'action.hover',
                          color: l.delivery_weekdays.includes(i + 1)
                            ? 'secondary.contrastText'
                            : 'text.disabled',
                        }}
                      >
                        {w[0]}
                      </Box>
                    ))}
                  </Box>
                </ButtonBase>
              );
            })}
          </Box>
          {!effectiveRoute && (
            <Typography sx={{ color: 'text.secondary' }}>
              Choose a route to see its locations.
            </Typography>
          )}
        </Step>

        <Step n={2} title="Delivery date">
          {!selected && (
            <Typography sx={{ color: 'text.secondary' }}>Choose a location first.</Typography>
          )}
          {selected && (
            <>
              <Typography sx={{ color: 'text.secondary', fontSize: 14, mb: 2 }}>
                Orders for {selected.name} close {selected.cutoff_days_before} day
                {selected.cutoff_days_before === 1 ? '' : 's'} before delivery at{' '}
                {selected.cutoff_time} ET.
              </Typography>
              {error && (
                <Alert severity="error" sx={{ mb: 2 }}>
                  {error}
                </Alert>
              )}
              <Box
                sx={{
                  display: 'grid',
                  gap: 1.25,
                  gridTemplateColumns: {
                    xs: '1fr 1fr',
                    sm: 'repeat(4, 1fr)',
                    md: 'repeat(5, 1fr)',
                  },
                }}
              >
                {dates.loading &&
                  !dates.data &&
                  [0, 1, 2, 3, 4].map((i) => <Skeleton key={i} variant="rounded" height={92} />)}
                {dates.data?.map((d) => (
                  <ButtonBase
                    key={d.delivery_date}
                    disabled={(d.cutoff_passed && !d.order) || creating !== null}
                    onClick={() => pick(d)}
                    sx={{
                      display: 'block',
                      textAlign: 'left',
                      p: 1.75,
                      borderRadius: 3,
                      border: 1,
                      borderColor: 'divider',
                      opacity: d.cutoff_passed && !d.order ? 0.45 : 1,
                      '&:hover': { borderColor: 'primary.main', bgcolor: alpha(brand.lime, 0.06) },
                    }}
                  >
                    <Typography sx={{ fontWeight: 700 }}>{formatDate(d.delivery_date)}</Typography>
                    <Typography
                      sx={{
                        fontSize: 12,
                        color: d.cutoff_passed ? 'text.disabled' : 'text.secondary',
                        mt: 0.25,
                      }}
                    >
                      {d.cutoff_passed ? 'Cutoff passed' : `Cutoff ${formatCutoff(d.cutoff_at)}`}
                    </Typography>
                    <Box sx={{ mt: 1 }}>
                      {d.order ? (
                        <Chip
                          size="small"
                          label={
                            d.order.status === 'DRAFT'
                              ? 'Draft'
                              : d.order.status === 'PLACED'
                                ? 'Placed'
                                : d.order.status
                          }
                          color={d.order.status === 'PLACED' ? 'success' : 'warning'}
                          variant="outlined"
                        />
                      ) : !d.cutoff_passed ? (
                        <Typography
                          sx={{
                            fontSize: 12,
                            fontWeight: 650,
                            color: 'primary.dark',
                            display: 'flex',
                            alignItems: 'center',
                            gap: 0.5,
                          }}
                        >
                          {creating === d.delivery_date ? 'Creating…' : timeLeft(d.cutoff_at, now)}{' '}
                          <ArrowForwardRounded sx={{ fontSize: 14 }} />
                        </Typography>
                      ) : null}
                    </Box>
                  </ButtonBase>
                ))}
              </Box>
            </>
          )}
        </Step>
        <Box>
          <Button onClick={() => navigate(-1)} color="inherit">
            Cancel
          </Button>
        </Box>
      </Box>
    </Box>
  );
}
