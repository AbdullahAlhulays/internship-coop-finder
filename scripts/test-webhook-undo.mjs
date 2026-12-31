// The Undo button's side of the webhook. Run: npm run test:webhook
import assert from "node:assert/strict";
import test from "node:test";
import { buildReopenPayload, isHandledAction, parseCallbackData, REOPEN_ACTION } from "../api/webhook-logic.ts";

test("an Undo tap becomes its own GitHub event with the short id", () => {
  const { action, candidateId } = parseCallbackData("reopen:0123456789ab");
  assert.equal(action, REOPEN_ACTION);
  assert.deepEqual(buildReopenPayload(candidateId), {
    event_type: "telegram-undo-close",
    client_payload: { listing_id: "0123456789ab" },
  });
});

test("Undo never goes through the Approve/Reject path", () => {
  assert.equal(isHandledAction(REOPEN_ACTION), false);
});

test("a malformed id is refused", () => {
  for (const id of ["", "0123", "0123456789AB", "https://example.com", "0123456789ab;x"]) {
    assert.equal(buildReopenPayload(id), null);
  }
});
