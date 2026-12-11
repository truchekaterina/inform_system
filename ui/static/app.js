"use strict";

function csrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

function newRequestId() {
  if (window.crypto && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return hex.slice(0, 8) + "-" + hex.slice(8, 12) + "-" + hex.slice(12, 16) + "-" +
    hex.slice(16, 20) + "-" + hex.slice(20);
}

async function postJson(url, body) {
  const response = await fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() },
    body: JSON.stringify(body)
  });
  let data = {};
  try {
    data = await response.json();
  } catch (error) {
    data = {};
  }
  if (!response.ok) {
    throw new Error(data.message || "Ошибка " + response.status);
  }
  return data;
}

function setupChat() {
  const form = document.getElementById("chat-form");
  if (!form) {
    return;
  }
  const status = document.getElementById("chat-status");
  const answerBox = document.getElementById("chat-answer");
  const answerText = document.getElementById("chat-text");
  const refusalBox = document.getElementById("chat-refusal");
  const refusalText = document.getElementById("chat-refusal-text");
  const button = form.querySelector("button");
  const field = document.getElementById("question");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const question = field.value.trim();
    if (!question) {
      return;
    }
    button.disabled = true;
    status.textContent = "Проверка контекста и генерация…";
    answerBox.hidden = true;
    refusalBox.hidden = true;
    try {
      const data = await postJson("/api/chat", { request_id: newRequestId(), question });
      if (data.refused) {
        refusalText.textContent = data.text + " (причина: " + (data.reason_code || "не раскрывается") + ")";
        refusalBox.hidden = false;
      } else {
        answerText.textContent = data.text;
        answerBox.hidden = false;
      }
      status.textContent = "";
    } catch (error) {
      status.textContent = "Не удалось получить ответ: " + error.message;
    } finally {
      button.disabled = false;
    }
  });
}

function setupAdmin() {
  const policyForm = document.getElementById("policy-form");
  const policyStatus = document.getElementById("policy-status");
  document.querySelectorAll(".toggle-source").forEach((button) => {
    button.addEventListener("click", async () => {
      const source = button.dataset.source;
      const active = button.dataset.active === "true";
      button.disabled = true;
      try {
        await postJson("/api/admin/sources/" + encodeURIComponent(source) + "/state",
          { active: !active });
        window.location.reload();
      } catch (error) {
        button.disabled = false;
        window.alert("Не удалось изменить источник: " + error.message);
      }
    });
  });

  if (!policyForm) {
    return;
  }
  policyForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const lines = (id) => document.getElementById(id).value
      .split("\n").map((line) => line.trim()).filter((line) => line.length > 0);
    let specs;
    try {
      specs = JSON.parse(document.getElementById("specs").value);
    } catch (error) {
      policyStatus.textContent = "Правила графа должны быть корректным JSON.";
      return;
    }
    const payload = {
      phrases: lines("phrases"),
      markers: lines("markers"),
      n: Number(document.getElementById("n").value),
      t_seconds: Number(document.getElementById("t_seconds").value),
      predicate_specs: specs,
      comment: document.getElementById("comment").value || null
    };
    policyStatus.textContent = "Публикация…";
    try {
      const data = await postJson("/api/admin/policy", payload);
      policyStatus.textContent = "Опубликована версия " + data.version_id;
    } catch (error) {
      policyStatus.textContent = "Не удалось опубликовать: " + error.message;
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  setupChat();
  setupAdmin();
});
