import AddRounded from '@mui/icons-material/AddRounded';
import EditOutlined from '@mui/icons-material/EditOutlined';
import SearchRounded from '@mui/icons-material/SearchRounded';
import {
  Alert,
  Box,
  Button,
  Card,
  Chip,
  IconButton,
  InputAdornment,
  LinearProgress,
  MenuItem,
  Snackbar,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import { useEffect, useState } from 'react';

import PageHeader from '../../../components/PageHeader';
import RoleChip from '../../../components/RoleChip';
import UserAvatar from '../../../components/UserAvatar';
import { urls } from '../../../config/config';
import { useDebounced } from '../../../hooks/useDebounced';
import type { AdminUser, RouteRef } from '../../../redux/types';
import { toApiError, type Envelope, type PageResult } from '../../../utils/api';
import api from '../../../utils/axiosInstance';
import UserDialog from './UserDialog';

function relative(iso: string | null): string {
  if (!iso) return 'Never';
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 60) return 'Just now';
  if (diff < 3600) return `${Math.floor(diff / 60)} min ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

export default function UsersPage() {
  const [query, setQuery] = useState('');
  const [role, setRole] = useState('');
  const [status, setStatus] = useState('');
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(20);
  const [data, setData] = useState<PageResult<AdminUser> | null>(null);
  const [routes, setRoutes] = useState<RouteRef[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<AdminUser | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [dialogKey, setDialogKey] = useState(0);
  const [toast, setToast] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const q = useDebounced(query);

  // Loading is derived: the request key we last finished differs from the one we want.
  const requestKey = JSON.stringify({ q, role, status, page, pageSize, version });
  const [loadedKey, setLoadedKey] = useState<string | null>(null);
  const loading = loadedKey !== requestKey;

  useEffect(() => {
    let cancelled = false;
    const params = JSON.parse(requestKey) as {
      q: string;
      role: string;
      status: string;
      page: number;
      pageSize: number;
    };
    api
      .get<Envelope<PageResult<AdminUser>>>(urls.adminUsers(), {
        params: {
          q: params.q || undefined,
          role: params.role || undefined,
          is_active: params.status ? params.status === 'active' : undefined,
          page: params.page + 1,
          page_size: params.pageSize,
        },
      })
      .then((res) => {
        if (cancelled) return;
        setData(res.data.result);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(toApiError(err).message);
      })
      .finally(() => {
        if (!cancelled) setLoadedKey(requestKey);
      });
    return () => {
      cancelled = true;
    };
  }, [requestKey]);

  useEffect(() => {
    api
      .get<Envelope<PageResult<RouteRef>>>(urls.routes(), { params: { page_size: 100 } })
      .then((res) => setRoutes(res.data.result.items))
      .catch(() => setRoutes([]));
  }, []);

  const openDialog = (user: AdminUser | null) => {
    setEditing(user);
    setDialogKey((k) => k + 1);
    setDialogOpen(true);
  };

  return (
    <Box>
      <PageHeader
        overline="Admin"
        title="Users"
        subtitle="Who can sign in, what they can do, and which routes they order for."
        actions={
          <Button variant="contained" startIcon={<AddRounded />} onClick={() => openDialog(null)}>
            Invite user
          </Button>
        }
      />

      <Card>
        <Box
          sx={{
            p: 2,
            display: 'grid',
            gap: 1.5,
            gridTemplateColumns: { xs: '1fr', sm: '1fr 160px 160px' },
            borderBottom: 1,
            borderColor: 'divider',
          }}
        >
          <TextField
            size="small"
            placeholder="Search by name or email"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setPage(0);
            }}
            slotProps={{
              input: {
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchRounded fontSize="small" />
                  </InputAdornment>
                ),
              },
              htmlInput: { 'aria-label': 'Search users' },
            }}
          />
          <TextField
            select
            size="small"
            label="Role"
            value={role}
            onChange={(e) => {
              setRole(e.target.value);
              setPage(0);
            }}
          >
            <MenuItem value="">All roles</MenuItem>
            <MenuItem value="orderer">Orderer</MenuItem>
            <MenuItem value="manager">Manager</MenuItem>
            <MenuItem value="admin">Admin</MenuItem>
          </TextField>
          <TextField
            select
            size="small"
            label="Status"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setPage(0);
            }}
          >
            <MenuItem value="">Any status</MenuItem>
            <MenuItem value="active">Active</MenuItem>
            <MenuItem value="inactive">Deactivated</MenuItem>
          </TextField>
        </Box>
        <Box sx={{ height: 3 }}>{loading && <LinearProgress />}</Box>
        {error && (
          <Alert severity="error" sx={{ m: 2 }}>
            {error}
          </Alert>
        )}
        <TableContainer>
          <Table>
            <TableHead>
              <TableRow>
                <TableCell>User</TableCell>
                <TableCell>Role</TableCell>
                <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>Routes</TableCell>
                <TableCell>Status</TableCell>
                <TableCell sx={{ display: { xs: 'none', lg: 'table-cell' } }}>
                  Last sign-in
                </TableCell>
                <TableCell align="right" />
              </TableRow>
            </TableHead>
            <TableBody>
              {data?.items.map((u) => (
                <TableRow key={u.id} hover sx={{ opacity: u.is_active ? 1 : 0.6 }}>
                  <TableCell>
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
                      <UserAvatar name={u.full_name} />
                      <Box sx={{ minWidth: 0 }}>
                        <Typography sx={{ fontWeight: 600, fontSize: 14.5 }}>
                          {u.full_name}
                        </Typography>
                        <Typography sx={{ color: 'text.secondary', fontSize: 13 }} noWrap>
                          {u.email}
                        </Typography>
                      </Box>
                    </Box>
                  </TableCell>
                  <TableCell>
                    <RoleChip role={u.role} />
                  </TableCell>
                  <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>
                    {u.role === 'admin' ? (
                      <Typography sx={{ color: 'text.secondary', fontSize: 13.5 }}>
                        All routes
                      </Typography>
                    ) : u.routes.length ? (
                      <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
                        {u.routes.map((r) => (
                          <Tooltip key={r.id} title={r.name}>
                            <Chip size="small" label={r.code} />
                          </Tooltip>
                        ))}
                      </Box>
                    ) : (
                      <Typography sx={{ color: 'warning.main', fontSize: 13.5 }}>
                        None assigned
                      </Typography>
                    )}
                  </TableCell>
                  <TableCell>
                    <Chip
                      size="small"
                      label={u.is_active ? 'Active' : 'Deactivated'}
                      color={u.is_active ? 'success' : 'default'}
                      variant={u.is_active ? 'filled' : 'outlined'}
                      sx={
                        u.is_active
                          ? { bgcolor: 'rgba(46,157,98,0.12)', color: 'success.main' }
                          : undefined
                      }
                    />
                  </TableCell>
                  <TableCell
                    sx={{ display: { xs: 'none', lg: 'table-cell' }, color: 'text.secondary' }}
                  >
                    {relative(u.last_login_at)}
                  </TableCell>
                  <TableCell align="right">
                    <Tooltip title="Edit user">
                      <IconButton onClick={() => openDialog(u)} aria-label={`Edit ${u.full_name}`}>
                        <EditOutlined fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  </TableCell>
                </TableRow>
              ))}
              {data && data.items.length === 0 && (
                <TableRow>
                  <TableCell
                    colSpan={6}
                    sx={{ py: 8, textAlign: 'center', color: 'text.secondary' }}
                  >
                    No users match these filters.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </TableContainer>
        <TablePagination
          component="div"
          count={data?.total ?? 0}
          page={page}
          onPageChange={(_, p) => setPage(p)}
          rowsPerPage={pageSize}
          onRowsPerPageChange={(e) => {
            setPageSize(Number(e.target.value));
            setPage(0);
          }}
          rowsPerPageOptions={[10, 20, 50, 100]}
        />
      </Card>

      <UserDialog
        key={dialogKey}
        open={dialogOpen}
        user={editing}
        routes={routes}
        onClose={() => setDialogOpen(false)}
        onSaved={(u, created) => {
          setDialogOpen(false);
          setToast(created ? `${u.full_name} can now sign in` : `Saved ${u.full_name}`);
          setVersion((v) => v + 1);
        }}
      />
      <Snackbar
        open={!!toast}
        autoHideDuration={3500}
        onClose={() => setToast(null)}
        message={toast}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      />
    </Box>
  );
}
