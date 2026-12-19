import ArrowForwardRounded from '@mui/icons-material/ArrowForwardRounded';
import CheckCircleRounded from '@mui/icons-material/CheckCircleRounded';
import VisibilityOffOutlined from '@mui/icons-material/VisibilityOffOutlined';
import VisibilityOutlined from '@mui/icons-material/VisibilityOutlined';
import {
  Alert,
  Box,
  Button,
  Chip,
  IconButton,
  InputAdornment,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { type FormEvent, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router';

import ColorModeToggle from '../../components/ColorModeToggle';
import Logo from '../../components/Logo';
import { getConfig } from '../../config/config';
import { useAppDispatch, useAppSelector } from '../../hooks/store';
import { clearSessionExpired, login } from '../../redux/reducer/authSlice';
import styles from './Login.module.scss';
import RouteNetwork from './RouteNetwork';

const DEMO_USERS = [
  { label: 'Orderer', email: 'orderer@ordersense.local', password: 'orderer-pass-123' },
  { label: 'Manager', email: 'manager@ordersense.local', password: 'manager-pass-123' },
  { label: 'Admin', email: 'admin@ordersense.local', password: 'admin-pass-123' },
];

const FEATURES = [
  'Suggested quantities from each location’s history',
  'Cutoff-aware drafts you can place in one click',
  'An assistant that prepares orders — you approve them',
];

export default function Login() {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const location = useLocation();
  const { status, sessionExpired } = useAppSelector((s) => s.auth);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (status === 'authenticated') return <Navigate to="/" replace />;

  const isLocal = getConfig().environment === 'local';

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    const result = await dispatch(login({ email, password }));
    setSubmitting(false);
    if (login.fulfilled.match(result)) {
      const from = (location.state as { from?: string } | null)?.from;
      navigate(from && from !== '/login' ? from : '/', { replace: true });
    } else {
      const code = result.payload?.code;
      setError(
        code === 'ACCOUNT_LOCKED'
          ? 'Too many failed attempts. Try again in 15 minutes.'
          : code === 'INVALID_CREDENTIALS'
            ? 'That email and password don’t match an active account.'
            : code === 'VALIDATION_ERROR'
              ? 'Enter a valid email address and your password.'
              : (result.payload?.message ?? 'Sign-in failed. Please try again.'),
      );
    }
  };

  return (
    <div className={styles.page}>
      <aside className={styles.brandPanel}>
        <Logo inverted />
        <div className={styles.illustration}>
          <RouteNetwork />
        </div>
        <Box>
          <Typography
            variant="h3"
            sx={{ fontSize: { md: '2.1rem', lg: '2.5rem' }, maxWidth: 520, lineHeight: 1.15 }}
          >
            Every route stocked.{' '}
            <Box component="span" sx={{ color: 'primary.main' }}>
              Every cutoff met.
            </Box>
          </Typography>
          <Stack spacing={1.25} sx={{ mt: 3 }}>
            {FEATURES.map((f) => (
              <Box key={f} sx={{ display: 'flex', alignItems: 'center', gap: 1.25 }}>
                <CheckCircleRounded sx={{ color: 'primary.main', fontSize: 20 }} />
                <Typography sx={{ color: 'rgba(255,255,255,0.8)', fontSize: 15 }}>{f}</Typography>
              </Box>
            ))}
          </Stack>
        </Box>
      </aside>

      <main className={styles.formPanel}>
        <Box sx={{ position: 'absolute', top: 16, right: 16 }}>
          <ColorModeToggle />
        </Box>
        <div className={styles.formInner}>
          <Box sx={{ display: { xs: 'block', md: 'none' }, mb: 4 }}>
            <Logo />
          </Box>
          <Typography variant="h4" component="h1">
            Welcome back
          </Typography>
          <Typography sx={{ color: 'text.secondary', mt: 1, mb: 4 }}>
            Sign in to plan today’s deliveries.
          </Typography>

          {sessionExpired && !error && (
            <Alert severity="info" sx={{ mb: 2.5 }} onClose={() => dispatch(clearSessionExpired())}>
              Your session expired. Please sign in again.
            </Alert>
          )}
          {error && (
            <Alert severity="error" sx={{ mb: 2.5 }} role="alert">
              {error}
            </Alert>
          )}

          <Box component="form" onSubmit={submit} noValidate>
            <Stack spacing={2.25}>
              <TextField
                label="Email"
                type="email"
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoFocus
                required
              />
              <TextField
                label="Password"
                type={showPassword ? 'text' : 'password'}
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                slotProps={{
                  input: {
                    endAdornment: (
                      <InputAdornment position="end">
                        <IconButton
                          onClick={() => setShowPassword((v) => !v)}
                          edge="end"
                          aria-label={showPassword ? 'Hide password' : 'Show password'}
                        >
                          {showPassword ? <VisibilityOffOutlined /> : <VisibilityOutlined />}
                        </IconButton>
                      </InputAdornment>
                    ),
                  },
                }}
              />
              <Button
                type="submit"
                variant="contained"
                size="large"
                loading={submitting}
                endIcon={<ArrowForwardRounded />}
                disabled={!email || !password}
              >
                Sign in
              </Button>
            </Stack>
          </Box>

          {isLocal && (
            <Box
              sx={{
                mt: 4,
                p: 2,
                borderRadius: 3,
                border: '1px dashed',
                borderColor: 'divider',
              }}
            >
              <Typography variant="overline" sx={{ color: 'text.secondary' }}>
                Local demo accounts
              </Typography>
              <Stack direction="row" spacing={1} sx={{ mt: 1, flexWrap: 'wrap', gap: 1 }}>
                {DEMO_USERS.map((u) => (
                  <Chip
                    key={u.email}
                    label={u.label}
                    variant="outlined"
                    onClick={() => {
                      setEmail(u.email);
                      setPassword(u.password);
                      setError(null);
                    }}
                  />
                ))}
              </Stack>
            </Box>
          )}
        </div>
      </main>
    </div>
  );
}
