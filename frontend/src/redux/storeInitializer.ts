import { combineReducers, configureStore } from '@reduxjs/toolkit';

import { registerAuthHooks } from '../utils/axiosInstance';
import assistantReducer from './reducer/assistantSlice';
import authReducer, { sessionExpired, tokenRefreshed } from './reducer/authSlice';

const rootReducer = combineReducers({ auth: authReducer, assistant: assistantReducer });

export function makeStore(preloaded?: Partial<RootState>) {
  const store = configureStore({ reducer: rootReducer, preloadedState: preloaded as RootState });
  registerAuthHooks({
    getToken: () => store.getState().auth.accessToken,
    onRefreshed: (token) => store.dispatch(tokenRefreshed(token)),
    onSessionExpired: () => store.dispatch(sessionExpired()),
  });
  return store;
}

export type RootState = ReturnType<typeof rootReducer>;
export type AppStore = ReturnType<typeof makeStore>;
export type AppDispatch = AppStore['dispatch'];
