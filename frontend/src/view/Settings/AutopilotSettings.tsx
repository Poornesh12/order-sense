import AutoModeRounded from '@mui/icons-material/AutoModeRounded';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Checkbox,
  Chip,
  Divider,
  FormControlLabel,
  FormGroup,
  LinearProgress,
  Slider,
  Stack,
  Switch,
  Typography,
} from '@mui/material';
import { useState } from 'react';

import PageHeader from '../../components/PageHeader';
import { urls } from '../../config/config';
import { useApi } from '../../hooks/useApi';
import { toApiError } from '../../utils/api';
import api from '../../utils/axiosInstance';
import { formatDateTime } from '../../utils/format';

interface AutopilotState {
  globally_enabled: boolean;
  enabled: boolean;
  route_codes: string[];
  triggers: string[];
  lead_hours: number;
  since: string | null;
  available_routes: { code: string; name: string }[];
  available_triggers: string[];
}

const TRIGGERS: Record<string, { label: string; help: string }> = {
  CUTOFF_APPROACHING: {
    label: 'Cutoff approaching',
    help: 'When a location has no order and its cutoff is near, prepare drafts and one card to place them.',
  },
  PRODUCT_UNAVAILABLE: {
    label: 'Product unavailable',
    help: 'When production can’t make a product, propose substitutes for your affected orders.',
  },
};

/** Settings → Autopilot (spec 05, Req 3.1). Re-mounted with `key` after each save to reset the form. */
export default function AutopilotSettings() {
  const state = useApi<AutopilotState>(urls.meAutopilot());
  if (!state.data) return <LinearProgress sx={{ mt: 4 }} />;
  return <Form key={JSON.stringify(state.data)} initial={state.data} onSaved={state.setData} />;
}

function Form({
  initial,
  onSaved,
}: {
  initial: AutopilotState;
  onSaved: (s: AutopilotState) => void;
}) {
  const [enabled, setEnabled] = useState(initial.enabled);
  const [routes, setRoutes] = useState<string[]>(
    initial.enabled ? initial.route_codes : initial.available_routes.map((r) => r.code),
  );
  const [triggers, setTriggers] = useState<string[]>(
    initial.enabled ? initial.triggers : initial.available_triggers,
  );
  const [lead, setLead] = useState(initial.lead_hours);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const toggle = (list: string[], set: (v: string[]) => void, v: string) =>
    set(list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = enabled
        ? await api.put(urls.meAutopilot(), { route_codes: routes, triggers, lead_hours: lead })
        : await api.delete(urls.meAutopilot());
      onSaved(res.data.result);
      setSaved(true);
    } catch (err) {
      setError(toApiError(err).message);
    } finally {
      setSaving(false);
    }
  };

  const invalid = enabled && (!routes.length || !triggers.length);
  return (
    <Box sx={{ maxWidth: 760 }}>
      <PageHeader
        overline="Settings"
        title="Autopilot"
        subtitle="Let the assistant prepare orders you haven’t made yet. It only prepares drafts and suggestions: you always confirm before anything is placed."
      />
      {!initial.globally_enabled && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          Autopilot is switched off on this server by an administrator.
        </Alert>
      )}
      <Card>
        <CardContent sx={{ p: 3 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
            <Box
              sx={{
                width: 40,
                height: 40,
                borderRadius: 2,
                display: 'grid',
                placeItems: 'center',
                bgcolor: enabled ? 'secondary.main' : 'action.hover',
                color: enabled ? 'secondary.contrastText' : 'text.secondary',
              }}
            >
              <AutoModeRounded />
            </Box>
            <Box sx={{ flexGrow: 1 }}>
              <Typography sx={{ fontWeight: 700 }}>Autopilot</Typography>
              <Typography sx={{ fontSize: 13, color: 'text.secondary' }}>
                {initial.enabled && initial.since
                  ? `On since ${formatDateTime(initial.since)}`
                  : 'Off'}
              </Typography>
            </Box>
            <Switch
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
              disabled={!initial.globally_enabled}
              slotProps={{ input: { 'aria-label': 'Autopilot on' } }}
            />
          </Box>

          <Box
            sx={{ opacity: enabled ? 1 : 0.45, pointerEvents: enabled ? 'auto' : 'none', mt: 2 }}
          >
            <Divider sx={{ mb: 2.5 }} />
            <Typography variant="overline" sx={{ color: 'text.secondary', display: 'block' }}>
              Routes
            </Typography>
            <Stack
              direction="row"
              spacing={1}
              sx={{ flexWrap: 'wrap', mb: 2.5, mt: 0.5 }}
              useFlexGap
            >
              {initial.available_routes.map((r) => (
                <Chip
                  key={r.code}
                  label={`${r.code} · ${r.name}`}
                  color={routes.includes(r.code) ? 'secondary' : 'default'}
                  variant={routes.includes(r.code) ? 'filled' : 'outlined'}
                  onClick={() => toggle(routes, setRoutes, r.code)}
                  aria-pressed={routes.includes(r.code)}
                />
              ))}
            </Stack>
            <Typography variant="overline" sx={{ color: 'text.secondary', display: 'block' }}>
              When to act
            </Typography>
            <FormGroup sx={{ mb: 2.5 }}>
              {initial.available_triggers.map((t) => (
                <FormControlLabel
                  key={t}
                  control={
                    <Checkbox
                      checked={triggers.includes(t)}
                      onChange={() => toggle(triggers, setTriggers, t)}
                    />
                  }
                  label={
                    <Box>
                      <Typography sx={{ fontSize: 14.5, fontWeight: 600 }}>
                        {TRIGGERS[t]?.label ?? t}
                      </Typography>
                      <Typography sx={{ fontSize: 13, color: 'text.secondary' }}>
                        {TRIGGERS[t]?.help}
                      </Typography>
                    </Box>
                  }
                  sx={{ alignItems: 'flex-start', mt: 1, '& .MuiCheckbox-root': { pt: 0.25 } }}
                />
              ))}
            </FormGroup>
            <Typography variant="overline" sx={{ color: 'text.secondary', display: 'block' }}>
              Lead time before cutoff: {lead} {lead === 1 ? 'hour' : 'hours'}
            </Typography>
            <Slider
              value={lead}
              onChange={(_, v) => setLead(v as number)}
              min={1}
              max={12}
              step={1}
              marks={[
                { value: 1, label: '1 h' },
                { value: 3, label: '3 h' },
                { value: 6, label: '6 h' },
                { value: 12, label: '12 h' },
              ]}
              sx={{ maxWidth: 420, ml: 1 }}
              aria-label="Lead time in hours"
            />
          </Box>
        </CardContent>
        <Divider />
        <Box sx={{ px: 3, py: 2, display: 'flex', alignItems: 'center', gap: 2 }}>
          <Typography sx={{ fontSize: 13, color: 'text.secondary', flexGrow: 1 }}>
            Autopilot acts as you, only on these routes, and you can turn it off at any time.
          </Typography>
          <Button variant="contained" onClick={save} loading={saving} disabled={invalid}>
            Save
          </Button>
        </Box>
      </Card>
      {error && (
        <Alert severity="error" sx={{ mt: 2 }}>
          {error}
        </Alert>
      )}
      {saved && !error && (
        <Alert severity="success" sx={{ mt: 2 }} onClose={() => setSaved(false)}>
          Saved.
        </Alert>
      )}
    </Box>
  );
}
