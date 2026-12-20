import AddRounded from '@mui/icons-material/AddRounded';
import RemoveRounded from '@mui/icons-material/RemoveRounded';
import { Box, IconButton, InputBase } from '@mui/material';

interface Props {
  value: string;
  onChange: (v: string) => void;
  error?: boolean;
  disabled?: boolean;
  label: string;
  step?: number;
}

export default function QtyInput({ value, onChange, error, disabled, label, step = 1 }: Props) {
  const n = Number(value) || 0;
  return (
    <Box
      sx={{
        display: 'inline-flex',
        alignItems: 'center',
        border: 1.5,
        borderRadius: 2.5,
        borderColor: error ? 'error.main' : n > 0 ? 'primary.main' : 'divider',
        bgcolor: n > 0 && !error ? 'rgba(165,207,79,0.08)' : 'background.paper',
        opacity: disabled ? 0.5 : 1,
      }}
    >
      <IconButton
        size="small"
        disabled={disabled || n <= 0}
        onClick={() => onChange(String(Math.max(0, n - step)))}
        aria-label={`Decrease ${label}`}
      >
        <RemoveRounded fontSize="small" />
      </IconButton>
      <InputBase
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value.replace(/[^\d.]/g, ''))}
        onFocus={(e) => e.target.select()}
        inputProps={{ inputMode: 'numeric', 'aria-label': `Quantity for ${label}` }}
        sx={{ width: 44, '& input': { textAlign: 'center', fontWeight: 650, p: 0.5 } }}
      />
      <IconButton
        size="small"
        disabled={disabled}
        onClick={() => onChange(String(n + step))}
        aria-label={`Increase ${label}`}
      >
        <AddRounded fontSize="small" />
      </IconButton>
    </Box>
  );
}
