import { createBrowserRouter, Navigate, RouterProvider } from 'react-router';

import ProtectedRoute from '../../components/ProtectedRoute';
import ChangePassword from '../Account/ChangePassword';
import EventsPage from '../Admin/Events/EventsPage';
import AutopilotSettings from '../Settings/AutopilotSettings';
import AccessTokens from '../Settings/AccessTokens';
import MemorySettings from '../Settings/MemorySettings';
import AssistantTurnsPage from '../Admin/AssistantTurns/AssistantTurnsPage';
import TurnDetailPage from '../Admin/AssistantTurns/TurnDetailPage';
import KnowledgeBasePage from '../Admin/KnowledgeBase/KnowledgeBasePage';
import UsersPage from '../Admin/Users/UsersPage';
import Dashboard from '../Dashboard/Dashboard';
import Login from '../LoginComponent/Login';
import NewOrder from '../OrderBuilder/NewOrder';
import OrderEditorPage from '../OrderBuilder/OrderEditor';
import Review from '../OrderBuilder/Review';
import OrderDetail from '../Orders/OrderDetail';
import OrdersPage from '../Orders/OrdersPage';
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
        {
          path: 'orders',
          element: (
            <ProtectedRoute permission="order:view">
              <OrdersPage />
            </ProtectedRoute>
          ),
        },
        {
          path: 'orders/new',
          element: (
            <ProtectedRoute permission="order:edit">
              <NewOrder />
            </ProtectedRoute>
          ),
        },
        {
          path: 'orders/:id',
          element: (
            <ProtectedRoute permission="order:view">
              <OrderDetail />
            </ProtectedRoute>
          ),
        },
        {
          path: 'orders/:id/edit',
          element: (
            <ProtectedRoute permission="order:edit">
              <OrderEditorPage />
            </ProtectedRoute>
          ),
        },
        {
          path: 'orders/:id/review',
          element: (
            <ProtectedRoute permission="order:place">
              <Review />
            </ProtectedRoute>
          ),
        },
        {
          path: 'admin/events',
          element: (
            <ProtectedRoute permission="admin:events">
              <EventsPage />
            </ProtectedRoute>
          ),
        },
        {
          path: 'admin/assistant',
          element: (
            <ProtectedRoute permission="admin:assistant">
              <AssistantTurnsPage />
            </ProtectedRoute>
          ),
        },
        {
          path: 'admin/assistant/:id',
          element: (
            <ProtectedRoute permission="admin:assistant">
              <TurnDetailPage />
            </ProtectedRoute>
          ),
        },
        {
          path: 'admin/knowledge',
          element: (
            <ProtectedRoute permission="admin:knowledge">
              <KnowledgeBasePage />
            </ProtectedRoute>
          ),
        },
        { path: 'account/password', element: <ChangePassword /> },
        {
          path: 'settings/access-tokens',
          element: (
            <ProtectedRoute permission="assistant:use">
              <AccessTokens />
            </ProtectedRoute>
          ),
        },
        {
          path: 'settings/memory',
          element: (
            <ProtectedRoute permission="assistant:use">
              <MemorySettings />
            </ProtectedRoute>
          ),
        },
        {
          path: 'settings/autopilot',
          element: (
            <ProtectedRoute permission="order:edit">
              <AutopilotSettings />
            </ProtectedRoute>
          ),
        },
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
