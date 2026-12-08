#!/usr/bin/env node
// Key features check (docs/frontend/KEY_FEATURES.md).
//
// Every feature line is a bullet ("- ") that ends with either
//   `frontend/path/to/file.test.tsx` › "exact test name"
// or the words "no test yet".
//
// Fails when a listed test file is missing, when the test name is not in that file,
// when a listed test does not pass, or when a feature line can't be read.
// "no test yet" lines print a warning and do not fail.
//
// Run from the repository root or from frontend/: node frontend/scripts/check-key-features.mjs

import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontendDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = resolve(frontendDir, "..");
const listPath = join(repoRoot, "docs/frontend/KEY_FEATURES.md");

const TEST_REF = /`(frontend\/[^`]+\.test\.tsx?)`\s*›\s*"([^"]+)"\s*$/;
const NO_TEST = /no test yet\s*$/i;

const errors = [];
const warnings = [];
const refs = [];

if (!existsSync(listPath)) {
  console.error(`::error::${relative(repoRoot, listPath)} not found`);
  process.exit(1);
}

readFileSync(listPath, "utf8")
  .split("\n")
  .forEach((line, index) => {
    if (!line.startsWith("- ")) return;
    const where = `KEY_FEATURES.md:${index + 1}`;
    const ref = TEST_REF.exec(line);
    if (ref) {
      refs.push({ where, file: ref[1], name: ref[2] });
    } else if (NO_TEST.test(line)) {
      warnings.push(`${where}: no test yet: ${line.slice(2).replace(NO_TEST, "").replace(/[\s—-]+$/, "")}`);
    } else {
      errors.push(`${where}: line not understood (needs a test reference or "no test yet"): ${line}`);
    }
  });

for (const ref of refs) {
  const path = join(repoRoot, ref.file);
  if (!existsSync(path)) {
    errors.push(`${ref.where}: test file not found: ${ref.file}`);
    ref.missing = true;
    continue;
  }
  const source = readFileSync(path, "utf8");
  const quoted = [`"${ref.name}"`, `'${ref.name}'`, `\`${ref.name}\``];
  if (!quoted.some((q) => source.includes(q))) {
    errors.push(`${ref.where}: test name not found in ${ref.file}: "${ref.name}"`);
    ref.missing = true;
  }
}

const toRun = [...new Set(refs.filter((r) => !r.missing).map((r) => r.file))];
if (toRun.length > 0) {
  const out = join(mkdtempSync(join(tmpdir(), "key-features-")), "results.json");
  const files = toRun.map((f) => relative(frontendDir, join(repoRoot, f)));
  try {
    execFileSync("npx", ["vitest", "run", ...files, "--reporter=json", `--outputFile=${out}`], {
      cwd: frontendDir,
      stdio: ["ignore", "ignore", "inherit"],
    });
  } catch {
    // A failing test exits non-zero; the results file says which.
  }
  const results = existsSync(out) ? JSON.parse(readFileSync(out, "utf8")) : { testResults: [] };
  for (const ref of refs.filter((r) => !r.missing)) {
    const abs = join(repoRoot, ref.file);
    const file = results.testResults.find((t) => resolve(t.name) === abs);
    const matches = (file?.assertionResults ?? []).filter((a) => a.title === ref.name);
    if (matches.length === 0) errors.push(`${ref.where}: test did not run: ${ref.file} › "${ref.name}"`);
    else if (!matches.every((a) => a.status === "passed"))
      errors.push(`${ref.where}: test did not pass (${matches.map((a) => a.status).join(", ")}): ${ref.file} › "${ref.name}"`);
    else console.log(`ok   ${ref.file} › "${ref.name}"`);
  }
}

for (const w of warnings) console.log(`::warning::${w}`);
for (const e of errors) console.log(`::error::${e}`);
console.log(
  `\nKey features: ${refs.length + warnings.length} listed, ${refs.length} with a test, ${warnings.length} with no test yet, ${errors.length} error(s).`
);
process.exit(errors.length > 0 ? 1 : 0);
