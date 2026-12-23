const paths = {
  projects: "M3 8V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8ZM3 10h18",
  memory: "M12 2.8 2.5 8l9.5 5.2L21.5 8 12 2.8ZM2.5 12l9.5 5.2 9.5-5.2M2.5 16l9.5 5.2 9.5-5.2",
  apps: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  keys: "M13.2 13.6A5.9 5.9 0 1 0 10.4 11L3 18.4V21h4v-3h3v-2h1.5l1.7-2.4ZM16.5 7.5h.01",
  person: "M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4.5 21v-2a6 6 0 0 1 6-6h3a6 6 0 0 1 6 6v2",
  chat: "M21 12a9 9 0 0 1-9 9 10 10 0 0 1-4.3-1L3 21l1.1-4.8A9 9 0 1 1 21 12Z",
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5",
  moon: "M20.6 14.2A9 9 0 0 1 9.8 3.4a9 9 0 1 0 10.8 10.8Z",
  search: "M17.5 10.5a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 5 5",
  add: "M5 12h14M12 5v14",
  next: "m9 5 7 7-7 7",
  back: "M20 12H4m6-6-6 6 6 6",
  open: "M5 19 19 5M6 5h13v13",
  down: "m5 9 7 7 7-7",
  refresh: "M20 4v6h-6M4 20v-6h6M20 10a8.3 8.3 0 0 0-15.7-1.4M4 14a8.3 8.3 0 0 0 15.7 1.4",
  lock: "M6 10h12a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1Zm2 0V7a4 4 0 0 1 8 0v3m-4 5v2",
  link: "m9 15 6-6m-4-2 2.6-2.6a4.3 4.3 0 0 1 6 6L17 13m-4 4-2.6 2.6a4.3 4.3 0 0 1-6-6L7 11",
  close: "M6 6l12 12M18 6 6 18",
  check: "m4.5 12 5 5 10-10",
  file: "M14 3H5v18h14V8l-5-5Zm0 0v5h5M9 12h6m-6 4h5",
  copy: "M8 8h12v13H8zM4 16H3V3h12v1",
  download: "M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4",
} as const;

/** Provide a consistent stroke and alignment for labeled workspace controls. */
export function Icon({ name, size = 18 }: { name: keyof typeof paths; size?: number }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
    <path d={paths[name]} />
  </svg>;
}
