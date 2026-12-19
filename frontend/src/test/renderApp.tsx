import { CssBaseline } from '@mui/material';
import { ThemeProvider } from '@mui/material/styles';
import { render } from '@testing-library/react';
import { Provider } from 'react-redux';
import { createMemoryRouter, RouterProvider } from 'react-router';

import type { Me } from '../redux/types';
import { makeStore } from '../redux/storeInitializer';
import { theme } from '../styles/theme';
import { buildRoutes } from '../view/app/App';

export function renderApp(path = '/', auth?: { user: Me; token?: string }) {
  const store = makeStore(
    auth
      ? {
          auth: {
            accessToken: auth.token ?? 'token-1',
            user: auth.user,
            status: 'authenticated',
            sessionExpired: false,
          },
        }
      : { auth: { accessToken: null, user: null, status: 'anonymous', sessionExpired: false } },
  );
  const router = createMemoryRouter(buildRoutes(), { initialEntries: [path] });
  const utils = render(
    <Provider store={store}>
      <ThemeProvider theme={theme}>
        <CssBaseline />
        <RouterProvider router={router} />
      </ThemeProvider>
    </Provider>,
  );
  return { ...utils, store, router };
}
