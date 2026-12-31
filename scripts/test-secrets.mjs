// The database's secret key can't reach the website. Run: npm run test:secrets
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { build, resolveConfig } from "vite";
import { checkFiles, findSecret } from "./check-secrets.mjs";

// Made up, and put together here so that no scanner takes them for real.
const FAKE = ["sb", "secret", "madeUpForThisTest_123456"].join("_");
const part = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
const jwt = (role) => `${part({ alg: "HS256" })}.${part({ iss: "supabase", role })}.c2lnbmF0dXJl`;

async function withEnv(values, run) {
  const before = { ...process.env };
  Object.assign(process.env, values);
  try {
    return await run();
  } finally {
    for (const name of Object.keys(values)) {
      if (name in before) process.env[name] = before[name];
      else delete process.env[name];
    }
  }
}

const settings = { configLoader: "runner", logLevel: "silent" };

test("both kinds of secret key are recognised, public keys are not", () => {
  assert.ok(findSecret(`x="${FAKE}"`, ""));
  assert.ok(findSecret(`x="${jwt("service_role")}"`, ""));
  assert.ok(findSecret("abc my-own-value def", "my-own-value"));
  assert.equal(findSecret(`sb_publishable_abcdefghijk ${jwt("anon")} sb_secret_…`, ""), null);
});

test("a build stops if any VITE_ variable holds the key, and doesn't print it", async () => {
  for (const [name, value, extra] of [
    ["VITE_SUPABASE_PUBLISHABLE_KEY", FAKE],
    ["VITE_SUPABASE_SECRET_KEY", FAKE],
    ["VITE_ANYTHING", `Bearer ${jwt("service_role")}`],
    ["VITE_OTHER", "key-in-a-new-format", { SUPABASE_SECRET_KEY: "key-in-a-new-format" }],
  ]) {
    await withEnv({ [name]: value, ...extra }, () =>
      assert.rejects(resolveConfig(settings, "build"), (error) => error.message.includes(name) && !error.message.includes(value)),
    );
  }
});

test("a build stops if someone exposes every variable to the site", async () => {
  await withEnv({ SUPABASE_SECRET_KEY: FAKE }, () =>
    assert.rejects(resolveConfig({ ...settings, envPrefix: "SUPABASE_" }, "build"), /SUPABASE_SECRET_KEY contains/),
  );
});

test("with the key set the way Vercel sets it, the finished site doesn't contain it or its name", async () => {
  const outDir = await fs.mkdtemp(path.join(os.tmpdir(), "fursati-secrets-"));
  try {
    await withEnv({ SUPABASE_SECRET_KEY: FAKE }, async () => {
      await build({ ...settings, build: { outDir, emptyOutDir: true, sourcemap: true } });
      const { count, problems } = await checkFiles(outDir);
      assert.deepEqual(problems, []);
      assert.ok(count > 20, `only ${count} files`);
      for (const file of await fs.readdir(path.join(outDir, "assets"))) {
        const text = await fs.readFile(path.join(outDir, "assets", file), "latin1");
        assert.ok(!text.includes("SUPABASE_SECRET_KEY"), file);
      }
      // A key pasted into any file of the site is found, whatever its type.
      await fs.mkdir(path.join(outDir, "deep/er"), { recursive: true });
      await fs.writeFile(path.join(outDir, "deep/er/x.bin"), Buffer.concat([Buffer.from([0, 255, 128]), Buffer.from(FAKE)]));
      assert.equal((await checkFiles(outDir)).problems.length, 1);
    });
  } finally {
    await fs.rm(outDir, { recursive: true, force: true });
  }
});

test("the site's code never mentions the key or loads server code", async () => {
  for (const entry of await fs.readdir("src", { recursive: true, withFileTypes: true })) {
    if (!entry.isFile() || !/\.(m?js|jsx|tsx?|html|css|json)$/.test(entry.name)) continue;
    const file = path.join(entry.parentPath, entry.name);
    const text = await fs.readFile(file, "utf8");
    assert.ok(!/SECRET_KEY|process\.env|service_role/.test(text), file);
    assert.ok(!/(from|import)\s*\(?["'][./]*\/(api|agent)\//.test(text), file);
  }
});
