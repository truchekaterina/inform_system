"use strict";

const REFUSAL_TEXT = "Ответ отклонён";
const STATUS_TITLES = {
  pass: "ответ выдан",
  refused: "отказ",
  technical_error: "техническая ошибка",
  generating: "обработка",
  pending: "ожидает",
  sending: "отправка",
  delivered: "доставлено",
  failed: "ошибка"
};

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

function formatStatus(status) {
  return STATUS_TITLES[status] || status || "—";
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
  const status = document.getElementById("chat-status");

  // Текст вопроса и ответа вставляем как текстовые узлы, чтобы разметка не исполнялась.
  function bubble(author, text, time, type) {
    const article = document.createElement("article");
    article.className = "bubble " + type;
    const label = document.createElement("small");
    label.textContent = author + " · " + formatDate(time);
    const message = document.createElement("p");
    message.textContent = text;
    article.append(label, message);
    log.append(article);
    log.scrollTop = log.scrollHeight;
  }

  // Сервер отдаёт новые записи первыми. В переписке показываем их в порядке поступления.
  async function history() {
    try {
      const data = await apiRequest("/api/v1/chat/messages?limit=100");
      log.replaceChildren();
      if (!data.items.length) log.textContent = "Задайте первый вопрос о внутренних правилах.";
      if (data.total > data.items.length) log.textContent = "Последние 100 обращений";
      for (const item of data.items.reverse()) {
        bubble("Вы", item.question, item.created_at, "mine");
        bubble("Помощник", item.visible_text || formatStatus(item.decision), item.created_at,
          item.decision === "pass" ? "reply" : "denied");
      }
    } catch {
      log.textContent = "Не удалось загрузить переписку. Обновите страницу.";
    } finally {
      button.disabled = false;
    }
  }

  // Блокируем повторную отправку до завершения запроса, включая обработку ошибки.
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const question = field.value.trim();
    if (!question || button.disabled) return;
    button.disabled = true;
    field.disabled = true;
    if (!log.children.length) log.replaceChildren();
    bubble("Вы", question, new Date(), "mine");
    status.textContent = "Ищу документы и проверяю контекст…";
    try {
      const data = await apiRequest("/api/v1/chat/messages", {method:"POST", body:{question}});
      bubble("Помощник", data.visible_text, data.created_at,
        data.visible_text === REFUSAL_TEXT ? "denied" : "reply");
      field.value = "";
      status.textContent = "";
    } catch (error) {
      const messages = {401:"Войдите в систему повторно.",403:"Действие не разрешено.",
        429:"Слишком много запросов. Попробуйте позже.",503:"Генерация временно недоступна."};
      // При обрыве связи сервер мог сохранить ответ. Автоматический повтор создал бы новый вопрос.
      status.textContent = messages[error.status] || "Не удалось получить ответ. Проверьте историю перед повтором.";
    } finally {
      field.disabled = false;
      button.disabled = false;
      field.focus();
    }
  });
  history();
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
    } finally {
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
    } catch {
      message.textContent = "Проверка не подтверждена. Обновите карточку.";
      inspect.disabled = false;
    }
  };
  setupChat();
  setupAdmin();
});

