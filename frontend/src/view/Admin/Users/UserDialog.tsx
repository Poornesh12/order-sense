import {
  Alert,
  Autocomplete,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  Stack,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import { useState } from 'react';

import { urls } from '../../../config/config';
import { useCurrentUser } from '../../../hooks/store';
import type { AdminUser, RoleCode, RouteRef } from '../../../redux/types';
import { fieldErrors, toApiError, type Envelope } from '../../../utils/api';
import api from '../../../utils/axiosInstance';

interface Props {
  open: boolean;
  user: AdminUser | null; // null = create
  routes: RouteRef[];
  onClose: () => void;
  onSaved: (user: AdminUser, created: boolean) => void;
}

const ROLES: { value: RoleCode; label: string; hint: string }[] = [
  { value: 'orderer', label: 'Orderer', hint: 'Builds and places orders for assigned routes' },
  { value: 'manager', label: 'Manager', hint: 'Orderer access plus insights' },
  { value: 'admin', label: 'Admin', hint: 'Everything, on all routes' },
];

export default function UserDialog({ open, user, routes, onClose, onSaved }: Props) {
  const me = useCurrentUser();
  const isSelf = !!user && user.id === me?.id;
  // The parent re-mounts this dialog (via `key`) each time it opens, so initial state comes from props.
  const [email, setEmail] = useState(user?.email ?? '');
  const [fullName, setFullName] = useState(user?.full_name ?? '');
  const [role, setRole] = useState<RoleCode>(user?.role ?? 'orderer');
  const [password, setPassword] = useState('');
  const [selectedRoutes, setSelectedRoutes] = useState<RouteRef[]>(user?.routes ?? []);
  const [active, setActive] = useState(user?.is_active ?? true);
  const [error, setError] = useState<string | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);

  const save = async () => {
    setSaving(true);
    setError(null);
    setFields({});
    const routeIds = selectedRoutes.map((r) => r.id);
    try {
      let saved: AdminUser;
      if (!user) {
        const res = await api.post<Envelope<AdminUser>>(urls.adminUsers(), {
          email,
          full_name: fullName,
          role,
          password,
          route_ids: routeIds,
        });
        saved = res.data.result;
      } else {
        const patch: Record<string, unknown> = {};
        if (fullName !== user.full_name) patch.full_name = fullName;
        if (role !== user.role) patch.role = role;
        if (active !== user.is_active) patch.is_active = active;
        if (password) patch.password = password;
        saved = user;
        if (Object.keys(patch).length) {
          saved = (await api.patch<Envelope<AdminUser>>(urls.adminUser(user.id), patch)).data
            .result;
        }
        const before = user.routes
          .map((r) => r.id)
          .sort()
          .join(',');
        if (before !== [...routeIds].sort().join(',')) {
          saved = (
            await api.put<Envelope<AdminUser>>(urls.adminUserRoutes(user.id), {
              route_ids: routeIds,
            })
          ).data.result;
        }
      }
      onSaved(saved, !user);
    } catch (err) {
      const apiErr = toApiError(err);
      setFields(fieldErrors(apiErr));
      setError(
        apiErr.code === 'EMAIL_EXISTS'
          ? 'A user with this email already exists.'
          : apiErr.code === 'VALIDATION_ERROR'
            ? 'Please fix the highlighted fields.'
            : apiErr.message,
      );
    } finally {
      setSaving(false);
    }
  };

  const valid =
    fullName.trim() &&
    (user || (email && password.length >= 10)) &&
    (!password || password.length >= 10);

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle sx={{ pb: 0.5 }}>{user ? 'Edit user' : 'Invite a user'}</DialogTitle>
      <Typography sx={{ px: 3, color: 'text.secondary', fontSize: 14.5 }}>
        {user ? user.email : 'They can sign in right away with the initial password you set.'}
      </Typography>
      <DialogContent sx={{ pt: '20px !important' }}>
        <Stack spacing={2.25}>
          {error && <Alert severity="error">{error}</Alert>}
          {!user && (
            <TextField
              label="Email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              error={!!fields.email}
              helperText={fields.email}
              autoFocus
            />
          )}
          <TextField
            label="Full name"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            error={!!fields.full_name}
            helperText={fields.full_name}
          />
          <TextField
            select
            label="Role"
            value={role}
            onChange={(e) => setRole(e.target.value as RoleCode)}
            disabled={isSelf}
            helperText={
              isSelf ? 'You can’t change your own role' : ROLES.find((r) => r.value === role)?.hint
            }
          >
            {ROLES.map((r) => (
              <MenuItem key={r.value} value={r.value}>
                {r.label}
              </MenuItem>
            ))}
          </TextField>
          <Autocomplete
            multiple
            options={routes}
            value={selectedRoutes}
            onChange={(_, v) => setSelectedRoutes(v)}
            getOptionLabel={(r) => `${r.code} · ${r.name}`}
            isOptionEqualToValue={(a, b) => a.id === b.id}
            disabled={role === 'admin'}
            renderValue={(value, getItemProps) =>
              value.map((r, index) => {
                const { key, ...itemProps } = getItemProps({ index });
                return <Chip key={key} size="small" label={r.code} {...itemProps} />;
              })
            }
            renderInput={(params) => (
              <TextField
                {...params}
                label="Routes"
                helperText={
                  role === 'admin'
                    ? 'Admins can access every route'
                    : 'Which routes this person orders for'
                }
              />
            )}
          />
          <TextField
            label={user ? 'Reset password (optional)' : 'Initial password'}
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            error={password.length > 0 && password.length < 10}
            helperText="At least 10 characters"
          />
          {user && (
            <Box>
              <FormControlLabel
                control={
                  <Switch
                    checked={active}
                    onChange={(e) => setActive(e.target.checked)}
                    disabled={isSelf}
                  />
                }
                label={active ? 'Active' : 'Deactivated — cannot sign in'}
              />
              {isSelf && (
                <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                  You can’t deactivate yourself.
                </Typography>
              )}
            </Box>
          )}
        </Stack>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2.5 }}>
        <Button onClick={onClose} color="inherit">
          Cancel
        </Button>
        <Button variant="contained" onClick={save} loading={saving} disabled={!valid}>
          {user ? 'Save changes' : 'Create user'}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
