import { createBrowserRouter, Navigate, RouterProvider } from 'react-router';

import ProtectedRoute from '../../components/ProtectedRoute';
import ChangePassword from '../Account/ChangePassword';
import UsersPage from '../Admin/Users/UsersPage';
import Dashboard from '../Dashboard/Dashboard';
import Login from '../LoginComponent/Login';
import PageNotFound from '../PageNotFound/PageNotFound';
import AppLayout from './AppLayout';

export function buildRoutes() {
  return [
    { path: '/login', element: <Login /> },
    {
      element: (
        <ProtectedRoute>
          <AppLayout />
        </ProtectedRoute>
      ),
      children: [
        { index: true, element: <Dashboard /> },
        {
          path: 'admin/users',
          element: (
            <ProtectedRoute permission="admin:users">
              <UsersPage />
            </ProtectedRoute>
          ),
        },
        { path: 'account/password', element: <ChangePassword /> },
        { path: 'admin', element: <Navigate to="/admin/users" replace /> },
        { path: '*', element: <PageNotFound /> },
      ],
    },
  ];
}

const router = createBrowserRouter(buildRoutes());

export default function App() {
  return <RouterProvider router={router} />;
}
