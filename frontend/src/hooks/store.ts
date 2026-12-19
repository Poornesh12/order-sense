import { useDispatch, useSelector } from 'react-redux';

import type { AppDispatch, RootState } from '../redux/storeInitializer';

export const useAppDispatch = useDispatch.withTypes<AppDispatch>();
export const useAppSelector = useSelector.withTypes<RootState>();

export function useCurrentUser() {
  return useAppSelector((s) => s.auth.user);
}

export function useCan() {
  const permissions = useAppSelector((s) => s.auth.user?.permissions);
  return (permission?: string) => !permission || !!permissions?.includes(permission);
}
