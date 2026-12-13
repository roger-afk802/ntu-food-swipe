// Run the SQL suites against a temporary in-process PostgreSQL instance.
import { readFileSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";

const [packageEntry, legacyPath] = process.argv.slice(2);
if (!packageEntry) {
  console.error("Usage: node supabase/tests/run_pglite.mjs /path/to/pglite/dist/index.cjs [legacy.sql]");
  process.exit(2);
}
const { PGlite } = createRequire(import.meta.url)(resolve(packageEntry));
const migrations = readdirSync(new URL("../migrations/", import.meta.url))
  .filter((file) => file.endsWith(".sql"))
  .sort();

async function runFile(database, file) {
  const sql = readFileSync(new URL(file, import.meta.url), "utf8");
  try {
    await database.exec(sql);
  } catch (error) {
    throw new Error(`${file}: ${error.code ?? ""} ${error.message}\n${error.where ?? ""}`, { cause: error });
  }
  console.log(`  ${file} passed`);
}

for (const legacy of legacyPath ? [false, true] : [false]) {
  const database = new PGlite();
  try {
    const { rows } = await database.query("select current_setting('server_version') as version");
    console.log(`${legacy ? "Legacy upgrade" : "Fresh install"}, PostgreSQL ${rows[0].version}`);
    await runFile(database, "auth_stub.sql");
    if (legacy) {
      const original = readFileSync(legacyPath, "utf8");
      // This legacy extension is unavailable in the WASM package.
      // The only function it needs here, gen_random_uuid(), is already in PostgreSQL core.
      await database.exec(original.replace(/^create extension if not exists pgcrypto;$/m, ""));
      await runFile(database, "legacy_before.sql");
    }
    for (const migration of migrations) {
      if (legacy && migration === "202612070002_foodie_bootstrap.sql") continue;
      await runFile(database, `../migrations/${migration}`);
    }
    if (legacy) await runFile(database, "legacy_after.sql");
    await runFile(database, "contract.sql");
    await runFile(database, "repository_contract.sql");
  } finally {
    await database.close();
  }
}
