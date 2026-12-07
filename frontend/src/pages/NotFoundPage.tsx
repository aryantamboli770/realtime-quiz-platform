interface NotFoundPageProps {
  onNavigate: (path: string) => void;
}

export function NotFoundPage({ onNavigate }: NotFoundPageProps) {
  return (
    <main className="mx-auto max-w-lg px-4 py-16 text-center">
      <p className="text-6xl font-black text-indigo-700 dark:text-indigo-400">404</p>
      <h1 className="mt-3 text-2xl font-extrabold">Page not found</h1>
      <p className="mt-2 text-sm" style={{ color: "var(--text-secondary)" }}>
        The page you requested does not exist.
      </p>
      <button
        type="button"
        onClick={() => onNavigate("/")}
        className="mt-6 inline-flex min-h-12 items-center rounded-2xl bg-indigo-700 px-6 py-3 text-sm font-extrabold text-white hover:bg-indigo-800"
      >
        Back to Quizzy Home
      </button>
    </main>
  );
}
