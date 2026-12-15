"use strict";

const filters = document.getElementById("filters");
if (filters) {
  // Работаем со строками уже полученного каталога без повторного обращения к БД.
  const rows = [...document.querySelectorAll("#versions tr")];
  const [query, source, topic, state] = filters.querySelectorAll("input,select");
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

// В каждом режиме редактируется только одно представление. При ошибке остаёмся
// в нём, чтобы не потерять черновик и не отправить устаревшие поля.
function setupRuleEditor(status) {
  const rules = document.getElementById("rules");
  const source = document.getElementById("specs");
  const add = document.getElementById("add-rule");
  const toggle = document.getElementById("rule-mode");
  const template = document.getElementById("rule-template");

  function build(name, spec) {
    const row = template.content.firstElementChild.cloneNode(true);
    const field = key => row.querySelector('[data-key="' + key + '"]');
    field("name").value = name;
    field("functional").checked = spec.functional;
    field("required_for_topics").value = spec.required_for_topics.join("\n");
    for (const key of ["datatype", "unit", "min_value", "max_value"]) {
      field(key).value = spec[key] ?? "";
    }
    function syncType() {
      const type = field("datatype").value;
      field("unit").disabled = type === "boolean";
      field("min_value").disabled = field("max_value").disabled = type !== "integer";
    }
    field("datatype").onchange = syncType;
    syncType();
    row.querySelector("button").onclick = () => {
      row.remove();
      add.focus();
    };
    return row;
  }

  function readRows() {
    const result = Object.create(null);
    for (const row of rules.children) {
      const field = key => row.querySelector('[data-key="' + key + '"]');
      const name = field("name").value.trim();
      if (!name || Object.hasOwn(result, name)) throw new Error("Укажите уникальные имена предикатов.");
      const spec = {
        datatype: field("datatype").value,
        functional: field("functional").checked,
        required_for_topics: field("required_for_topics").value.split("\n").map(t => t.trim()).filter(Boolean)
      };
      if (!field("unit").disabled && field("unit").value.trim()) spec.unit = field("unit").value.trim();
      for (const key of ["min_value", "max_value"]) {
        if (!field(key).disabled && field(key).value) spec[key] = field(key).valueAsNumber;
      }
      result[name] = spec;
    }
    return result;
  }

  function parse() {
    let specs;
    try {
      specs = source.disabled ? readRows() : JSON.parse(source.value);
    } catch (error) {
      if (error instanceof SyntaxError) throw new Error("Правила графа должны быть корректным JSON.");
      throw error;
    }
    if (!specs || typeof specs !== "object" || Array.isArray(specs) || !Object.keys(specs).length) {
      throw new Error("Добавьте хотя бы одно правило.");
    }
    for (const [name, spec] of Object.entries(specs)) {
      const topics = spec?.required_for_topics;
      const allowed = ["datatype", "unit", "functional", "required_for_topics", "min_value", "max_value"];
      if (Object.keys(spec ?? {}).some(key => !allowed.includes(key))) {
        throw new Error("Неизвестный параметр правила «" + name + "».");
      }
      if (!name.trim() || !["integer", "boolean", "string"].includes(spec?.datatype)
          || typeof spec.functional !== "boolean" || !Array.isArray(topics)
          || topics.some(t => typeof t !== "string" || !t.trim() || t.includes("\n"))
          || new Set(topics).size !== topics.length
          || (spec.unit != null && (typeof spec.unit !== "string" || !spec.unit.trim()
            || spec.datatype === "boolean"))) {
        throw new Error("Проверьте тип, единицу измерения и список тем правила «" + name + "».");
      }
      const bounds = [spec.min_value, spec.max_value].filter(v => v != null);
      if (bounds.some(v => spec.datatype !== "integer" || !Number.isSafeInteger(v))
          || (bounds.length === 2 && bounds[0] > bounds[1])) {
        throw new Error("Проверьте границы правила «" + name + "».");
      }
    }
    return specs;
  }

  function render(specs) {
    rules.replaceChildren(...Object.entries(specs).map(([name, spec]) => build(name, spec)));
  }

  add.onclick = () => {
    const row = build("", {datatype: "integer", functional: true, required_for_topics: []});
    rules.append(row);
    row.querySelector("input").focus();
  };
  toggle.onclick = () => {
    const advanced = source.disabled;
    try {
      const specs = parse();
      if (advanced) source.value = JSON.stringify(specs, null, 2);
      else render(specs);
    } catch (error) {
      showError(status, error.message);
      return;
    }
    showError(status, "");
    source.disabled = document.getElementById("advanced").hidden = !advanced;
    rules.hidden = add.hidden = advanced;
    for (const row of rules.children) row.disabled = advanced;
    toggle.textContent = advanced ? "Вернуться к полям" : "Изменить JSON";
    toggle.setAttribute("aria-expanded", String(advanced));
  };
  render(JSON.parse(source.value));
  return parse;
}


// Интерфейс не назначает доверие. Отпечаток выдаёт сервер после проверки версии.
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

if (upload) upload.onsubmit = async event => {
  event.preventDefault();
  const data = new FormData(upload);
  const file = data.get("file");
  const status = upload.querySelector("[role=status]");
  if (!file.size || file.size > 5 * 1024 * 1024) return showError(status, "Выберите непустой файл до 5 МиБ.");
  const reader = new FileReader();
  reader.onerror = () => showError(status, "Не удалось прочитать файл.");
  reader.onload = async () => {
    data.delete("file");
    const result = await documentRequest(upload, "", {...Object.fromEntries(data), facts: data.getAll("facts"),
      name: file.name, content: reader.result.split(",")[1]});
    if (result) location.assign("/admin/documents/" + result.id);
  };
  reader.readAsDataURL(file);
};

if (actions) {
  let fingerprint;
  actions.onclick = async event => {
    const action = event.target.dataset.action;
    if (!action) return;
    const approve = actions.querySelector('[data-action="approve"]');
    if (approve) approve.hidden = true;
    const result = await documentRequest(actions, "/" + actions.dataset.version + "/" + action,
      action === "approve" ? {fingerprint} : undefined);
    if (!result) return;
    if (action !== "check") return location.reload();
    fingerprint = result.fingerprint;
    approve.hidden = false;
    showError(actions.querySelector("[role=status]"),
      "Проверка пройдена. Хеш, источник, факты графа и политика проверены. Подтвердите публикацию.");
  };
}
