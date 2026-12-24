import { PublicHeader } from "./PublicHeader";

/** What a visitor sees when a page fails to open. Usually an old tab after an
 *  update (lib/staleBuild.ts reloads once before this is reached), or a dropped
 *  connection; reloading fixes both. Assessment answers survive it. */
export function RouteError() {
  return (
    <div className="cw-report-root min-h-dvh bg-cw-paper font-cw-sans text-cw-ink">
      <PublicHeader />
      <main className="public-container py-16">
        <h1 className="font-cw-serif text-3xl">This page did not load</h1>
        <p className="mt-4">
          Check your connection and try again. Anything you have already answered in this tab is
          kept.
        </p>
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="mt-6 min-h-[44px] underline underline-offset-4"
        >
          Try again
        </button>
      </main>
    </div>
  );
}
