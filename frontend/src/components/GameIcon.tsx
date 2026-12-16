import { useState } from "react";

/** The game's Roblox icon, or its initial when there is none or it fails to load. */
export function GameIcon({ url, title, className }: { url: string; title: string; className: string }) {
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  if (url && failedUrl !== url) {
    return (
      <img
        src={url}
        alt=""
        loading="lazy"
        decoding="async"
        referrerPolicy="no-referrer"
        className={`shrink-0 rounded bg-raised object-cover ${className}`}
        onError={() => setFailedUrl(url)}
      />
    );
  }
  return (
    <span
      aria-hidden="true"
      className={`grid shrink-0 place-items-center rounded bg-raised text-xs font-semibold text-muted ${className}`}
    >
      {title.match(/[\p{L}\p{N}]/u)?.[0].toUpperCase() ?? "?"}
    </span>
  );
}
