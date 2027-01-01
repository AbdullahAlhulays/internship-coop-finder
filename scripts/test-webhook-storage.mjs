// The webhook's reads and writes in both storage modes, through the real
// handler with a fake GitHub, Telegram and Supabase. When SUPABASE_URL points
// to a local stack, that real database is used instead of the fake one.
// Run: npm run test:webhook
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test, { after, beforeEach } from "node:test";
import { pathToFileURL } from "node:url";
import { build } from "esbuild";

const realFetch = globalThis.fetch;
const LOCAL = /^http:\/\/(127\.0\.0\.1|localhost):/.test(process.env.SUPABASE_URL ?? "");
const URL_ = LOCAL ? process.env.SUPABASE_URL : "https://db.test";
const KEY = LOCAL ? process.env.SUPABASE_SECRET_KEY : "sb_secret_test";
Object.assign(process.env, {
  TELEGRAM_WEBHOOK_SECRET: "s", TELEGRAM_BOT_TOKEN: "t", TELEGRAM_CHAT_ID: "7",
  GITHUB_REPO: "o/r", GITHUB_DISPATCH_TOKEN: "g", SUPABASE_SECRET_KEY: KEY,
});

const dir = await mkdtemp(join(tmpdir(), "webhook-"));
await build({ entryPoints: ["api/telegram-webhook.ts"], bundle: true, format: "esm", outfile: join(dir, "hook.mjs"), logLevel: "error" });
const handler = (await import(pathToFileURL(join(dir, "hook.mjs")).href)).default;
after(() => rm(dir, { recursive: true, force: true }));

const card = (company) => ({
  extracted: { company, link: "https://example.com", deadline: "2027-01-01", description: { en: "x" } },
  post: {}, decision: { action: "add", reason: "", changes: {} }, delivery: { status: "sent", telegram_message_id: 5 },
});
let github, database, telegram, events, beforeWrite;

const direct = (path, init = {}) =>
  realFetch(`${URL_}/rest/v1/${path}`, { ...init, headers: { apikey: KEY, "Content-Type": "application/json", Prefer: "return=minimal" } });

async function setCards(cards, writer) {
  database = { writer, cards: Object.fromEntries(Object.entries(cards).map(([id, record]) => [id, { record, version: 1 }])) };
  if (!LOCAL) return;
  assert.ok((await direct("pending_cards?id=not.is.null", { method: "DELETE" })).ok);
  assert.ok((await direct("pending_cards", { method: "POST", body: JSON.stringify(Object.entries(cards).map(([id, record]) => ({ id, record }))) })).ok);
  assert.ok((await direct("bot_settings?id=is.true", { method: "PATCH", body: JSON.stringify({ writer }) })).ok);
}

async function getCards() {
  if (!LOCAL) return Object.fromEntries(Object.entries(database.cards).map(([id, row]) => [id, row.record]));
  const rows = await (await direct("pending_cards?select=id,record")).json();
  return Object.fromEntries(rows.map((row) => [row.id, row.record]));
}

async function supabase(path, init) {
  assert.equal(init.headers.apikey, KEY);
  if (path.startsWith("rpc/bot_apply")) {
    const action = beforeWrite;
    beforeWrite = undefined;
    await action?.();
  }
  if (LOCAL) return realFetch(`${URL_}/rest/v1/${path}`, init);
  if (path.startsWith("pending_cards?")) {
    return Response.json(Object.entries(database.cards).map(([id, row]) => ({ id, ...row })));
  }
  const { pending } = JSON.parse(init.body).changes;
  const stale = Object.entries(pending).some(([id, change]) => (database.cards[id]?.version ?? null) !== change.version);
  if (stale || database.writer !== "supabase") return Response.json({ message: "conflict" }, { status: 409 });
  for (const [id, { record, version }] of Object.entries(pending)) {
    if (record === null) delete database.cards[id];
    else database.cards[id] = { record, version: (version ?? 0) + 1 };
  }
  return Response.json({ saved: true });
}

globalThis.fetch = async (url, init = {}) => {
  url = String(url);
  if (url.startsWith("https://api.telegram.org")) {
    telegram.push(JSON.parse(init.body));
    return Response.json({ ok: true, result: { message_id: 5 } });
  }
  if (url.startsWith(`${URL_}/rest/v1/`)) return supabase(url.slice(`${URL_}/rest/v1/`.length), init);
  assert.ok(url.startsWith("https://api.github.com/repos/o/r/"), `unexpected request to ${url}`);
  if (url.endsWith("/dispatches")) {
    events.push(JSON.parse(init.body));
    return new Response(null, { status: 204 });
  }
  const path = url.split("/contents/")[1];
  if (init.method === "PUT") {
    const action = beforeWrite;
    beforeWrite = undefined;
    await action?.();
    const body = JSON.parse(init.body);
    if (body.sha !== github[path].sha) return new Response("stale", { status: 409 });
    github[path] = { text: Buffer.from(body.content, "base64").toString("utf8"), sha: `${body.sha}+` };
    github.commits += 1;
    return Response.json({});
  }
  return Response.json({ content: Buffer.from(github[path].text).toString("base64"), sha: github[path].sha });
};

async function use(storage, cards = { "CH:1": card("One | واحد"), "CH:2": card("Two") }) {
  github = {
    commits: 0,
    "state/pending.json": { text: JSON.stringify(cards), sha: "a" },
    "state/storage.json": { text: JSON.stringify({ storage, supabase_url: URL_ }), sha: "s" },
  };
  await setCards(storage === "supabase" ? cards : { "OLD:1": card("Old") }, storage);
}
const githubCards = () => JSON.parse(github["state/pending.json"].text);
const send = (update) => handler(new Request("http://x", {
  method: "POST", headers: { "x-telegram-bot-api-secret-token": "s" }, body: JSON.stringify(update),
}));
const tap = (data) => send({ callback_query: { id: "1", data, message: { message_id: 5, chat: { id: 7 } } } });
const say = (text, message_id = 50) => send({ message: { message_id, text, chat: { id: 7 } } });

beforeEach(() => { telegram = []; events = []; beforeWrite = undefined; });

for (const storage of ["github", "supabase"]) {
  const here = async () => (storage === "github" ? githubCards() : getCards());

  test(`${storage}: a new deadline changes that card only, and only there`, async () => {
    await use(storage);
    const other = storage === "github" ? await getCards() : githubCards();
    await tap("calpick:2027:3:4:CH:1");
    const cards = await here();
    assert.equal(cards["CH:1"].extracted.deadline, "2027-03-04");
    assert.equal(cards["CH:1"].extracted.company, "One | واحد");
    assert.deepEqual(cards["CH:2"], card("Two"));
    assert.deepEqual(storage === "github" ? await getCards() : githubCards(), other);
    assert.equal(github.commits, storage === "github" ? 1 : 0);
    assert.ok(telegram.some((message) => message.text === "Deadline set: 2027-03-04"));
  });

  test(`${storage}: editing a field by reply`, async () => {
    await use(storage);
    await tap("editfield:location:CH:2");
    assert.equal((await here())["CH:2"].awaiting_edit.field, "location");
    await say("Jeddah, Saudi Arabia");
    const edited = (await here())["CH:2"];
    assert.equal(edited.extracted.location, "Jeddah, Saudi Arabia");
    assert.equal(edited.awaiting_edit, undefined);
  });

  test(`${storage}: fields are turned on and off with buttons`, async () => {
    await use(storage, { "cooptraning_inksa:123456": card("One"), "CH:2": card("Two") });
    const id = "cooptraning_inksa:123456";
    const labels = () => telegram.at(-1).reply_markup.inline_keyboard.flat().map((button) => button.text);
    await tap(`editfield:fields:${id}`);
    assert.ok(labels().includes("✅ Not specified") && labels().includes("Supply chain & logistics"));
    for (const key of ["law", "supply_chain", "tech", "law", "all"]) await tap(`fld:${key}:${id}`);
    let { extracted } = (await here())[id];
    assert.deepEqual([extracted.fields, extracted.all_majors], [["tech", "supply_chain"], true]);
    assert.match(telegram.at(-1).text, /Fields: Technology, Supply chain &amp; logistics, All majors\n/);
    assert.ok(labels().includes("✅ Technology") && labels().includes("Law") && labels().includes("✅ All majors"));
    await tap(`editcancel:${id}`);
    assert.ok(labels().includes("✅ Approve"));
    await tap(`fld:none:${id}`);
    ({ extracted } = (await here())[id]);
    assert.deepEqual([extracted.fields, extracted.all_majors], [[], false]);
    assert.match(telegram.at(-1).text, /Fields: Not specified\n/);
    await tap(`fld:cooking:${id}`);
    assert.deepEqual((await here())[id].extracted.fields, []);
    assert.deepEqual((await here())["CH:2"], card("Two"));
  });

  test(`${storage}: program is a choice, roles are a reply`, async () => {
    await use(storage);
    await tap("editset:program:tamheer:CH:1");
    assert.equal((await here())["CH:1"].extracted.program, "tamheer");
    assert.match(telegram.at(-1).text, /Program: Tamheer\n/);
    await tap("editset:program:both:CH:1");
    assert.equal((await here())["CH:1"].extracted.program, "both");
    assert.match(telegram.at(-1).text, /Program: Both \(Internship \/ CO-OP and Tamheer\)\n/);
    await tap("editset:program:coop:CH:1");
    assert.equal((await here())["CH:1"].extracted.program, "internship_coop");
    await tap("editfield:roles:CH:1");
    assert.match(telegram.at(-1).text, /commas/);
    await say("محلل بيانات،  Web  Developer, Web Developer", 60);
    assert.deepEqual((await here())["CH:1"].extracted.roles, ["محلل بيانات", "Web Developer"]);
    assert.match(telegram.at(-1).text, /محلل بيانات, Web Developer/);
    await tap("editfield:roles:CH:1");
    await say("x".repeat(81), 61);
    assert.match(telegram.at(-1).text, /up to 80 characters/);
    await say("-", 62);
    assert.deepEqual((await here())["CH:1"].extracted.roles, []);
  });

  test(`${storage}: /new, then /cancel`, async () => {
    await use(storage);
    await say("/new");
    const draft = Object.keys(await here()).find((id) => !id.startsWith("CH:"));
    assert.equal((await here())[draft].creating_step, "company");
    await say("New Company", 51);
    assert.notEqual((await here())[draft].creating_step, "company");
    await say("/cancel", 52);
    assert.deepEqual(Object.keys(await here()).sort(), ["CH:1", "CH:2"]);
  });

  // The buttons of the last message the bot sent or edited.
  const buttons = () => telegram.findLast((message) => message.reply_markup).reply_markup.inline_keyboard.flat().map((button) => button.callback_data);
  const shown = () => telegram.findLast((message) => message.reply_markup).text;
  const startDraft = async (location) => {
    await use(storage);
    await say("/new", 60);
    await say("New Company", 61);
    await say("https://example.com/apply", 62);
    const id = Object.keys(await here()).find((key) => key.startsWith("manual:"));
    if (location) await say(location, 63);
    else await tap(`newskip:${id}`);
    return { id, draft: async () => (await here())[id] };
  };
  const isCalendar = () => buttons().some((data) => data.startsWith("calpick:"));

  test(`${storage}: /new asks if there is a deadline before showing a calendar`, async () => {
    for (const location of ["Riyadh", null]) {
      const { id, draft } = await startDraft(location);
      assert.equal(shown(), "Is there a deadline?");
      assert.deepEqual(buttons(), [`newdeadline:yes:${id}`, `newdeadline:no:${id}`, `newcancel:${id}`]);
      assert.equal((await draft()).creating_step, "deadline");
    }
  });

  test(`${storage}: /new, No: no calendar, no deadline, straight to the letter`, async () => {
    const { id, draft } = await startDraft("Riyadh");
    await tap(`newdeadline:no:${id}`);
    assert.ok(!telegram.some((message) => JSON.stringify(message).includes("calpick:")));
    assert.match(shown(), /letter\?$/);
    assert.deepEqual(buttons(), [`newletter:true:${id}`, `newletter:false:${id}`, `newcancel:${id}`]);
    assert.equal((await draft()).extracted.deadline, null);
    assert.equal((await draft()).creating_step, "letter");
    await tap(`newletter:false:${id}`);
    assert.deepEqual(events.map((event) => event.client_payload), [
      { draft_id: id, company: "New Company", url: "https://example.com/apply", location: "Riyadh", deadline: "", requires_letter: "false" },
    ]);
  });

  test(`${storage}: /new, Yes: the calendar, then the letter`, async () => {
    const { id, draft } = await startDraft("Riyadh");
    await tap(`newdeadline:yes:${id}`);
    assert.equal(shown(), "Pick the deadline:");
    assert.ok(isCalendar());
    assert.equal((await draft()).creating_step, "deadline");
    await tap(`cal:2027:3:${id}`);
    assert.ok(buttons().includes(`calpick:2027:3:4:${id}`));
    await tap(`calpick:2027:3:4:${id}`);
    assert.match(shown(), /letter\?$/);
    await tap(`newletter:true:${id}`);
    assert.equal(events[0].client_payload.deadline, "2027-03-04");
    assert.equal(events[0].client_payload.requires_letter, "true");
  });

  test(`${storage}: /new, Back on the calendar returns to the question and saves nothing`, async () => {
    const { id, draft } = await startDraft("Riyadh");
    await tap(`newdeadline:yes:${id}`);
    await tap(`calback:${id}`);
    assert.equal(shown(), "Is there a deadline?");
    assert.equal((await draft()).creating_step, "deadline");
    assert.ok(!("deadline" in (await draft()).extracted));
  });

  test(`${storage}: a second tap on Yes or No never changes a saved deadline`, async () => {
    const { id, draft } = await startDraft("Riyadh");
    await tap(`calpick:2027:3:4:${id}`);
    for (const late of [`newdeadline:no:${id}`, `newdeadline:yes:${id}`, `calback:${id}`]) {
      await tap(late);
      assert.match(shown(), /letter\?$/);
      assert.equal((await draft()).extracted.deadline, "2027-03-04");
      assert.equal((await draft()).creating_step, "letter");
    }
  });

  test(`${storage}: drafts from before this change keep working`, async () => {
    const id = "manual:1700000000000";
    const old = (step, extra = {}) => ({ extracted: { company: "Old", url: "https://example.com/old", location: "", ...extra }, post: {}, decision: {}, creating_step: step });
    // Its calendar is already on the screen: every button of it still works.
    for (const [data, deadline] of [[`calpick:2027:3:4:${id}`, "2027-03-04"], [`calnone:${id}`, null]]) {
      await use(storage, { [id]: old("deadline") });
      await tap(data);
      assert.equal((await here())[id].extracted.deadline, deadline);
      assert.match(shown(), /letter\?$/);
    }
    // Asked again with /new, it gets the new question.
    await use(storage, { [id]: old("deadline") });
    await say("/new", 70);
    assert.equal(shown(), "Is there a deadline?");
    await say("tomorrow", 71);
    assert.match(telegram.at(-1).text, /use the buttons/);
    // At the letter it finishes as before, and at the location it goes on.
    await use(storage, { [id]: old("letter", { deadline: "2027-03-04" }) });
    await tap(`newletter:true:${id}`);
    assert.equal(events.at(-1).client_payload.deadline, "2027-03-04");
    await use(storage, { [id]: old("location") });
    await say("Jeddah", 72);
    assert.equal(shown(), "Is there a deadline?");
  });

  test(`${storage}: a button of a cancelled draft changes nothing`, async () => {
    const { id } = await startDraft("Riyadh");
    await tap(`newcancel:${id}`);
    const before = await here();
    await tap(`newdeadline:no:${id}`);
    assert.match(telegram.at(-1).text, /no longer being created/);
    assert.deepEqual(await here(), before);
  });

  test(`${storage}: "Change deadline" on a review card still opens the calendar at once`, async () => {
    await use(storage);
    await tap("deadline:CH:1");
    assert.ok(isCalendar());
    await tap("calback:CH:1");
    assert.deepEqual(buttons().slice(0, 3), ["approve:CH:1", "reject:CH:1", "deadline:CH:1"]);
    assert.equal((await here())["CH:1"].extracted.deadline, "2027-01-01");
  });

  test(`${storage}: Approve and Undo still go to GitHub Actions`, async () => {
    await use(storage);
    await tap("approve:CH:1");
    await tap("reopen:0123456789ab");
    assert.deepEqual(events.map((event) => event.event_type), ["telegram-decision", "telegram-undo-close"]);
  });

  test(`${storage}: an edit made at the same moment is kept`, async () => {
    await use(storage);
    beforeWrite = async () => {
      const changed = { ...card("One | واحد"), extracted: { ...card("One | واحد").extracted, location: "Abha" } };
      if (storage === "github") github["state/pending.json"] = { text: JSON.stringify({ "CH:1": changed }), sha: "b" };
      else if (LOCAL) await direct("pending_cards?id=eq.CH:1", { method: "PATCH", body: JSON.stringify({ record: changed }) });
      else database.cards["CH:1"] = { record: changed, version: 2 };
    };
    await tap("calpick:2027:3:4:CH:1");
    const { extracted } = (await here())["CH:1"];
    assert.deepEqual([extracted.location, extracted.deadline], ["Abha", "2027-03-04"]);
  });
}

test("the bot, the site and the scanner show the same fields and the same card", async () => {
  await build({ entryPoints: ["api/webhook-logic.ts"], bundle: true, format: "esm", outfile: join(dir, "logic.mjs"), logLevel: "error" });
  const logic = await import(pathToFileURL(join(dir, "logic.mjs")).href);
  const fields = JSON.parse(await readFile("src/data/fields.json", "utf8"));
  assert.deepEqual(Object.entries(logic.FIELD_NAMES), Object.entries(fields).map(([key, name]) => [key, name.en]));
  const longest = `cooptraning_inksa:${"9".repeat(10)}`;
  logic.buildFieldsKeyboard({}, longest); // throws when a button is over Telegram's 64 bytes
  logic.buildFieldChoiceKeyboard(longest);
  logic.buildConstrainedChoiceKeyboard("program", longest);
  const extracted = {
    is_opportunity: true, reason_excluded: null, type: "tamheer", company: "A & B", title: null, url: "https://a.example/1",
    contact: null, requires_letter: false, deadline: null, deadline_raw: null, location: "Riyadh", confidence: 1,
    program: "tamheer", fields: ["law", "supply_chain"], roles: ["محلل", "<Lead>"], all_majors: true,
  };
  for (const card of [extracted, { ...extracted, program: "both" }, { ...extracted, program: "internship_coop", fields: [], roles: [], all_majors: false }]) {
    const python = spawnSync("python", ["-X", "utf8", "-c",
      "import json,sys; sys.path.insert(0,'agent'); from extract import Extracted; from notify import format_card_message; print(format_card_message(Extracted(**json.load(sys.stdin))), end='')"],
    { input: JSON.stringify(card), encoding: "utf8" });
    assert.equal(python.status, 0, python.stderr);
    assert.equal(logic.formatPendingCardMessage(card), python.stdout.replaceAll("\r", ""));
  }
});

test("a tap in the middle of the switch lands in Supabase, not in the old file", async () => {
  await use("github");
  const cards = githubCards();
  beforeWrite = async () => {
    await setCards(cards, "supabase");
    github["state/storage.json"].text = JSON.stringify({ storage: "supabase", supabase_url: URL_ });
    github["state/pending.json"] = { text: `${JSON.stringify(cards)}\n\n`, sha: "after-switch" };
  };
  await tap("calpick:2027:3:4:CH:1");
  assert.equal(github.commits, 0);
  assert.equal((await getCards())["CH:1"].extracted.deadline, "2027-03-04");
});

test("a tap in the middle of switching back lands in the GitHub file", async () => {
  await use("supabase");
  beforeWrite = async () => {
    await setCards(await getCards(), "switching_back");
    github["state/storage.json"].text = JSON.stringify({ storage: "github", supabase_url: URL_ });
  };
  await tap("calpick:2027:3:4:CH:1");
  assert.equal(githubCards()["CH:1"].extracted.deadline, "2027-03-04");
  assert.equal((await getCards())["CH:1"].extracted.deadline, "2027-01-01");
});

test("without the key the owner is told, and nothing falls back to the old file", async () => {
  await use("supabase");
  delete process.env.SUPABASE_SECRET_KEY;
  try {
    await tap("calpick:2027:3:4:CH:1");
  } finally {
    process.env.SUPABASE_SECRET_KEY = KEY;
  }
  assert.equal(github.commits, 0);
  assert.match(telegram.at(-1).text, /^Couldn't|failed|went wrong|try again/i);
});
