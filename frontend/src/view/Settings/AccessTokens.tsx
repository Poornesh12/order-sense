import ContentCopyRounded from '@mui/icons-material/ContentCopyRounded';
import KeyRounded from '@mui/icons-material/KeyRounded';
import {
  Alert,
  Box,
  Button,
  Card,
  Checkbox,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  FormGroup,
  IconButton,
  LinearProgress,
  MenuItem,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import { useState } from 'react';

import PageHeader from '../../components/PageHeader';
import { urls } from '../../config/config';
import { useApi } from '../../hooks/useApi';
import { toApiError } from '../../utils/api';
import api from '../../utils/axiosInstance';
import { formatDateTime } from '../../utils/format';

interface TokenRow {
  id: number;
  name: string;
  prefix: string;
  permissions: string[];
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  active: boolean;
}

/** Permissions worth offering to an external agent, in the order shown. */
const OFFERED: Record<string, string> = {
  'catalog:view': 'Browse products and delivery dates',
  'order:view': 'Read orders',
  'order:edit': 'Create and edit drafts',
  'order:place': 'Ask you to confirm placing orders',
  'order:cancel': 'Ask you to confirm cancellations',
  'assistant:use': 'Read the knowledge base',
};
const DAYS = [7, 30, 90];

/** Settings → Access tokens (spec 05, Req 9.5): personal tokens for MCP clients. */
export default function AccessTokens() {
  const list = useApi<{ items: TokenRow[]; permissions: string[] }>(urls.meAccessTokens());
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const revoke = async (t: TokenRow) => {
    setError(null);
    try {
      await api.delete(urls.meAccessToken(t.id));
      list.reload();
    } catch (err) {
      setError(toApiError(err).message);
    }
  };

  const offered = Object.keys(OFFERED).filter((p) => list.data?.permissions.includes(p));
  return (
    <Box sx={{ maxWidth: 820 }}>
      <PageHeader
        overline="Settings"
        title="Access tokens"
        subtitle="Let an AI agent such as Claude Code use OrderSense through MCP. A token can only do what you can, never confirms anything, and expires after at most 90 days."
        actions={
          <Button variant="contained" onClick={() => setCreating(true)} disabled={!list.data}>
            New token
          </Button>
        }
      />
      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}
      {created && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setCreated(null)}>
          <Typography sx={{ fontWeight: 600, mb: 0.75 }}>
            Copy your token now — it won’t be shown again.
          </Typography>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
            <Box
              component="code"
              data-testid="new-token"
              sx={{
                px: 1.25,
                py: 0.5,
                bgcolor: 'background.paper',
                borderRadius: 1,
                fontSize: 13,
                wordBreak: 'break-all',
              }}
            >
              {created}
            </Box>
            <Tooltip title="Copy">
              <IconButton
                size="small"
                aria-label="Copy token"
                onClick={() => void navigator.clipboard?.writeText(created)}
              >
                <ContentCopyRounded fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
        </Alert>
      )}
      {!list.data && <LinearProgress />}
      {list.data && (
        <Card>
          {list.data.items.length === 0 && (
            <Typography sx={{ px: 2.5, py: 3, color: 'text.secondary', fontSize: 14 }}>
              No tokens yet. Create one to connect an MCP client to <Box component="code">/mcp</Box>
              .
            </Typography>
          )}
          {list.data.items.map((t) => (
            <Box
              key={t.id}
              data-testid="token-row"
              sx={{
                display: 'flex',
                alignItems: 'center',
                gap: 1.5,
                px: 2.5,
                py: 1.75,
                borderBottom: 1,
                borderColor: 'divider',
                '&:last-child': { border: 0 },
                opacity: t.active ? 1 : 0.6,
              }}
            >
              <KeyRounded sx={{ color: 'text.secondary' }} />
              <Box sx={{ flexGrow: 1, minWidth: 0 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                  <Typography sx={{ fontWeight: 600 }}>{t.name}</Typography>
                  <Typography component="code" sx={{ fontSize: 12, color: 'text.secondary' }}>
                    osk_{t.prefix}_…
                  </Typography>
                  {!t.active && (
                    <Chip
                      size="small"
                      label={t.revoked_at ? 'Revoked' : 'Expired'}
                      sx={{ height: 20, fontSize: 11 }}
                    />
                  )}
                </Box>
                <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5, my: 0.75 }}>
                  {t.permissions.map((p) => (
                    <Chip
                      key={p}
                      size="small"
                      variant="outlined"
                      label={p}
                      sx={{ height: 20, fontSize: 11 }}
                    />
                  ))}
                </Box>
                <Typography sx={{ fontSize: 12, color: 'text.secondary' }}>
                  Created {formatDateTime(t.created_at)} · expires {formatDateTime(t.expires_at)}
                  {t.last_used_at
                    ? ` · last used ${formatDateTime(t.last_used_at)}`
                    : ' · never used'}
                </Typography>
              </Box>
              {t.active && (
                <Button
                  size="small"
                  color="error"
                  aria-label={`Revoke ${t.name}`}
                  onClick={() => void revoke(t)}
                >
                  Revoke
                </Button>
              )}
            </Box>
          ))}
        </Card>
      )}
      {creating && (
        <CreateDialog
          offered={offered}
          onClose={() => setCreating(false)}
          onCreated={(raw) => {
            setCreating(false);
            setCreated(raw);
            list.reload();
          }}
        />
      )}
    </Box>
  );
}

function CreateDialog({
  offered,
  onClose,
  onCreated,
}: {
  offered: string[];
  onClose: () => void;
  onCreated: (token: string) => void;
}) {
  const [name, setName] = useState('');
  const [days, setDays] = useState(30);
  const [perms, setPerms] = useState<string[]>(
    offered.filter((p) => p === 'catalog:view' || p === 'order:view'),
  );
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const toggle = (p: string) =>
    setPerms((cur) => (cur.includes(p) ? cur.filter((x) => x !== p) : [...cur, p]));
  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = await api.post(urls.meAccessTokens(), {
        name: name.trim(),
        permissions: perms,
        days,
      });
      onCreated(res.data.result.token);
    } catch (err) {
      setError(toApiError(err).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>New access token</DialogTitle>
      <DialogContent>
        <Box sx={{ display: 'flex', gap: 2, mt: 1 }}>
          <TextField
            autoFocus
            fullWidth
            label="Name"
            placeholder="e.g. Claude Code on my laptop"
            value={name}
            onChange={(e) => setName(e.target.value.slice(0, 60))}
          />
          <TextField
            select
            label="Expires in"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            sx={{ minWidth: 140 }}
          >
            {DAYS.map((d) => (
              <MenuItem key={d} value={d}>
                {d} days
              </MenuItem>
            ))}
          </TextField>
        </Box>
        <Typography sx={{ fontWeight: 600, fontSize: 14, mt: 2.5, mb: 0.5 }}>
          What can it do?
        </Typography>
        <FormGroup>
          {offered.map((p) => (
            <FormControlLabel
              key={p}
              control={<Checkbox checked={perms.includes(p)} onChange={() => toggle(p)} />}
              label={
                <span>
                  {OFFERED[p]}{' '}
                  <Box component="span" sx={{ color: 'text.secondary', fontSize: 12 }}>
                    ({p})
                  </Box>
                </span>
              }
            />
          ))}
        </FormGroup>
        <Typography sx={{ fontSize: 12.5, color: 'text.secondary', mt: 1 }}>
          Placing and cancelling always wait for you to confirm in this app.
        </Typography>
        {error && (
          <Alert severity="error" sx={{ mt: 1.5 }}>
            {error}
          </Alert>
        )}
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2 }}>
        <Button color="inherit" onClick={onClose}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={save}
          loading={saving}
          disabled={name.trim().length < 2 || perms.length === 0}
        >
          Create token
        </Button>
      </DialogActions>
    </Dialog>
  );
}
