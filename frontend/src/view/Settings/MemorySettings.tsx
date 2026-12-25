import BookmarkBorderRounded from '@mui/icons-material/BookmarkBorderRounded';
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded';
import EditOutlined from '@mui/icons-material/EditOutlined';
import PlaceOutlined from '@mui/icons-material/PlaceOutlined';
import {
  Alert,
  Box,
  Button,
  Card,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  LinearProgress,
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

interface MemoryRow {
  id: number;
  scope: 'user' | 'location';
  location: string | null;
  text: string;
  created_by: string;
  created_at: string;
  last_used_at: string | null;
  editable: boolean;
}

/** Settings → Assistant memory (spec 05, Req 8.7): what the assistant remembers, editable. */
export default function MemorySettings() {
  const list = useApi<{ items: MemoryRow[]; count: number; limit: number }>(urls.meMemories());
  const [editing, setEditing] = useState<MemoryRow | null>(null);
  const [error, setError] = useState<string | null>(null);

  const remove = async (m: MemoryRow) => {
    setError(null);
    try {
      await api.delete(urls.meMemory(m.id));
      list.reload();
    } catch (err) {
      setError(toApiError(err).message);
    }
  };

  const mine = list.data?.items.filter((m) => m.scope === 'user') ?? [];
  const places = list.data?.items.filter((m) => m.scope === 'location') ?? [];
  return (
    <Box sx={{ maxWidth: 820 }}>
      <PageHeader
        overline="Settings"
        title="Assistant memory"
        subtitle="Preferences the assistant remembers across conversations. It uses them as information only — they never change what you're allowed to do or skip a confirmation."
      />
      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}
      {!list.data && <LinearProgress />}
      {list.data && (
        <>
          <Section
            title="About you"
            empty="Nothing yet. Tell the assistant “remember that …” to add a preference."
            rows={mine}
            onEdit={setEditing}
            onDelete={remove}
          />
          <Section
            title="About locations"
            empty="No location preferences yet. Everyone ordering for a location sees its preferences."
            rows={places}
            onEdit={setEditing}
            onDelete={remove}
          />
          <Typography sx={{ fontSize: 13, color: 'text.secondary', mt: 1 }}>
            {list.data.count} of {list.data.limit} memories used.
          </Typography>
        </>
      )}
      {editing && (
        <EditDialog
          key={editing.id}
          memory={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            list.reload();
          }}
        />
      )}
    </Box>
  );
}

function Section({
  title,
  empty,
  rows,
  onEdit,
  onDelete,
}: {
  title: string;
  empty: string;
  rows: MemoryRow[];
  onEdit: (m: MemoryRow) => void;
  onDelete: (m: MemoryRow) => void;
}) {
  return (
    <Card sx={{ mb: 2.5 }}>
      <Box sx={{ px: 2.5, py: 1.5, borderBottom: 1, borderColor: 'divider' }}>
        <Typography sx={{ fontWeight: 700 }}>{title}</Typography>
      </Box>
      {rows.length === 0 && (
        <Typography sx={{ px: 2.5, py: 2.5, color: 'text.secondary', fontSize: 14 }}>
          {empty}
        </Typography>
      )}
      {rows.map((m) => (
        <Box
          key={m.id}
          data-testid="memory-row"
          sx={{
            display: 'flex',
            alignItems: 'center',
            gap: 1.5,
            px: 2.5,
            py: 1.5,
            borderBottom: 1,
            borderColor: 'divider',
            '&:last-child': { border: 0 },
          }}
        >
          {m.scope === 'location' ? (
            <PlaceOutlined sx={{ color: 'text.secondary' }} />
          ) : (
            <BookmarkBorderRounded sx={{ color: 'text.secondary' }} />
          )}
          <Box sx={{ flexGrow: 1, minWidth: 0 }}>
            <Typography sx={{ fontSize: 14.5 }}>{m.text}</Typography>
            <Typography sx={{ fontSize: 12, color: 'text.secondary', mt: 0.25 }}>
              {m.location && (
                <Chip size="small" label={m.location} sx={{ height: 18, mr: 1, fontSize: 11 }} />
              )}
              Saved {formatDateTime(m.created_at)}
              {m.last_used_at
                ? ` · last used ${formatDateTime(m.last_used_at)}`
                : ' · not used yet'}
              {!m.editable && ' · added by a colleague'}
            </Typography>
          </Box>
          {m.editable && (
            <>
              <Tooltip title="Edit">
                <IconButton size="small" aria-label={`Edit ${m.text}`} onClick={() => onEdit(m)}>
                  <EditOutlined fontSize="small" />
                </IconButton>
              </Tooltip>
              <Tooltip title="Delete">
                <IconButton
                  size="small"
                  aria-label={`Delete ${m.text}`}
                  onClick={() => onDelete(m)}
                >
                  <DeleteOutlineRounded fontSize="small" />
                </IconButton>
              </Tooltip>
            </>
          )}
        </Box>
      ))}
    </Card>
  );
}

function EditDialog({
  memory,
  onClose,
  onSaved,
}: {
  memory: MemoryRow;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [text, setText] = useState(memory.text);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await api.patch(urls.meMemory(memory.id), { text });
      onSaved();
    } catch (err) {
      setError(toApiError(err).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm">
      <DialogTitle>Edit memory</DialogTitle>
      <DialogContent>
        <TextField
          autoFocus
          fullWidth
          multiline
          minRows={2}
          value={text}
          onChange={(e) => setText(e.target.value.slice(0, 300))}
          helperText={`${text.length}/300`}
          slotProps={{ htmlInput: { 'aria-label': 'Memory text' } }}
          sx={{ mt: 1 }}
        />
        {error && (
          <Alert severity="error" sx={{ mt: 1 }}>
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
          disabled={text.trim().length < 3}
        >
          Save
        </Button>
      </DialogActions>
    </Dialog>
  );
}
