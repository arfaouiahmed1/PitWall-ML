import Link from "next/link";

export default function NotFound() {
  return (
    <div className="space-y-3">
      <h1 className="font-display text-2xl font-semibold">That page does not exist</h1>
      <Link href="/" className="text-forecast underline">
        Back to the race
      </Link>
    </div>
  );
}
