import { alpha, createTheme } from '@mui/material/styles';

export const brand = {
  lime: '#a5cf4f',
  limeDark: '#6f9a1f',
  navy: '#003349',
  navyDeep: '#00202f',
};

const shared = {
  shape: { borderRadius: 12 },
  typography: {
    fontFamily: '"Inter Variable", "Inter", system-ui, -apple-system, "Segoe UI", sans-serif',
    h1: { fontWeight: 700, letterSpacing: '-0.025em' },
    h2: { fontWeight: 700, letterSpacing: '-0.02em' },
    h3: { fontWeight: 700, letterSpacing: '-0.02em' },
    h4: { fontWeight: 700, letterSpacing: '-0.015em', fontSize: '1.75rem' },
    h5: { fontWeight: 650, letterSpacing: '-0.01em' },
    h6: { fontWeight: 650, fontSize: '1.05rem' },
    subtitle1: { fontWeight: 600 },
    subtitle2: { fontWeight: 600, fontSize: '0.8125rem' },
    overline: { fontWeight: 700, letterSpacing: '0.08em', fontSize: '0.6875rem' },
    button: { textTransform: 'none' as const, fontWeight: 600 },
  },
};

export const theme = createTheme({
  ...shared,
  cssVariables: { colorSchemeSelector: 'data-color-scheme' },
  colorSchemes: {
    light: {
      palette: {
        primary: {
          main: brand.lime,
          light: '#c3e186',
          dark: brand.limeDark,
          contrastText: brand.navy,
        },
        secondary: {
          main: brand.navy,
          light: '#1d5a78',
          dark: brand.navyDeep,
          contrastText: '#ffffff',
        },
        background: { default: '#f5f7f2', paper: '#ffffff' },
        text: { primary: '#0f2430', secondary: '#5b6b73' },
        divider: '#e4e8df',
        success: { main: '#2e9d62' },
        warning: { main: '#d98a1c' },
        error: { main: '#d1453b' },
        info: { main: '#2f7fb5' },
      },
    },
    dark: {
      palette: {
        primary: {
          main: brand.lime,
          light: '#c3e186',
          dark: '#8fbb37',
          contrastText: brand.navyDeep,
        },
        secondary: { main: '#7fb8d4', contrastText: brand.navyDeep },
        background: { default: '#08161e', paper: '#0e212c' },
        text: { primary: '#e8eef0', secondary: '#9aabb3' },
        divider: '#1c3341',
        success: { main: '#4cc485' },
        warning: { main: '#f0a640' },
        error: { main: '#ef6a5f' },
        info: { main: '#5aa9de' },
      },
    },
  },
  components: {
    MuiCssBaseline: {
      styleOverrides: { body: { WebkitFontSmoothing: 'antialiased' } },
    },
    MuiButton: {
      defaultProps: { disableElevation: true },
      styleOverrides: {
        root: { borderRadius: 10, paddingInline: 16 },
        sizeLarge: { paddingBlock: 11, fontSize: '0.95rem' },
      },
      variants: [
        {
          // Lime text on white is too faint; use the darker green in light mode.
          props: (p) => p.color === 'primary' && (p.variant === 'outlined' || p.variant === 'text'),
          style: ({ theme }) => ({
            color: theme.vars?.palette.primary.dark,
            ...theme.applyStyles('dark', { color: theme.vars?.palette.primary.main }),
          }),
        },
      ],
    },
    MuiCard: {
      defaultProps: { elevation: 0 },
      styleOverrides: {
        root: ({ theme }) => ({
          border: `1px solid ${theme.vars.palette.divider}`,
          borderRadius: 16,
          boxShadow: '0 1px 2px rgba(15, 36, 48, 0.04), 0 4px 16px rgba(15, 36, 48, 0.04)',
        }),
      },
    },
    MuiPaper: { styleOverrides: { rounded: { borderRadius: 16 } } },
    MuiTextField: { defaultProps: { fullWidth: true } },
    MuiOutlinedInput: {
      styleOverrides: {
        root: ({ theme }) => ({
          borderRadius: 10,
          backgroundColor: theme.vars.palette.background.paper,
        }),
      },
    },
    MuiChip: {
      styleOverrides: { root: { fontWeight: 600, borderRadius: 8 }, sizeSmall: { height: 24 } },
    },
    MuiTableCell: {
      styleOverrides: {
        head: ({ theme }) => ({
          fontWeight: 600,
          fontSize: '0.75rem',
          textTransform: 'uppercase',
          letterSpacing: '0.05em',
          color: theme.vars.palette.text.secondary,
          backgroundColor: 'transparent',
        }),
        root: ({ theme }) => ({ borderColor: theme.vars.palette.divider }),
      },
    },
    MuiDialog: {
      styleOverrides: { paper: { borderRadius: 18 } },
    },
    MuiTooltip: {
      styleOverrides: { tooltip: { fontSize: '0.75rem', borderRadius: 8 } },
    },
    MuiListItemButton: {
      styleOverrides: { root: { borderRadius: 10 } },
    },
    MuiAlert: {
      styleOverrides: { root: { borderRadius: 12 } },
    },
  },
});

export const softBg = (color: string, amount = 0.12) => alpha(color, amount);
