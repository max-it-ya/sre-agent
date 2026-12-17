import assert from "node:assert/strict";
import test from "node:test";
import { isLanding, legacyTarget, sessionTarget } from "../src/navigation.ts";

const url = path => new URL(path, "https://example.test");

test("Разделы главной доступны гостям и пользователям с сессией", () => {
  for (const path of ["/", "/#top", "/#demo", "/#workflow", "/#features", "/#start"]) {
    assert.ok(isLanding(url(path)));
    assert.equal(sessionTarget(url(path), false), undefined);
    assert.equal(sessionTarget(url(path), true), undefined);
  }
});

test("Вход в чат и выход из него", () => {
  assert.equal(legacyTarget(url("/auth/")), "/auth");
  assert.equal(sessionTarget(url("/#/"), false), "/auth");
  assert.equal(sessionTarget(url("/auth"), false), "/auth");
  assert.equal(sessionTarget(url("/auth"), true), "/#/");
});

for (const path of ["/#/incidents?incident=example", "/#/?conversation=123&audit=1", "/#/doc", "/#/requests"]) {
  test(`Вход сохраняет назначение ${path}`, () => {
    assert.equal(isLanding(url(path)), false);
    const login = sessionTarget(url(path), false);
    assert.equal(login, "/auth" + url(path).hash);
    assert.equal(sessionTarget(url(login), true), path);
    assert.equal(sessionTarget(url(path), true), path);
  });
}

test("Старые адреса открывают разделы рабочего клиента", () => {
  assert.equal(legacyTarget(url("/doc/")), "/#/doc");
  assert.equal(legacyTarget(url("/spend")), "/#/costs");
  assert.equal(legacyTarget(url("/incidents?incident=abc")), "/#/incidents?incident=abc");
  assert.equal(legacyTarget(url("/")), undefined);
});

test("Одноразовый фрагмент CLI доступен при входе и убирается после него", () => {
  const cli = url("/#/cli-login?token=example");
  assert.equal(sessionTarget(cli, false), "/auth" + cli.hash);
  assert.equal(sessionTarget(cli, true), "/#/");
});

test("После входа перенаправление возможно только внутри приложения", () => {
  assert.equal(sessionTarget(url("/auth?next=https://other.test"), true), "/#/");
  assert.equal(url(sessionTarget(url("/auth#//other.test"), true)).origin, url("/").origin);
});
