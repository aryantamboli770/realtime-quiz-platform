import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Header } from "./components/Header";
import { loadTheme, saveTheme, type ThemeMode } from "./lib/session";
import { normalizeRoomCode } from "./lib/validation";
import { HostBuilderPage } from "./pages/HostBuilderPage";
import { HostRoomPage } from "./pages/HostRoomPage";
import { JoinPage } from "./pages/JoinPage";
import { LandingPage } from "./pages/LandingPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PlayerRoomPage } from "./pages/PlayerRoomPage";

export function App() {
  const [pathname, setPathname] = useState(() => window.location.pathname);
  const [theme, setTheme] = useState<ThemeMode>(() => loadTheme());

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    saveTheme(theme);
  }, [theme]);

  useEffect(() => {
    const onPopState = () => setPathname(window.location.pathname);
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const navigate = useCallback((to: string) => {
    const targetUrl = new URL(to, window.location.origin);
    window.history.pushState({}, "", targetUrl.pathname + targetUrl.search);
    setPathname(targetUrl.pathname);
  }, []);

  let content: ReactNode;
  const hostRoomMatch = pathname.match(/^\/host\/([A-Za-z0-9]+)\/?$/);
  const playRoomMatch = pathname.match(/^\/play\/([A-Za-z0-9]+)\/?$/);

  if (pathname === "/" || pathname === "") {
    content = <LandingPage onNavigate={navigate} />;
  } else if (pathname === "/host" || pathname === "/host/") {
    content = <HostBuilderPage onNavigate={navigate} />;
  } else if (hostRoomMatch) {
    content = (
      <HostRoomPage
        roomCode={normalizeRoomCode(hostRoomMatch[1])}
        onNavigate={navigate}
      />
    );
  } else if (pathname === "/join" || pathname === "/join/") {
    content = <JoinPage onNavigate={navigate} />;
  } else if (playRoomMatch) {
    content = (
      <PlayerRoomPage
        roomCode={normalizeRoomCode(playRoomMatch[1])}
        onNavigate={navigate}
      />
    );
  } else {
    content = <NotFoundPage onNavigate={navigate} />;
  }

  return (
    <div className="min-h-screen">
      <Header
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
        onNavigateHome={() => navigate("/")}
      />
      {content}
    </div>
  );
}

export default App;
