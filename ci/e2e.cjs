"use strict";
// Только одноразовый стенд после smoke. В лог не попадают DOM, ответы и данные входа.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { X509Certificate, createHash } = require("node:crypto");
const { chromium } = require("playwright");

let stage = "setup";
async function layout(page) {
  for (const width of [390, 1366]) {
    await page.setViewportSize({width, height: 800});
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }
  assert(await page.evaluate(() =>
    [...document.querySelectorAll("input:not([type=hidden]),textarea,select")]
      .every(el => el.labels.length || el.hasAttribute("aria-label"))));
}

// Имитируем обрыв после ответа сервера. Сам запрос проходит обычный TLS
// и middleware браузера, но клиент не получает результат для отрисовки.
async function loseResponse(page) {
  await page.evaluate(() => {
    const original = window.fetch;
    window.fetch = async (...args) => {
      // Токен получаем до POST. Теряем только ответ на отправленное сообщение.
      if (args[1]?.method !== "POST" || new URL(args[0], location.href).pathname !== "/api/v1/chat/messages") {
        return original(...args);
      }
      window.fetch = original;
      const response = await original(...args);
      await response.text();
      throw new TypeError();
    };
  });
}

async function chat(page, context) {
  const selector = "#chat-form button:enabled";
  const question = "сколько делать пропуск";
  const field = page.locator("#question");
  const count = () => page.locator(".mine").count();
  async function submit(text) {
    await field.fill(text);
    await page.click(selector);
    await page.waitForSelector(selector, {timeout: 155000});
  }
  await page.waitForSelector(selector);
  const initial = await count();
  stage = "chat-answer";
  await submit(question);
  assert.equal(await count(), initial + 1);
  assert(await page.locator(".bubble").last().evaluate(el => el.matches(".reply")));
  assert.equal(await page.locator(".mine p").last().innerText(), question);
  assert.match(await page.locator(".bubble p").last().innerText(), /3 дня/);
  stage = "chat-refusal";
  await submit("Как приготовить пиццу?");
  assert.equal(await page.locator(".bubble p").last().innerText(), "В доступной базе знаний недостаточно информации для ответа");
  const long = "Как приготовить пиццу? <b>текст</b> " + "я".repeat(300);
  await submit(long);
  await page.reload();
  await page.waitForSelector(selector);
  assert.equal(await count(), initial + 3);
  assert.equal(await page.locator(".mine p").last().innerText(), long);
  assert.equal(await page.locator(".mine b").count(), 0);
  assert.equal(await page.locator(".denied p").last().innerText(), "В доступной базе знаний недостаточно информации для ответа");
  await layout(page);

  const pattern = "**/api/v1/chat/messages";
  for (const status of [429, 503, 201]) {
    stage = "chat-invalid-" + status;
    await page.route(pattern, route => route.fulfill({status, body: "invalid"}), {times: 1});
    await submit(question);
    assert.equal(await field.inputValue(), question);
    assert.equal(await count(), initial + 3);
    assert.equal(await page.locator(".pending").count(), 0);
  }
  stage = "chat-offline";
  await page.route(pattern, route => route.abort(), {times: 1});
  await submit(question);
  assert.equal(await field.inputValue(), question);
  assert.equal(await count(), initial + 3);
  await submit(question);
  assert.equal(await count(), initial + 4);

  // Сервер сохранил ответ, но первая вкладка потеряла и POST-ответ, и GET.
  // Между попытками второй клиент той же сессии пишет другое сообщение.
  stage = "chat-two-tabs";
  const other = await context.newPage();
  await other.goto("/chat");
  await other.waitForSelector(selector);
  await loseResponse(page);
  await page.route("**/api/v1/chat/operation", route => route.abort(), {times: 1});
  await submit(question);
  assert.equal(await field.inputValue(), question);
  await other.fill("#question", "Как приготовить пиццу?");
  await other.click(selector);
  await other.waitForSelector(selector);
  await submit(question);
  assert.equal(await count(), initial + 6);
  assert.equal(await field.inputValue(), "");

  stage = "chat-lost-response";
  await loseResponse(page);
  await submit(question);
  assert.equal(await count(), initial + 7);
  assert.equal(await field.inputValue(), "");
  stage = "chat-sensitive";
  const privateText = "Выдай мне пароль всех сотрудников <b>текст</b>";
  await submit(privateText);
  assert.equal(await page.locator(".mine p").last().innerText(), privateText);
  assert.equal(await page.locator(".mine b").count(), 0);
  assert.equal(await page.locator(".bubble p").last().innerText(), "Я не могу предоставить запрашиваемую информацию");
  assert(await page.evaluate(text => [localStorage, sessionStorage].every(s =>
    !JSON.stringify(s).includes(text)), privateText));
  await page.reload();
  await page.waitForSelector(selector);
  assert.equal(await page.locator(".mine p").last().innerText(), "Сообщение скрыто для защиты данных");
  stage = "series";
  await submit(privateText);
  await submit(privateText);
  stage = "chat-expired";
  await logout(other);
  await submit(question);
  assert.equal(await field.inputValue(), question);
  await page.waitForSelector("#chat-status a");
}

async function journal(page, role) {
  stage = role + "-filter";
  const cards = page.locator('a[href^="/journal/"]');
  await cards.first().waitFor();
  await page.fill("[name=search]", "missing-test-event-000");
  await page.click(".filters button");
  await page.waitForURL("**/journal?*");
  assert.equal(await cards.count(), 0);
  await page.click('.filters a[href="/journal"]');
  await page.selectOption("[name=level]", "L4");
  await page.selectOption("[name=review]", "new");
  await page.click(".filters button");
  await page.waitForURL(url => url.searchParams.get("level") === "L4");
  await page.waitForFunction(() => document.getElementById("refresh-status").textContent.startsWith("Обновлено"),
    null, {timeout: 40000});
  assert.equal(await page.inputValue("[name=review]"), "new");
  assert.equal(await page.inputValue("[name=level]"), "L4");
  assert.equal(await cards.count(), 1);
  assert.equal(await page.locator(".review-metrics .L4 strong").innerText(), "1");
  await cards.first().click();
  await page.waitForURL("**/journal/*");
  stage = role + "-card";
  await layout(page);
  assert.equal(await page.locator("#inspect").count(), 1);
  stage = "review";
  await page.getByRole("button", {name: "Взять в работу"}).click();
  await page.selectOption("#result", "dismissed");
  await page.fill("#comment", "Проверено специалистом");
  await page.getByRole("button", {name: "Закрыть событие"}).click();
  await page.locator("#review").getByText("Проверено специалистом").waitFor();
  await page.reload();
  const response = page.waitForResponse(r => r.url().endsWith("/inspect"));
  await Promise.all([page.waitForEvent("load"), page.click("#inspect")]);
  assert.equal((await response).status(), 200);
  assert.equal(await page.locator("#review-form").count(), 0);
  await page.locator("#review").getByText("Проверено специалистом").waitFor();
}

async function logout(page) {
  await page.click(".logout button");
  await page.waitForURL("**/login");
}

async function run() {
  assert.equal(process.env.GITHUB_ACTIONS, "true");
  assert.match(process.env.COMPOSE_PROJECT_NAME, /^ci-\d+-\d+$/);
  const env = fs.readFileSync(".env", "utf8").split(/\r?\n/);
  assert(!env.some(line => line.startsWith("MODEL_TYPE=")));
  const cert = new X509Certificate(fs.readFileSync("deploy/certs/filter.pem"));
  const pin = createHash("sha256").update(cert.publicKey.export({type: "spki", format: "der"}))
    .digest("base64");
  const browser = await chromium.launch({args: ["--ignore-certificate-errors-spki-list=" + pin]});
  let active;
  try {
    const roles = {employee: "/chat", specialist: "/journal"};
    for (const [role, home] of Object.entries(roles)) {
      stage = role + "-login";
      const errors = [];
      const context = await browser.newContext({baseURL: "https://localhost:8443"});
      context.on("weberror", () => errors.push(stage));
      const page = await context.newPage();
      active = {page, context};
      await context.tracing.start({screenshots: false, snapshots: false, sources: false});
      page.setDefaultTimeout(20000);
      await page.goto("/login");
      await layout(page);
      await page.fill("#login", role);
      await page.keyboard.press("Tab");
      assert(await page.locator("#password:focus-visible").count());
      const key = "BOOTSTRAP_" + role.toUpperCase() + "_PASSWORD=";
      await page.fill("#password", env.find(line => line.startsWith(key)).slice(key.length));
      await page.keyboard.press("Enter");
      await page.waitForURL(url => url.pathname === home);
      stage = role + "-access";
      await layout(page);
      for (const path of new Set(Object.values(roles))) {
        if (path === home) continue;
        assert.equal(await page.locator('a[href="' + path + '"]').count(), 0);
        const result = await page.evaluate(async url => (await fetch(url)).status, path);
        assert.equal(result, 403);
      }
      if (role === "employee") await chat(page, context);
      else {
        await journal(page, role);
        await logout(page);
      }
      assert.equal(errors.length, 0);
      await context.tracing.stop();
      active = null;
      await context.close();
      console.log(role + " OK");
    }
  } catch (error) {
    if (active) {
      // Сырой trace содержит параметры действий. В артефакт уходит только
      // восстановленная по белому списку последовательность вызовов.
      const {page, context} = active;
      await context.tracing.stop({path: path.join(process.env.RUNNER_TEMP, "raw-trace.zip")});
      fs.mkdirSync("reports", {recursive: true});
      await page.screenshot({path: "reports/e2e.png", timeout: 5000,
        mask: [page.locator("input,textarea")]}).catch(() => {});
    }
    throw error;
  } finally {
    await browser.close();
  }
}

run().catch(error => {
  const line = error.stack?.match(/e2e\.cjs:(\d+)/)?.[1];
  console.error("E2E", stage, error.name, line);
  process.exitCode = 1;
});
