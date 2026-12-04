import Shell from "./components/Shell.tsx";
import type { ApiClient } from "./api/client.ts";

export default function App({ client }: { client?: ApiClient }) {
  return <Shell {...(client ? { client } : {})} />;
}
