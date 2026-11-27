// Start the production server from the standalone build (works on Windows, macOS and Linux).
// Next.js does not copy static assets into the standalone folder, so do it here first.
import { cpSync, existsSync } from "node:fs";
import { join } from "node:path";

const root = process.cwd();
const standalone = join(root, ".next", "standalone");
if (!existsSync(join(standalone, "server.js"))) {
  console.error("No standalone build found. Run `npm run build` first.");
  process.exit(1);
}
cpSync(join(root, ".next", "static"), join(standalone, ".next", "static"), { recursive: true });
if (existsSync(join(root, "public"))) cpSync(join(root, "public"), join(standalone, "public"), { recursive: true });

process.env.HOSTNAME ??= "0.0.0.0";
await import(join(standalone, "server.js"));
