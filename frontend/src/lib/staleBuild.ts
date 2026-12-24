/**
 * After an update the old build's files are gone, so a tab opened before it
 * cannot load its next page. Vite reports that as `vite:preloadError`; loading
 * the page again fetches the new build. Once a minute at most, so a file that
 * is really missing ends on the error page instead of reloading for ever.
 */
const KEY = "cw.reloaded-at";
const AGAIN_AFTER_MS = 60_000;

export function shouldReload(now: number, storage: Pick<Storage, "getItem" | "setItem">): boolean {
  try {
    if (now - Number(storage.getItem(KEY) ?? 0) < AGAIN_AFTER_MS) return false;
    storage.setItem(KEY, String(now));
    return true;
  } catch {
    // Nowhere to remember that we tried, so do not risk a loop.
    return false;
  }
}

export function recoverFromStaleBuild(): void {
  window.addEventListener("vite:preloadError", () => {
    if (shouldReload(Date.now(), window.sessionStorage)) window.location.reload();
  });
}
