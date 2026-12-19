import '@fontsource-variable/inter';
import '../styles/global.scss';

import { CssBaseline } from '@mui/material';
import { ThemeProvider } from '@mui/material/styles';
import { StrictMode, useEffect } from 'react';
import { createRoot } from 'react-dom/client';
import { Provider } from 'react-redux';

import SplashScreen from '../components/SplashScreen';
import { loadConfig } from '../config/config';
import { useAppDispatch, useAppSelector } from '../hooks/store';
import { restoreSession } from '../redux/reducer/authSlice';
import { makeStore } from '../redux/storeInitializer';
import { theme } from '../styles/theme';
import App from './app/App';

function Bootstrap() {
  const dispatch = useAppDispatch();
  const status = useAppSelector((s) => s.auth.status);
  useEffect(() => {
    dispatch(restoreSession());
  }, [dispatch]);
  return status === 'restoring' ? <SplashScreen /> : <App />;
}

async function main() {
  await loadConfig();
  const store = makeStore();
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <Provider store={store}>
        <ThemeProvider theme={theme} defaultMode="system">
          <CssBaseline enableColorScheme />
          <Bootstrap />
        </ThemeProvider>
      </Provider>
    </StrictMode>,
  );
}

main();
