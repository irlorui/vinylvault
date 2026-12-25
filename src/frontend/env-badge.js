/**
 * Shows the DEV badge when the backend runs on dev data.
 * Shared by index.html and catalog.html. The badge starts hidden and stays
 * hidden on any failure, so it can never appear in the main version by mistake.
 */
(async () => {
  try {
    const res = await fetch('/api/environment');
    if (!res.ok) return;
    const { is_dev: isDev } = await res.json();
    if (isDev === true) document.getElementById('dev-badge').classList.remove('hidden');
  } catch {
    // Informational only: leave the badge hidden.
  }
})();
