// Stops a build that would publish the database's secret key.
//
// The key belongs in GitHub's Actions secrets and in Vercel as
// SUPABASE_SECRET_KEY, where only the server sees it. It can still reach
// visitors by mistake: in a VITE_ variable, or pasted into a file the site
// is built from. vite.config.js checks the variables before building, and
// this script checks every finished file after it.
import fs from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const JWT = /eyJ[\w-]+\.(eyJ[\w-]+)\.[\w-]+/g;

/** What kind of secret is in the text, or null. Never returns the secret. */
export function findSecret(text, key = process.env.SUPABASE_SECRET_KEY?.trim()) {
  if (key && text.includes(key)) return "the value of SUPABASE_SECRET_KEY";
  if (/sb_secret_[\w-]{8,}/.test(text)) return "a Supabase secret key";
  for (const [, payload] of text.matchAll(JWT)) {
    if (/"role"\s*:\s*"service_role"/.test(Buffer.from(payload, "base64url").toString())) {
      return "a Supabase service_role key";
    }
  }
  return null;
}

/** Vite plugin: checks every variable the site's code could read. */
export function refuseSecretsInSite() {
  return {
    name: "refuse-secrets-in-site",
    configResolved({ env }) {
      for (const [name, value] of Object.entries(env)) {
        const found = findSecret(String(value));
        if (found) throw new Error(`${name} contains ${found}. Everyone who opens the site could read it. Remove this variable.`);
      }
    },
  };
}

export async function checkFiles(...roots) {
  const problems = [];
  let count = 0;
  for (const root of roots) {
    const isFolder = (await fs.stat(root)).isDirectory();
    const files = isFolder
      ? (await fs.readdir(root, { recursive: true, withFileTypes: true })).filter((e) => e.isFile()).map((e) => path.join(e.parentPath, e.name))
      : [root];
    for (const file of files) {
      count += 1;
      const found = findSecret(await fs.readFile(file, "latin1"));
      if (found) problems.push(`${file} contains ${found}`);
    }
  }
  if (!count) problems.push("there are no files to check");
  return { count, problems };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const { count, problems } = await checkFiles("dist", "state/storage.json");
  if (problems.length) {
    console.error(`Do not publish this build:\n  ${problems.join("\n  ")}`);
    process.exit(1);
  }
  console.log(`No secret key in the ${count} files of the site.`);
}
