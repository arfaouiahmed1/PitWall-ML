"use client";

import { useState } from "react";
import { DRIVER_FALLBACK, getTeamColor } from "@/lib/drivers";

/** Matched on the three-letter code: car numbers move between seasons. */
const HEADSHOTS = new Map(Object.values(DRIVER_FALLBACK).map((d) => [d.code, d.image]));

export function Portrait({ code, team, size }: { code: string | null; team: string | null; size: number }) {
  const [failed, setFailed] = useState<string | null>(null);
  const src = code ? HEADSHOTS.get(code) : undefined;
  return (
    <span aria-hidden className="inline-block shrink-0 overflow-hidden rounded-full border-2 bg-raised" style={{ width: size, height: size, borderColor: getTeamColor(team ?? "") }}>
      {src && failed !== src && (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={src} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(src)} className="size-full object-cover object-top" />
      )}
    </span>
  );
}
