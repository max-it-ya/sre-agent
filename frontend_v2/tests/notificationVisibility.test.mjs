import assert from "node:assert/strict";
import test from "node:test";
import { getRequestStripClassName } from "../src/notificationVisibility.js";

test("renders the opaque top-layer variant on the mobile chat route", () => {
  assert.match(getRequestStripClassName(true, true, "/"), /chat-notify-strip/);
  assert.match(getRequestStripClassName(true, true, "/?incident=123"), /chat-notify-strip/);
});

test("uses the regular strip on other routes and desktop chat", () => {
  assert.equal(getRequestStripClassName(true, true, "/settings"), "pending-strip notify-strip");
  assert.equal(getRequestStripClassName(true, false, "/"), "pending-strip notify-strip");
});

test("does not render the strip when there is nothing to show", () => {
  assert.equal(getRequestStripClassName(false, true, "/"), null);
});
