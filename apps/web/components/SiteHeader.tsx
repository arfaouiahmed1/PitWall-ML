"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const NAV = [
  { href: "/", label: "Race" },
  { href: "/strategy", label: "Strategy" },
  { href: "/accuracy", label: "Accuracy" },
];

export default function SiteHeader() {
  const pathname = usePathname();
  return (
    <header className="border-b border-line">
      <div className="mx-auto flex max-w-6xl items-baseline justify-between gap-6 px-4 py-4 sm:px-6">
        <Link href="/" className="font-display text-xl font-semibold">
          PitWall
        </Link>
        <nav aria-label="Main" className="flex gap-5 text-sm">
          {NAV.map(({ href, label }) => {
            const active = href === "/" ? pathname === "/" : pathname.startsWith(href);
            return (
              <Link key={href} href={href} aria-current={active ? "page" : undefined} className={active ? "border-b-2 border-forecast pb-1" : "pb-1 text-muted hover:text-ink"}>
                {label}
              </Link>
            );
          })}
        </nav>
      </div>
    </header>
  );
}
