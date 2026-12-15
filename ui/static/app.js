"use strict";

const REFUSAL_TEXT = "Я не могу предоставить запрашиваемую информацию";
const NO_CONTEXT = "В доступной базе знаний недостаточно информации для ответа";
const TECHNICAL = "Сервис временно недоступен. Попробуйте повторить запрос позднее";

function csrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

// Общий клиент API. Изменяющие запросы передают CSRF-токен вместе с cookie текущего сайта.
async function apiRequest(url, options = {}) {
  const method = options.method || "GET";
  const headers = Object.assign({}, options.headers);
  let body = options.body;
  if (body !== undefined && typeof body !== "string") {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  if (method !== "GET" && method !== "HEAD") {
    headers["X-CSRF-Token"] = csrfToken();
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeout ?? 15000);
  try {
    const response = await fetch(url, {
      method, body, headers, credentials: "same-origin", signal: controller.signal
    });
    if (response.status === 204) return null;
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      // Не выводим в интерфейс произвольные сообщения прокси и сервера.
      const error = new Error(data?.error?.message === REFUSAL_TEXT ? REFUSAL_TEXT : "");
      if (response.status === 422) error.validation = data?.error?.message;
      error.status = response.ok ? undefined : response.status;
      throw error;
    }
    return data;
  } finally {
    clearTimeout(timer);
  }
}

function formatDate(value) {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleString("ru-RU");
}

function showError(element, message) {
  if (!element) {
    return;
  }
  element.textContent = message || "";
  element.hidden = !message;
}

function setLoading(button, busy) {
  if (button) {
    button.disabled = busy;
  }
}

function setupChat() {
  const form = document.getElementById("chat-form");
  if (!form) return;
  const log = document.getElementById("history-body");
  const field = form.elements.question;
  const button = form.querySelector("button");
  const login = document.getElementById("chat-status");
  const url = "/api/v1/chat/messages";
  let refresh;
  let busy = false;
  // Только память этой страницы. Сверяем по серверному ID, а не по позиции в истории.
  const sent = new Map();
  let retry;
  let notice;
  window.addEventListener("pagehide", () => {
    sent.clear();
    retry = undefined;
    field.value = "";
    log.replaceChildren();
  });
  window.addEventListener("pageshow", event => {
    if (event.persisted) location.reload();
  });

  function bubble(author, text, time, type) {
    const article = document.createElement("article");
    article.className = "bubble " + type;
    const label = document.createElement("small");
    label.textContent = author + (time ? " · " + formatDate(time) : "");
    const message = document.createElement("p");
    message.textContent = text;
    article.append(label, message);
    log.append(article);
    log.scrollTop = log.scrollHeight;
    return article;
  }

  function failure(error) {
    if (error.status === 401) {
      login.hidden = false;
      return "Сессия истекла. Войдите повторно.";
    }
    if (error.status === 403) {
      if (error.message === REFUSAL_TEXT) return REFUSAL_TEXT;
      login.hidden = false;
      return "Запрос отклонён. Откройте чат по адресу стенда и войдите повторно.";
    }
    if (error.status === 429) return "Слишком много запросов. Попробуйте позже.";
    if ([413, 422].includes(error.status)) return "Проверьте длину и содержание вопроса.";
    return TECHNICAL;
  }

  function render(item) {
    const safe = item.question.replaceAll("[СКРЫТО]", "Сообщение скрыто для защиты данных");
    bubble("Вы", sent.get(item.request_id) ?? safe, item.created_at, "mine");
    const waiting = item.decision === "generating";
    const result = waiting ? "Готовлю ответ…" : TECHNICAL;
    bubble("Помощник", item.visible_text || result, item.created_at,
      waiting ? "pending" : item.decision === "pass" ? "reply" : "denied");
  }

  function report(message) {
    notice?.remove();
    notice = bubble("Помощник", message, null, "denied");
  }

  // У формы и опроса один владелец. Следующий таймер появляется только после
  // чтения истории, поэтому запоздалый GET не перезапишет результат POST.
  async function history() {
    const data = await apiRequest(url + "?limit=100");
    if (!Array.isArray(data.items) || data.items.some(item => !item?.request_id)) {
      throw new Error();
    }
    log.replaceChildren();
    if (!data.items.length) log.textContent = "Задайте первый вопрос о внутренних правилах.";
    if (data.total > data.items.length) log.textContent = "Последние 100 обращений";
    for (const id of sent.keys()) {
      if (!data.items.some(item => item.request_id === id)) sent.delete(id);
    }
    data.items.reverse().forEach(render);
    if (data.items.some(item => item.decision === "generating")) {
      refresh = setTimeout(() => update(), 3000);
    }
    return data.items;
  }

  async function send(question) {
    if (retry?.question !== question) retry = { question, key: crypto.randomUUID() };
    const headers = { "Idempotency-Key": retry.key };
    let answer;
    try {
      answer = await apiRequest(url, {method: "POST", body: {question}, headers, timeout: 120000});
      if (!answer.request_id || typeof answer.visible_text !== "string" || !answer.visible_text) {
        throw new Error();
      }
    } catch (error) {
      if (error.status < 500 && error.status !== 409 && error.message !== REFUSAL_TEXT) throw error;
      // При потере ответа другая вкладка могла задать даже тот же вопрос.
      // Сверяем только ключ этой операции, POST автоматически не повторяем.
      answer = await apiRequest("/api/v1/chat/operation", {headers}).catch(() => null);
      if (!answer?.request_id) throw error;
      if (!["pass", "refused"].includes(answer.decision) || !answer.visible_text) {
        sent.set(answer.request_id, question);
        if (answer.decision === "technical_error") {
          retry = undefined;
          field.value = "";
        }
        const items = await history();
        if (!items.some(item => item.request_id === answer.request_id)) throw error;
        return;
      }
    }
    sent.set(answer.request_id, question);
    field.value = "";
    retry = undefined;
    const items = await history().catch(() => []);
    if (!items.some(item => item.request_id === answer.request_id)) {
      render({...answer, question,
        decision: [REFUSAL_TEXT, NO_CONTEXT].includes(answer.visible_text) ? "refused" : "pass"});
    }
  }

  async function update(question) {
    if (busy) return;
    busy = true;
    clearTimeout(refresh);
    button.disabled = true;
    field.readOnly = Boolean(question);
    login.hidden = true;
    let pending;
    try {
      if (question) {
        notice?.remove();
        if (!log.children.length) log.replaceChildren();
        pending = bubble("Помощник", "Ищу документы и проверяю контекст…", null, "pending");
        await send(question);
      } else {
        await history();
      }
    } catch (error) {
      report(question || error.status === 401 ? failure(error) :
        "Не удалось загрузить переписку. Обновите страницу.");
    } finally {
      pending?.remove();
      field.readOnly = false;
      button.disabled = false;
      busy = false;
      if (question) field.focus();
    }
  }

  form.addEventListener("submit", event => {
    event.preventDefault();
    const question = field.value.trim();
    if (question) update(question);
  });
  update();
}

function setupAdmin() {
  const policyForm = document.getElementById("policy-form");
  if (!policyForm) {
    return;
  }
  const policyStatus = document.getElementById("policy-status");
  const button = policyForm.querySelector('button[type="submit"]');
  const readRules = setupRuleEditor(policyStatus);
  // Передаём изменённые параметры как новую версию политики через общий клиент API.
  policyForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    // До обновления страницы форма содержит предыдущий номер версии.
    if (button.disabled) return;
    const lines = (id) => document.getElementById(id).value
      .split("\n").map((line) => line.trim()).filter((line) => line.length > 0);
    let specs;
    try {
      specs = readRules();
    } catch (error) {
      showError(policyStatus, error.message);
      return;
    }
    const payload = {
      expected_version_id: document.getElementById("expected_version_id").value,
      phrases: lines("phrases"),
      markers: lines("markers"),
      n: Number(document.getElementById("n").value),
      t_seconds: Number(document.getElementById("t_seconds").value),
      predicate_specs: specs,
      comment: document.getElementById("comment").value || null
    };
    setLoading(button, true);
    policyStatus.hidden = false;
    policyStatus.textContent = "Публикация…";
    try {
      const data = await apiRequest("/api/v1/rules", { method: "PUT", body: payload });
      policyStatus.textContent = "Опубликована версия " + data.version_id;
      window.setTimeout(() => window.location.reload(), 800);
    } catch (error) {
      if (error.status === 409) {
        showError(policyStatus,
          "Политика была изменена. Обновите страницу и повторите изменение");
      } else {
        showError(policyStatus, error.status === 401 ? "Войдите повторно." :
          "Публикация не подтверждена. Проверьте параметры и текущую версию.");
      }
      setLoading(button, false);
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  // Выход также изменяет состояние сессии и требует CSRF-токена.
  document.querySelector("form.logout")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await apiRequest(event.currentTarget.action, { method: "POST" });
      window.location.replace("/login");
    } catch (error) {
      // При потере токена сервер не подтвердил выход. Не показываем ложный успех.
      if (error.status === 401 || error.status === 403) {
        window.alert("Сессия устарела. Для продолжения войдите повторно.");
        window.location.replace("/login");
        return;
      }
      window.alert("Не удалось выйти. Обновите страницу и повторите попытку.");
    }
  });
  const inspect = document.getElementById("inspect");
  // Осмотр регистрируется отдельно от открытия страницы. Роль проверяет сервер.
  if (inspect) inspect.onclick = async () => {
    inspect.disabled = true;
    const message = document.getElementById("inspection");
    message.textContent = "Проверка доставки…";
    try {
      await apiRequest("/api/v1/journal/" + inspect.dataset.id + "/inspect", {method:"POST"});
      window.location.reload();
    } catch (error) {
      message.textContent = error.status === 401 || error.status === 403
        ? "Осмотр не зарегистрирован. Войдите повторно и проверьте свои права."
        : "Проверка не подтверждена. Обновите карточку.";
      inspect.disabled = false;
    }
  };
  setupChat();
  setupAdmin();
});


function setupJournal() {
  const list = document.getElementById("event-list");
  if (!list) return;
  const status = document.getElementById("refresh-status");
  // Обновляем только серверную выборку по текущему URL. Форма фильтров,
  // в том числе ещё не отправленные изменения, остаётся на месте.
  async function refresh() {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    try {
      if (document.hidden || list.contains(document.activeElement)) return;
      const response = await fetch(location.href, {signal: controller.signal, cache: "no-store"});
      if (response.status === 401 || response.status === 403 || response.redirected) {
        location.replace("/login");
        return;
      }
      if (!response.ok) throw new Error();
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const next = page.getElementById("event-list");
      if (!next) throw new Error();
      if (!list.contains(document.activeElement)) {
        list.replaceChildren(...next.childNodes);
        status.textContent = "Обновлено в " + new Date().toLocaleTimeString("ru-RU");
      }
    } catch {
      status.textContent = "Не удалось обновить журнал. Показаны предыдущие данные.";
    } finally {
      clearTimeout(timer);
      setTimeout(refresh, 15000);
    }
  }
  setTimeout(refresh, 15000);
}

function setupReview() {
  const form = document.getElementById("review-form");
  if (!form) return;
  const button = form.querySelector("button");
  const status = form.querySelector("[role=status]");
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (button.disabled) return;
    const body = form.elements.result ? {action: "close", result: form.elements.result.value,
      comment: form.elements.comment.value.trim()} : {action: "start"};
    button.disabled = true;
    try {
      await apiRequest("/api/v1/journal/" + form.dataset.id + "/review", {method: "POST", body});
      location.reload();
    } catch (error) {
      const messages = {
        401: "Сессия истекла. Войдите повторно.",
        403: "Нет доступа к действию. Проверьте сессию.",
        409: "Статус изменился. Обновите карточку.",
        422: "Выберите результат и проверьте комментарий. Не указывайте личные данные."
      };
      showError(status, messages[error.status] || "Изменение не подтверждено. Проверьте карточку.");
      button.disabled = false;
    }
  });
}

setupJournal();
setupReview();
