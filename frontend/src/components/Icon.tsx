const paths = {
  toolkit: (
    <>
      <rect x="3" y="7" width="18" height="14" rx="3" />
      <path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M3 12h18M9 12v3h6v-3" />
    </>
  ),
  grid: (
    <>
      <rect x="3" y="3" width="7" height="7" rx="2" />
      <rect x="14" y="3" width="7" height="7" rx="2" />
      <rect x="3" y="14" width="7" height="7" rx="2" />
      <rect x="14" y="14" width="7" height="7" rx="2" />
    </>
  ),
  search: (
    <>
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="m16 16 4 4" />
    </>
  ),
  chevron: <path d="m9 5 7 7-7 7" />,
  close: <path d="m6 6 12 12M6 18 18 6" />,
  back: <path d="M20 12H4m6-6-6 6 6 6" />,
  chat: <path d="M21 11a9 9 0 0 1-13.7 7.8L3 20l1.2-4.3A9 9 0 1 1 21 11ZM8 10h8m-8 4h5" />,
  success: <><circle cx="12" cy="12" r="9.5" /><path d="m7.5 12 3 3 6-6" /></>,
  error: <><circle cx="12" cy="12" r="9.5" /><path d="M12 7v6m0 4v.1" /></>,
  warning: <path d="M12 9v4m0 3v.1M10.2 4a2.1 2.1 0 0 1 3.6 0l8 14a2 2 0 0 1-1.8 3H4a2 2 0 0 1-1.8-3Z" />,
  stop: <rect x="5" y="5" width="14" height="14" rx="2" />,
  stopped: <><circle cx="12" cy="12" r="9.5" /><path d="m9 9 6 6m0-6-6 6" /></>,
  plus: <path d="M4 12h16M12 4v16" />,
  settings: (
    <>
      <path d="M4 7h16M4 17h16" />
      <circle cx="9" cy="7" r="3" fill="var(--panel)" />
      <circle cx="15" cy="17" r="3" fill="var(--panel)" />
    </>
  ),
  monitor: (
    <>
      <rect x="3" y="3" width="18" height="13" rx="2" />
      <path d="M8 21h8m-4-5v5" />
    </>
  ),
  sun: (
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" />
    </>
  ),
  moon: <path d="M20.5 13.5A9 9 0 0 1 10.5 3a9 9 0 1 0 10 10.5Z" />,
  upload: (
    <>
      <path d="M12 16V3m-5 5 5-5 5 5M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4" />
    </>
  ),
  folder: <path d="M3 7V5a2 2 0 0 1 2-2h4l3 4h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" />,
  file: (
    <>
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6Zm0 0v6h6M8 13h8m-8 4h5" />
    </>
  ),
  image: (
    <>
      <rect x="3" y="3" width="18" height="18" rx="3" />
      <circle cx="8" cy="8" r="1.5" />
      <path d="m21 15-5-5L5 21" />
    </>
  ),
  globe: (
    <>
      <circle cx="12" cy="12" r="9" />
      <ellipse cx="12" cy="12" rx="4" ry="9" />
      <path d="M3 12h18" />
    </>
  ),
  magnet: (
    <>
      <path d="M4 4h5v9a3 3 0 0 0 6 0V4h5v9a8 8 0 0 1-16 0V4Z" />
      <path d="M4 8h5m6 0h5" />
    </>
  ),
  film: (
    <>
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <path d="M7 3v18M17 3v18M3 8h4m-4 8h4m10-8h4m-4 8h4" />
      <path d="m10 9 4 3-4 3Z" />
    </>
  ),
  download: (
    <>
      <path d="M12 3v12m-5-5 5 5 5-5M4 17v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" />
    </>
  ),
  markdown: (
    <>
      <rect x="2" y="4" width="20" height="16" rx="3" />
      <path d="M6 16V8l3 4 3-4v8m4-7v7m-2-2 2 2 2-2" />
    </>
  ),
  broom: (
    <>
      <path d="m16 3-5 8m-4-1 8 5-5 7-8-5 5-7Zm-2 5 8 5M6 18l3-4" />
    </>
  ),
  photos: (
    <>
      <rect x="6" y="3" width="15" height="15" rx="3" />
      <path d="M3 7v12a2 2 0 0 0 2 2h12m-9-3 6-6 7 5" />
      <circle cx="11" cy="8" r="1" />
    </>
  ),
  package: (
    <>
      <path d="m12 2 9 5v10l-9 5-9-5V7l9-5Zm-9 5 9 5 9-5M12 12v10M7.5 4.5l9 5" />
    </>
  ),
  check: <path d="m5 12 4 4L19 6" />,
  activity: <path d="M2 12h4l3-8 6 16 3-8h4" />,
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </>
  ),
} as const

export type IconName = keyof typeof paths

export default function Icon({
  name,
  size = 20,
  className,
}: {
  name: IconName
  size?: number
  className?: string
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      {paths[name]}
    </svg>
  )
}
