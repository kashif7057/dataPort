import { useAuth } from "./auth/AuthContext";
import { LoginPage } from "./components/LoginPage";
import { Workspace } from "./components/Workspace";
import { Spinner } from "./components/ui";

export default function App() {
  const { user, loading } = useAuth();
  if (loading) return <div className="grid h-full place-items-center text-muted"><Spinner /></div>;
  return user ? <Workspace key={user.user_id} user={user} /> : <LoginPage />;
}
