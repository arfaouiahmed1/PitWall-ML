"use client";

export default function ErrorPage({ reset }: { error: Error; reset: () => void }) {
  return (
    <div className="space-y-3">
      <h1 className="font-display text-2xl font-semibold">This page stopped working</h1>
      <button type="button" onClick={reset} className="rounded border border-line px-3 py-2 text-sm hover:bg-raised">
        Try again
      </button>
    </div>
  );
}
