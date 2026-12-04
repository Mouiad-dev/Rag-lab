// Regenerate the API types into a temp file and compare bytes (line endings normalized).
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const committed = join(root, "src", "api", "schema.d.ts");
const cli = join(root, "node_modules", "openapi-typescript", "bin", "cli.js");
const spec = join(root, "..", "api", "openapi.json");

const norm = (buf) => buf.toString("utf8").replace(/\r\n/g, "\n");
const stale = "FAIL: src/api/schema.d.ts is stale; run npm run gen:api";

const tmp = mkdtempSync(join(tmpdir(), "ragf-api-"));
try {
  const out = join(tmp, "schema.d.ts");
  execFileSync(process.execPath, [cli, spec, "-o", out], { stdio: "pipe" });
  let current;
  try {
    current = readFileSync(committed);
  } catch {
    console.error(stale);
    process.exit(1);
  }
  if (norm(current) !== norm(readFileSync(out))) {
    console.error(stale);
    process.exit(1);
  }
  console.log("OK: src/api/schema.d.ts matches apps/api/openapi.json");
} catch (err) {
  console.error(`FAIL: could not generate API types (${err instanceof Error ? err.message : err})`);
  process.exit(1);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
