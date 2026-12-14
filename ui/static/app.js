"use strict";

const REFUSAL_TEXT = "Ответ отклонён";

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
  const response = await fetch(url, { method, body, headers, credentials: "same-origin" });
  // Даже если тело ответа пустое, сохраняем HTTP-статус для обработки ошибки формой.
  let data = {};
  try {
    data = await response.json();
  } catch (error) {
    data = {};
  }
  if (!response.ok) {
    const message = data && data.error && data.error.message
      ? data.error.message
      : "Ошибка " + response.status;
    const failure = new Error(message);
    failure.status = response.status;
    throw failure;
  }
  return data;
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
  let latestId;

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
    return "Не удалось получить ответ. Проверьте историю перед повторной отправкой.";
  }

  // Источник переписки — сервер. Ввод может содержать маркеры, которые сервер маскирует.
  async function history() {
    const data = await apiRequest(url + "?limit=100");
    log.replaceChildren();
    if (!data.items.length) log.textContent = "Задайте первый вопрос о внутренних правилах.";
    if (data.total > data.items.length) log.textContent = "Последние 100 обращений";
    for (const item of data.items.reverse()) {
      bubble("Вы", item.question, item.created_at, "mine");
      const waiting = item.decision === "generating";
      const result = waiting ? "Готовлю ответ…" : "Не удалось обработать вопрос. Попробуйте позже.";
      bubble("Помощник", item.visible_text || result, item.created_at,
        waiting ? "pending" : item.decision === "pass" ? "reply" : "denied");
    }
    if (data.items.some(item => item.decision === "generating")) {
      refresh = setTimeout(loadHistory, 3000);
    }
    latestId = data.items.at(-1)?.request_id;
    return data.items;
  }

  async function loadHistory() {
    button.disabled = true;
    try {
      await history();
    } catch (error) {
      if (!log.children.length) log.replaceChildren();
      bubble("Помощник", error.status === 401 ? failure(error) :
        "Не удалось загрузить переписку. Обновите страницу.", null, "denied");
    } finally {
      button.disabled = false;
    }
  }

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const question = field.value.trim();
    if (!question || button.disabled) return;
    const lastId = latestId;
    clearTimeout(refresh);
    button.disabled = true;
    field.disabled = true;
    field.value = "";
    login.hidden = true;
    if (!log.children.length) log.replaceChildren();
    const pending = bubble("Помощник", "Ищу документы и проверяю контекст…", null, "pending");
    try {
      const answer = await apiRequest(url, {method: "POST", body: {question}});
      // Не добавляем второй экземпляр ответа, если он уже получен в истории.
      const items = await history().catch(() => []);
      if (!items.some(item => item.request_id === answer.request_id)) {
        pending.remove();
        bubble("Вы", "Вопрос отправлен. Обновите историю для просмотра.", answer.created_at, "mine");
        bubble("Помощник", answer.visible_text, answer.created_at,
          answer.visible_text === REFUSAL_TEXT ? "denied" : "reply");
      }
    } catch (error) {
      pending.remove();
      // После сетевого сбоя или 503 сервер уже мог сохранить обращение.
      // Повторяем только чтение. Автоматический повтор POST создал бы новый вопрос.
      if (!error.status || error.status >= 500 || error.message === REFUSAL_TEXT) {
        await history().catch(() => {});
        if (latestId && latestId !== lastId) return;
      }
      bubble("Помощник", failure(error), null, "denied");
    } finally {
      field.disabled = false;
      button.disabled = false;
      field.focus();
    }
  });
  loadHistory();
}

function setupAdmin() {
  const policyForm = document.getElementById("policy-form");
  if (!policyForm) {
    return;
  }
  const policyStatus = document.getElementById("policy-status");
  const button = policyForm.querySelector("button");
  // Передаём изменённые параметры как новую версию политики через общий клиент API.
  policyForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    // До обновления страницы форма содержит предыдущий номер версии.
    if (button.disabled) return;
    const lines = (id) => document.getElementById(id).value
      .split("\n").map((line) => line.trim()).filter((line) => line.length > 0);
    let specs;
    try {
      specs = JSON.parse(document.getElementById("specs").value);
    } catch (error) {
      showError(policyStatus, "Правила графа должны быть корректным JSON.");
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
        showError(policyStatus, "Не удалось опубликовать: " + error.message);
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

