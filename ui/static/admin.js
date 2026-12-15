"use strict";

const filters = document.getElementById("filters");
if (filters) {
  // Работаем со строками уже полученного каталога без повторного обращения к БД.
  const rows = [...document.querySelectorAll("#versions tr")];
  const [query, source, topic, state] = ["query", "source", "topic", "state"]
    .map(id => document.getElementById(id));
  let page = 0;
  const size = 10;
  const prev = document.getElementById("prev");
  const next = document.getElementById("next");
  // Сначала отбираем подходящие версии, затем отсчитываем страницу только среди совпадений.
  function applyFilters() {
    const term = query.value.trim().toLocaleLowerCase("ru");
    let count = 0;
    for (const row of rows) {
      const data = row.dataset;
      row.hidden = !row.cells[0].textContent.toLocaleLowerCase("ru").includes(term)
        || Boolean(source.value && source.value !== data.source)
        || Boolean(topic.value && topic.value !== data.topic)
        || Boolean(state.value && ![data.trust, data.index].includes(state.value));
      if (!row.hidden) {
        row.hidden = Math.floor(count / size) !== page;
        count++;
      }
    }
    prev.disabled = page === 0;
    next.disabled = (page + 1) * size >= count;
    prev.parentElement.hidden = count <= size;
    document.getElementById("page").textContent = (page + 1) + " / " + Math.ceil(count / size);
    document.getElementById("matches").textContent = count + " из " + rows.length;
    document.getElementById("empty").hidden = count !== 0;
  }
  prev.onclick = () => { page--; applyFilters(); };
  next.onclick = () => { page++; applyFilters(); };
  // После изменения фильтра прежняя страница может оказаться за пределами новой выборки.
  filters.addEventListener("input", () => { page = 0; applyFilters(); });
  window.addEventListener("pageshow", applyFilters);
  document.getElementById("reset").addEventListener("click", () => {
    for (const field of [query, source, topic, state]) field.value = "";
    query.focus();
    page = 0;
    applyFilters();
  });
}

const loading = document.getElementById("loading");
// При возврате из истории браузера снимаем индикатор перехода.
window.addEventListener("pageshow", () => { loading.hidden = true; });
document.addEventListener("click", event => {
  if (event.target.closest("a") && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
    loading.hidden = false;
  }
});

document.addEventListener("invalid", event => {
  for (let parent = event.target.parentElement; parent; parent = parent.parentElement) {
    if (parent.matches("details")) parent.open = true;
  }
}, true);

const upload = document.getElementById("upload-document");
const actions = document.getElementById("document-actions");
async function documentRequest(panel, path, body) {
  const status = panel.querySelector("[role=status]");
  const buttons = panel.querySelectorAll("button");
  buttons.forEach(button => button.disabled = true);
  showError(status, "Обработка документа…");
  try {
    return await apiRequest("/api/v1/documents" + path, {method: "POST", body, timeout: 120000});
  } catch (error) {
    showError(status, error.validation || (error.status === 413 ? "Файл слишком большой." :
      "Действие не подтверждено. Обновите страницу и проверьте состояние версии."));
    return null;
  } finally {
    buttons.forEach(button => button.disabled = false);
  }
}

if (upload && upload.elements.source.tagName === "SELECT") {
  const source = upload.elements.source;
  source.onchange = () => {
    for (const option of upload.querySelectorAll("option[data-source]")) {
      option.disabled = option.dataset.source !== source.value;
    }
    upload.elements.document.value = "";
  };
  source.onchange();
}

if (upload) upload.onsubmit = async event => {
  event.preventDefault();
  const data = new FormData(upload);
  const file = data.get("file");
  const status = upload.querySelector("[role=status]");
  // Пределы переданы сервером в upload.html из src/filter/domain/limits.py.
  if (!file.size || file.size > Number(upload.dataset.maxUpload)) {
    return showError(status, "Выберите непустой файл до " + upload.dataset.maxUploadLabel + ".");
  }
  const reader = new FileReader();
  reader.onerror = () => showError(status, "Не удалось прочитать файл.");
  reader.onload = async () => {
    data.delete("file");
    const result = await documentRequest(upload, "", {...Object.fromEntries(data),
      name: file.name, content: reader.result.split(",")[1]});
    if (!result) {
      const details = upload.querySelector("details");
      if (details) details.open = true;
    }
    if (result) location.assign("/admin/documents/" + result.id);
  };
  reader.readAsDataURL(file);
};

if (actions) {
  const search = document.getElementById("fact-search");
  if (search) {
    const choices = [...actions.querySelectorAll("#facts label")];
    search.oninput = () => {
      const term = search.value.trim().toLocaleLowerCase("ru");
      for (const choice of choices) {
        choice.hidden = !choice.textContent.toLocaleLowerCase("ru").includes(term);
      }
      document.getElementById("no-facts").hidden = choices.some(choice => !choice.hidden);
    };
    search.oninput();
  }
  actions.onclick = async event => {
    const action = event.target.dataset.action;
    if (!action) return;
    const replaces = actions.querySelector('[name="replaces"]:checked')?.value;
    const facts = [...actions.querySelectorAll("#facts input:checked")].map(input => input.value);
    const result = await documentRequest(actions, "/" + actions.dataset.version + "/" + action,
      action === "approve" ? {fingerprint: actions.dataset.fingerprint, facts, replaces} : undefined);
    if (result) location.reload();
  };
}
