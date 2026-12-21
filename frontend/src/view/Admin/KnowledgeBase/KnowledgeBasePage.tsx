import CloudUploadOutlined from '@mui/icons-material/CloudUploadOutlined';
import DeleteOutlineRounded from '@mui/icons-material/DeleteOutlineRounded';
import DescriptionOutlined from '@mui/icons-material/DescriptionOutlined';
import RefreshRounded from '@mui/icons-material/RefreshRounded';
import {
  Alert,
  Box,
  Button,
  Card,
  IconButton,
  LinearProgress,
  Snackbar,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import { type DragEvent, useRef, useState } from 'react';

import PageHeader from '../../../components/PageHeader';
import { urls } from '../../../config/config';
import { useApi } from '../../../hooks/useApi';
import { toApiError } from '../../../utils/api';
import api from '../../../utils/axiosInstance';
import { formatDateTime } from '../../../utils/format';

interface Doc {
  id: number;
  title: string;
  file_name: string;
  chunk_count: number;
  embedding_model: string | null;
  updated_at: string;
  size: number;
}

export default function KnowledgeBasePage() {
  const docs = useApi<Doc[]>(urls.knowledge());
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const run = async (fn: () => Promise<string>) => {
    setBusy(true);
    setError(null);
    try {
      setToast(await fn());
      docs.reload();
    } catch (err) {
      const e = toApiError(err);
      setError(
        e.code === 'ASSISTANT_NOT_CONFIGURED'
          ? 'Uploading needs embeddings, which need a Gemini API key.'
          : e.message,
      );
    } finally {
      setBusy(false);
    }
  };

  const upload = (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    run(async () => {
      const form = new FormData();
      form.append('file', file);
      const res = await api.post(urls.knowledge(), form);
      return res.data.result.re_embedded ? `Indexed ${file.name}` : `${file.name} is unchanged`;
    });
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    upload(e.dataTransfer.files);
  };

  return (
    <Box>
      <PageHeader
        overline="Admin"
        title="Knowledge base"
        subtitle="Approved policy and FAQ documents the assistant searches and cites."
        actions={
          <Button
            startIcon={<RefreshRounded />}
            onClick={() =>
              run(
                async () =>
                  `Re-indexed ${(await api.post(urls.knowledgeReindex())).data.result.reindexed} documents`,
              )
            }
            disabled={busy}
          >
            Re-index all
          </Button>
        }
      />
      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
          {error}
        </Alert>
      )}
      <Box
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => input.current?.click()}
        sx={{
          mb: 3,
          p: 4,
          borderRadius: 4,
          border: 2,
          borderStyle: 'dashed',
          borderColor: dragging ? 'primary.main' : 'divider',
          bgcolor: dragging ? 'rgba(165,207,79,0.08)' : 'background.paper',
          textAlign: 'center',
          cursor: 'pointer',
        }}
      >
        <CloudUploadOutlined sx={{ fontSize: 36, color: 'text.secondary' }} />
        <Typography sx={{ fontWeight: 600, mt: 1 }}>
          Drop a .md or .txt file here, or click to choose
        </Typography>
        <Typography sx={{ color: 'text.secondary', fontSize: 13.5 }}>
          Up to 1 MB. Uploading a file with the same name replaces it.
        </Typography>
        <input
          ref={input}
          type="file"
          accept=".md,.txt,text/markdown,text/plain"
          hidden
          onChange={(e) => upload(e.target.files)}
        />
      </Box>
      <Card>
        {(docs.loading || busy) && <LinearProgress />}
        <Table>
          <TableHead>
            <TableRow>
              <TableCell>Document</TableCell>
              <TableCell align="right">Chunks</TableCell>
              <TableCell sx={{ display: { xs: 'none', md: 'table-cell' } }}>Updated</TableCell>
              <TableCell />
            </TableRow>
          </TableHead>
          <TableBody>
            {docs.data?.map((d) => (
              <TableRow key={d.id} hover>
                <TableCell>
                  <Box sx={{ display: 'flex', gap: 1.5, alignItems: 'center' }}>
                    <DescriptionOutlined sx={{ color: 'text.secondary' }} />
                    <Box>
                      <Typography sx={{ fontWeight: 600, fontSize: 14.5 }}>{d.title}</Typography>
                      <Typography sx={{ fontSize: 12.5, color: 'text.secondary' }}>
                        {d.file_name} · {(d.size / 1024).toFixed(1)} KB
                      </Typography>
                    </Box>
                  </Box>
                </TableCell>
                <TableCell align="right">{d.chunk_count}</TableCell>
                <TableCell
                  sx={{ display: { xs: 'none', md: 'table-cell' }, color: 'text.secondary' }}
                >
                  {formatDateTime(d.updated_at)}
                </TableCell>
                <TableCell align="right">
                  <Tooltip title="Delete">
                    <IconButton
                      aria-label={`Delete ${d.title}`}
                      onClick={() =>
                        run(async () => {
                          await api.delete(urls.knowledgeDoc(d.id));
                          return `Deleted ${d.title}`;
                        })
                      }
                    >
                      <DeleteOutlineRounded fontSize="small" />
                    </IconButton>
                  </Tooltip>
                </TableCell>
              </TableRow>
            ))}
            {docs.data && docs.data.length === 0 && (
              <TableRow>
                <TableCell colSpan={4} sx={{ py: 6, textAlign: 'center', color: 'text.secondary' }}>
                  No documents yet.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </Card>
      <Snackbar
        open={!!toast}
        autoHideDuration={3500}
        onClose={() => setToast(null)}
        message={toast}
      />
    </Box>
  );
}
