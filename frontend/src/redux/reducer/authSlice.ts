import { createAsyncThunk, createSlice, type PayloadAction } from '@reduxjs/toolkit';

import { urls } from '../../config/config';
import { toApiError, type ApiError, type Envelope } from '../../utils/api';
import api, { refreshAccessToken } from '../../utils/axiosInstance';
import type { Me } from '../types';

export type AuthStatus = 'restoring' | 'authenticated' | 'anonymous';

export interface AuthState {
  accessToken: string | null; // memory only, never persisted
  user: Me | null;
  status: AuthStatus;
  sessionExpired: boolean;
}

const initialState: AuthState = {
  accessToken: null,
  user: null,
  status: 'restoring',
  sessionExpired: false,
};

/** On app load: try the refresh cookie once to restore the session. */
export const restoreSession = createAsyncThunk('auth/restore', async () => {
  const token = await refreshAccessToken();
  const me = await api.get<Envelope<Me>>(urls.authMe(), {
    headers: { Authorization: `Bearer ${token}` },
  });
  return { token, user: me.data.result };
});

export const login = createAsyncThunk<
  { token: string; user: Me },
  { email: string; password: string },
  { rejectValue: ApiError }
>('auth/login', async (body, { rejectWithValue }) => {
  try {
    const res = await api.post<Envelope<{ access_token: string; user: Me }>>(
      urls.authLogin(),
      body,
    );
    return { token: res.data.result.access_token, user: res.data.result.user };
  } catch (err) {
    return rejectWithValue(toApiError(err));
  }
});

export const logout = createAsyncThunk('auth/logout', async () => {
  try {
    await api.post(urls.authLogout());
  } catch {
    // Signing out locally is what matters; the server cookie expires on its own.
  }
});

export const refreshMe = createAsyncThunk('auth/me', async () => {
  const res = await api.get<Envelope<Me>>(urls.authMe());
  return res.data.result;
});

const authSlice = createSlice({
  name: 'auth',
  initialState,
  reducers: {
    tokenRefreshed(state, action: PayloadAction<string>) {
      state.accessToken = action.payload;
    },
    sessionExpired(state) {
      if (state.status === 'authenticated') state.sessionExpired = true;
      state.accessToken = null;
      state.user = null;
      state.status = 'anonymous';
    },
    clearSessionExpired(state) {
      state.sessionExpired = false;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(restoreSession.fulfilled, (state, { payload }) => {
        state.accessToken = payload.token;
        state.user = payload.user;
        state.status = 'authenticated';
      })
      .addCase(restoreSession.rejected, (state) => {
        state.status = 'anonymous';
      })
      .addCase(login.fulfilled, (state, { payload }) => {
        state.accessToken = payload.token;
        state.user = payload.user;
        state.status = 'authenticated';
        state.sessionExpired = false;
      })
      .addCase(logout.fulfilled, (state) => {
        state.accessToken = null;
        state.user = null;
        state.status = 'anonymous';
      })
      .addCase(refreshMe.fulfilled, (state, { payload }) => {
        state.user = payload;
      });
  },
});

export const { tokenRefreshed, sessionExpired, clearSessionExpired } = authSlice.actions;
export default authSlice.reducer;
