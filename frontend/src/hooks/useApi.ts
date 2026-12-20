import { useCallback, useEffect, useState } from 'react';

import { toApiError, type ApiError, type Envelope } from '../utils/api';
import api from '../utils/axiosInstance';

/**
 * GET `url` (with `params`) and keep the result. `loading` is derived from whether the latest request
 * key has finished, so no state is set synchronously inside the effect. `url = null` skips the request.
 */
export function useApi<T>(url: string | null, params?: Record<string, unknown>) {
  const [version, setVersion] = useState(0);
  const key = url ? JSON.stringify({ url, params: params ?? {}, version }) : null;
  const [state, setState] = useState<{
    key: string | null;
    data: T | null;
    error: ApiError | null;
  }>({
    key: null,
    data: null,
    error: null,
  });

  useEffect(() => {
    if (!key) return;
    let cancelled = false;
    const { url: u, params: p } = JSON.parse(key) as {
      url: string;
      params: Record<string, unknown>;
    };
    api
      .get<Envelope<T>>(u, { params: p })
      .then((res) => {
        if (!cancelled) setState({ key, data: res.data.result, error: null });
      })
      .catch((err) => {
        if (!cancelled) setState((s) => ({ key, data: s.data, error: toApiError(err) }));
      });
    return () => {
      cancelled = true;
    };
  }, [key]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return {
    data: state.data,
    error: state.error,
    loading: key !== null && state.key !== key,
    reload,
    setData: (data: T) => setState((s) => ({ ...s, data })),
  };
}
