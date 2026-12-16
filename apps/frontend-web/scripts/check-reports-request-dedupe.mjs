import { rmSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";

const tscBin = createRequire(import.meta.url).resolve("typescript/bin/tsc");
const outDir = join(tmpdir(), "finance-agent-reports-request-dedupe-test");
rmSync(outDir, { recursive: true, force: true });

const compile = spawnSync(
  "node",
  [
    tscBin,
    "--target",
    "ES2022",
    "--module",
    "NodeNext",
    "--moduleResolution",
    "NodeNext",
    "--rootDir",
    "src",
    "--outDir",
    outDir,
    "--noEmit",
    "false",
    "--skipLibCheck",
    "src/adapters/inFlightRequest.ts",
    "src/adapters/inFlightRequest.test.ts",
  ],
  { stdio: "inherit" },
);

if (compile.status !== 0) {
  process.exit(compile.status ?? 1);
}

const run = spawnSync(
  "node",
  [join(outDir, "adapters/inFlightRequest.test.js")],
  { stdio: "inherit" },
);

process.exit(run.status ?? 1);
