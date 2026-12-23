import { KeyWorkspace } from "../../../components/settings/KeyWorkspace";

/** Deep-link only to a view, never to a credential or a person. */
export default async function KeysPage({ searchParams }: {
  searchParams: Promise<{view?: string | string[]; app?: string | string[]}>;
}) {
  const {view, app} = await searchParams;
  const selected = typeof app === "string" && /^[a-z][a-z0-9_]{0,63}$/.test(app) ? app : "";
  return <KeyWorkspace applications={view === "apps"} requestedApp={selected} />;
}
