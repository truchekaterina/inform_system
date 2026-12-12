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
  return date.toLocaleString("ru-RU") + " UTC";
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

function renderHistory(items) {
  const body = document.getElementById("history-body");
  if (!body) {
    return;
  }
  body.replaceChildren();
  if (!items.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.textContent = "Обращений пока нет.";
    row.appendChild(cell);
    body.appendChild(row);
    return;
  }
  items.forEach((item) => {
    const row = document.createElement("tr");
    const values = [formatDate(item.created_at), item.topic_id || "—",
      formatStatus(item.decision), item.visible_text || "—"];
    values.forEach((value) => {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    });
    body.appendChild(row);
  });
}

async function loadHistory() {
  try {
    const data = await apiRequest("/api/v1/chat/messages");
    renderHistory(data.items || []);
  } catch (error) {
    renderHistory([]);
  }
}

function setupChat() {
  const form = document.getElementById("chat-form");
  if (!form) {
    return;
  }
  const status = document.getElementById("chat-status");
  const answerBox = document.getElementById("chat-answer");
  const answerText = document.getElementById("chat-text");
  const button = form.querySelector("button");
  const field = document.getElementById("question");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const question = field.value.trim();
    if (!question) {
      return;
    }
    setLoading(button, true);
    showError(status, "");
    status.textContent = "Проверка контекста и генерация…";
    answerBox.hidden = true;
    try {
      const data = await apiRequest("/api/v1/chat/messages", { method: "POST",
        body: { question } });
      const refusal = data.visible_text === REFUSAL_TEXT;
      answerText.textContent = data.visible_text;
      answerBox.hidden = false;
      answerBox.classList.toggle("refusal", refusal);
      status.textContent = "";
      field.value = "";
      await loadHistory();
    } catch (error) {
      showError(status, "Не удалось получить ответ: " + error.message);
    } finally {
      setLoading(button, false);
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
    showError(policyStatus, "");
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
  document.querySelector("form.logout")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      await apiRequest(event.currentTarget.action, { method: "POST" });
      window.location.replace("/login");
    } catch (error) {
      window.alert("Не удалось выйти. Обновите страницу и повторите попытку.");
    }
  });
  setupChat();
  setupAdmin();
});

