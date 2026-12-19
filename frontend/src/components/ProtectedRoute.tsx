import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router';

import { useAppSelector, useCan } from '../hooks/store';
import PageNotFound from '../view/PageNotFound/PageNotFound';

interface Props {
  permission?: string;
  children: ReactNode;
}

/** Requires a signed-in user and, optionally, a permission (otherwise shows "not found"). */
export default function ProtectedRoute({ permission, children }: Props) {
  const status = useAppSelector((s) => s.auth.status);
  const can = useCan();
  const location = useLocation();
  if (status === 'anonymous') {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  if (!can(permission)) return <PageNotFound />;
  return <>{children}</>;
}
