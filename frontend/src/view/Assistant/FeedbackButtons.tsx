import ThumbDownAltOutlined from '@mui/icons-material/ThumbDownAltOutlined';
import ThumbDownAltRounded from '@mui/icons-material/ThumbDownAltRounded';
import ThumbUpAltOutlined from '@mui/icons-material/ThumbUpAltOutlined';
import ThumbUpAltRounded from '@mui/icons-material/ThumbUpAltRounded';
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import { useState } from 'react';

import { useAppDispatch } from '../../hooks/store';
import { sendFeedback } from '../../redux/reducer/assistantSlice';

/** Thumbs up / down under an assistant reply; thumbs down asks for an optional comment. */
export default function FeedbackButtons({
  messageId,
  value,
}: {
  messageId: number;
  value: 'up' | 'down' | null | undefined;
}) {
  const dispatch = useAppDispatch();
  const [asking, setAsking] = useState(false);
  const [comment, setComment] = useState('');

  const submitDown = () => {
    dispatch(sendFeedback({ messageId, rating: 'down', comment: comment.trim() }));
    setAsking(false);
    setComment('');
  };

  const iconSx = { fontSize: 15 };
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.25, mt: 0.25, ml: 0.5 }}>
      <Tooltip title="Good answer">
        <IconButton
          size="small"
          aria-label="Good answer"
          aria-pressed={value === 'up'}
          onClick={() => dispatch(sendFeedback({ messageId, rating: 'up' }))}
          sx={{
            color: value === 'up' ? 'success.main' : 'text.secondary',
            opacity: value === 'up' ? 1 : 0.7,
            p: 0.5,
            '&:hover': { opacity: 1 },
          }}
        >
          {value === 'up' ? <ThumbUpAltRounded sx={iconSx} /> : <ThumbUpAltOutlined sx={iconSx} />}
        </IconButton>
      </Tooltip>
      <Tooltip title="Bad answer">
        <IconButton
          size="small"
          aria-label="Bad answer"
          aria-pressed={value === 'down'}
          onClick={() => setAsking(true)}
          sx={{
            color: value === 'down' ? 'error.main' : 'text.secondary',
            opacity: value === 'down' ? 1 : 0.7,
            p: 0.5,
            '&:hover': { opacity: 1 },
          }}
        >
          {value === 'down' ? (
            <ThumbDownAltRounded sx={iconSx} />
          ) : (
            <ThumbDownAltOutlined sx={iconSx} />
          )}
        </IconButton>
      </Tooltip>
      {value && (
        <Typography sx={{ fontSize: 11.5, color: 'text.secondary', ml: 0.5 }}>
          Thanks for the feedback
        </Typography>
      )}
      <Dialog open={asking} onClose={() => setAsking(false)} fullWidth maxWidth="xs">
        <DialogTitle sx={{ pb: 1 }}>What went wrong?</DialogTitle>
        <DialogContent>
          <Typography sx={{ fontSize: 14, color: 'text.secondary', mb: 1.5 }}>
            Optional. Your comment helps us turn this into a test case.
          </Typography>
          <TextField
            autoFocus
            fullWidth
            multiline
            minRows={3}
            placeholder="e.g. It used the wrong location"
            value={comment}
            onChange={(e) => setComment(e.target.value.slice(0, 2000))}
            slotProps={{ htmlInput: { 'aria-label': 'Feedback comment' } }}
          />
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button color="inherit" onClick={() => setAsking(false)}>
            Cancel
          </Button>
          <Button variant="contained" onClick={submitDown}>
            Send feedback
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
