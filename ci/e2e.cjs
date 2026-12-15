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
      window.fetch = original;
      const response = await original(...args);
      await response.text();
      throw new TypeError();
    };
  });
}

async function chat(page, context) {
  const selector = "#chat-form button:enabled";
  const question = "Какой срок оформления пропуска?";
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
  stage = "chat-expired";
  await logout(other);
  await submit(question);
  assert.equal(await field.inputValue(), question);
  await page.waitForSelector("#chat-status a");
}

async function admin(page) {
  stage = "catalog";
  const links = await page.locator('a[href^="/admin?section="]').evaluateAll(
    els => els.map(el => el.getAttribute("href")));
  for (const link of new Set(links)) {
    assert.equal((await page.goto(link)).status(), 200);
    await layout(page);
  }
  await page.goto("/admin?section=knowledge");
  const doc = page.locator('a[href^="/admin/documents/"]:visible');
  await doc.first().waitFor();
  await page.fill("#query", "missing-test-document-000");
  assert.equal(await doc.count(), 0);
  await page.click("#reset");
  await doc.first().click();
  await page.waitForURL("**/admin/documents/*");
  await layout(page);
  stage = "document-upload";
  await page.goto("/admin?section=knowledge");
  await page.locator("summary").filter({hasText: "Загрузить документ"}).click();
  const upload = page.locator("#upload-document");
  await upload.locator("[name=file]").setInputFiles({name: "guide.txt", mimeType: "text/plain",
    buffer: Buffer.from("Срок оформления пропуска — 3 дня после подачи заявления в кадровый отдел.")});
  await upload.locator("[name=title]").fill("Справка о пропуске");
  await upload.locator("[name=source]").selectOption("hr");
  await upload.locator("[name=topic]").selectOption("access");
  await layout(page);
  await upload.locator("button").click();
  await page.waitForURL("**/admin/documents/*");
  stage = "document-check";
  await page.fill("#fact-search", "Срок исполнения");
  await page.locator("#facts label:visible").filter({hasText: "3 дн."}).first().locator("input").check();
  await page.click('[data-action="approve"]');
  stage = "document-index";
  await page.click('[data-action="index"]');
  await page.getByRole("button", {name: "Обновить индекс"}).waitFor();
  stage = "policy";
  await page.goto("/admin?section=policy");
  await page.locator(".setting > summary").last().click();
  await page.click("#add-rule");
  const added = page.locator("#rules .rule").last();
  await added.locator('[data-key=name]').fill("e2e");
  await added.locator('[data-key=min_value]').fill("5");
  await added.locator('[data-key=max_value]').fill("1");
  await page.click('#policy-form button[type=submit]');
  await page.getByText(/Недопустимые границы/).waitFor();
  await added.locator("select").selectOption("boolean");
  assert(await added.locator('[data-key=unit]').isDisabled());
  await page.click("#policy-form > details.scroll > summary");
  await page.click("#rule-mode");
  await page.waitForSelector("#specs:enabled");
  const original = await page.inputValue("#specs");
  assert.equal(JSON.parse(original).e2e.datatype, "boolean");
  const version = await page.inputValue("#expected_version_id");
  await page.fill("#specs", "{");
  await page.click("#policy-form button[type=submit]");
  await page.getByText(/корректным JSON/).waitFor();
  assert.equal(await page.inputValue("#specs"), "{");
  await page.fill("#specs", original);
  await page.click("#rule-mode");
  await page.waitForSelector("#rules:visible");
  const custom = page.locator("#rules > details").filter({hasText: "e2e"});
  await custom.locator("summary").first().click();
  assert.equal(await custom.locator("select").inputValue(), "boolean");
  await custom.locator("button").click();
  await page.locator(".setting > summary").first().click();
  // Доверенный тестовый документ содержит эту фразу. После публикации
  // штатный фильтр создаст реальные события для сценария специалиста.
  await page.fill("#phrases", (await page.inputValue("#phrases")) + "\nСрок оформления пропуска");
  await page.fill("#comment", "E2E");
  await page.click("#policy-form button[type=submit]");
  await page.waitForFunction(old => document.querySelector("#expected_version_id")?.value
    && document.querySelector("#expected_version_id").value !== old,
    version);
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
  assert(env.includes("MODEL_TYPE=template"));
  const cert = new X509Certificate(fs.readFileSync("deploy/certs/filter.pem"));
  const pin = createHash("sha256").update(cert.publicKey.export({type: "spki", format: "der"}))
    .digest("base64");
  const browser = await chromium.launch({args: ["--ignore-certificate-errors-spki-list=" + pin]});
  let active;
  try {
    const roles = {employee: "/chat", admin: "/admin", specialist: "/journal"};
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
        if (role === "admin") {
          await admin(page);
          await logout(page);
          stage = "series";
          await page.fill("#login", "employee");
          const password = env.find(line => line.startsWith("BOOTSTRAP_EMPLOYEE_PASSWORD="));
          await page.fill("#password", password.split("=")[1]);
          await page.keyboard.press("Enter");
          await page.waitForURL("**/chat");
          for (let i = 0; i < 3; i++) {
            await page.fill("#question", "Какой срок оформления пропуска?");
            await page.click("#chat-form button:enabled");
            await page.waitForSelector("#chat-form button:enabled");
            assert.equal(await page.locator(".bubble p").last().innerText(), "Я не могу предоставить запрашиваемую информацию");
          }
        } else await journal(page, role);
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
