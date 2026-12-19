import { Alert, Box, Button, Card, CardContent, Stack, TextField } from '@mui/material';
import { type FormEvent, useState } from 'react';

import PageHeader from '../../components/PageHeader';
import { urls } from '../../config/config';
import { toApiError } from '../../utils/api';
import api from '../../utils/axiosInstance';

export default function ChangePassword() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [saving, setSaving] = useState(false);

  const tooShort = next.length > 0 && next.length < 10;
  const mismatch = confirm.length > 0 && confirm !== next;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setDone(false);
    setSaving(true);
    try {
      await api.post(urls.authChangePassword(), { current_password: current, new_password: next });
      setDone(true);
      setCurrent('');
      setNext('');
      setConfirm('');
    } catch (err) {
      const apiErr = toApiError(err);
      setError(
        apiErr.code === 'INVALID_CREDENTIALS'
          ? 'Your current password is incorrect.'
          : apiErr.message,
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <Box sx={{ maxWidth: 560 }}>
      <PageHeader
        overline="Account"
        title="Change password"
        subtitle="Other signed-in devices will be signed out."
      />
      <Card>
        <CardContent sx={{ p: { xs: 2.5, sm: 3.5 } }}>
          <Box component="form" onSubmit={submit}>
            <Stack spacing={2.5}>
              {done && <Alert severity="success">Password changed.</Alert>}
              {error && <Alert severity="error">{error}</Alert>}
              <TextField
                label="Current password"
                type="password"
                autoComplete="current-password"
                value={current}
                onChange={(e) => setCurrent(e.target.value)}
              />
              <TextField
                label="New password"
                type="password"
                autoComplete="new-password"
                value={next}
                onChange={(e) => setNext(e.target.value)}
                error={tooShort}
                helperText="At least 10 characters"
              />
              <TextField
                label="Confirm new password"
                type="password"
                autoComplete="new-password"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                error={mismatch}
                helperText={mismatch ? 'Passwords don’t match' : ' '}
              />
              <Box>
                <Button
                  type="submit"
                  variant="contained"
                  loading={saving}
                  disabled={!current || next.length < 10 || next !== confirm}
                >
                  Update password
                </Button>
              </Box>
            </Stack>
          </Box>
        </CardContent>
      </Card>
    </Box>
  );
}
