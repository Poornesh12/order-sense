import { Avatar } from '@mui/material';

const PALETTE = ['#003349', '#2f7fb5', '#6f9a1f', '#b4532a', '#6b4fa0', '#1f8a7a'];

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/);
  return (
    (parts[0]?.[0] ?? '') + (parts.length > 1 ? parts[parts.length - 1][0] : '')
  ).toUpperCase();
}

export default function UserAvatar({ name, size = 36 }: { name: string; size?: number }) {
  const color = PALETTE[[...name].reduce((a, c) => a + c.charCodeAt(0), 0) % PALETTE.length];
  return (
    <Avatar
      sx={{ width: size, height: size, bgcolor: color, fontSize: size * 0.38, fontWeight: 650 }}
    >
      {initials(name)}
    </Avatar>
  );
}
