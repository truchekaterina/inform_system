"use strict";

function describePolicy(policy) {
  return [
    "Запрещённые фразы", ...policy.phrases, "",
    "Скрываемые слова и фразы", ...policy.markers, "",
    "Количество отказов · " + policy.n, "Период (с) · " + policy.t_seconds, "",
    "Правила", JSON.stringify(policy.predicate_specs, null, 2)
  ].join("\n");
}

// В каждом режиме редактируется только одно представление. При ошибке остаёмся
// в нём, чтобы не потерять черновик и не отправить устаревшие поля.
function setupRuleEditor(status) {
  const rules = document.getElementById("rules");
  const source = document.getElementById("specs");
  const add = document.getElementById("add-rule");
  const toggle = document.getElementById("rule-mode");
  const template = document.getElementById("rule-template");

  const labels = JSON.parse(rules.dataset.labels);
  const count = () => document.getElementById("rule-count").textContent = rules.childElementCount;

  function build(name, spec) {
    const row = template.content.firstElementChild.cloneNode(true);
    const field = key => row.querySelector('[data-key="' + key + '"]');
    field("name").value = name;
    field("functional").checked = spec.functional;
    const heading = row.querySelector("summary");
    const title = () => {
      const key = field("name").value;
      heading.textContent = Object.hasOwn(labels, key) ? labels[key] : key || "Новое правило";
    };
    title();
    field("name").oninput = title;
    row.open = row.querySelector(".code").open = !name;
    const topics = field("required_for_topics");
    const options = new Map([...topics.querySelectorAll("input")].map(input => [input.value, input]));
    // Сохраняем также прежние темы, которых уже нет в справочнике.
    for (const id of spec.required_for_topics) {
      let input = options.get(id);
      if (!input) {
        const label = document.createElement("label");
        input = document.createElement("input");
        input.type = "checkbox";
        input.value = id;
        label.append(input, " " + id + " (вне справочника)");
        topics.append(label);
      }
      input.checked = true;
      topics.append(input.parentElement);
    }
    for (const key of ["datatype", "unit", "min_value", "max_value"]) {
      field(key).value = spec[key] ?? "";
    }
    function syncType() {
      const type = field("datatype").value;
      field("unit").disabled = type === "boolean";
      field("min_value").disabled = field("max_value").disabled = type !== "integer";
      for (const key of ["unit", "min_value", "max_value"]) {
        field(key).parentElement.hidden = field(key).disabled;
      }
    }
    field("datatype").onchange = syncType;
    syncType();
    row.querySelector("button").onclick = () => {
      row.remove();
      count();
      add.focus();
    };
    return row;
  }

  function readRows() {
    const result = Object.create(null);
    for (const row of rules.children) {
      const field = key => row.querySelector('[data-key="' + key + '"]');
      const name = field("name").value;
      if (!name.trim() || Object.hasOwn(result, name)) throw new Error("Укажите уникальные имена предикатов.");
      const spec = {
        datatype: field("datatype").value,
        functional: field("functional").checked,
        required_for_topics: [...field("required_for_topics").querySelectorAll("input:checked")].map(t => t.value)
      };
      if (!field("unit").disabled && field("unit").value.trim()) spec.unit = field("unit").value;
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
    return specs;
  }

  function render(specs) {
    rules.replaceChildren(...Object.entries(specs).map(([name, spec]) => build(name, spec)));
    count();
  }

  add.onclick = () => {
    const row = build("", {datatype: "integer", functional: true, required_for_topics: []});
    rules.append(row);
    count();
    row.querySelector("input").focus();
  };
  toggle.onclick = async () => {
    const advanced = source.disabled;
    try {
      const draft = parse();
      toggle.disabled = true;
      const specs = await apiRequest("/api/v1/rules/validate", {method: "POST", body: draft});
      if (JSON.stringify(draft) !== JSON.stringify(parse())) {
        throw new Error("Поля изменились во время проверки. Повторите переключение.");
      }
      if (advanced) source.value = JSON.stringify(specs, null, 2);
      else render(specs);
    } catch (error) {
      showError(status, error.validation || error.message || "Не удалось проверить правила.");
      return;
    } finally {
      toggle.disabled = false;
    }
    showError(status, "");
    source.disabled = document.getElementById("advanced").hidden = !advanced;
    rules.hidden = add.hidden = advanced;
    for (const row of rules.children) row.querySelector("fieldset").disabled = advanced;
    if (!advanced) rules.closest("details").open = true;
    toggle.textContent = advanced ? "Вернуться к полям" : "Изменить JSON";
    toggle.setAttribute("aria-expanded", String(advanced));
  };
  render(JSON.parse(source.value));
  return parse;
}


const policyEditor = document.getElementById("policy-form");
if (policyEditor) {
  function summarize() {
    for (const id of ["phrases", "markers"]) {
      document.getElementById(id + "-count").textContent =
        document.getElementById(id).value.split("\n").filter(line => line.trim()).length;
    }
    const n = document.getElementById("n").value;
    const seconds = document.getElementById("t_seconds").value;
    const ending = new Intl.PluralRules("ru").select(Number(seconds));
    const unit = {one: "секунду", few: "секунды", many: "секунд"}[ending] || "с";
    document.getElementById("series").textContent =
      `L4 при ${n} учитываемых отказах за ${seconds} ${unit} по одному пользователю и одной теме.`;
  }
  policyEditor.oninput = summarize;
  summarize();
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
      await apiRequest("/api/v1/rules", { method: "PUT", body: payload });
      policyStatus.textContent = "Опубликована версия политики";
      window.setTimeout(() => window.location.reload(), 800);
    } catch (error) {
      if (error.status === 409) {
        showError(policyStatus, "Политика была изменена. Публикация остановлена.");
        document.getElementById("conflict").hidden = false;
        document.getElementById("draft-copy").value = describePolicy(payload);
        const latest = document.getElementById("latest-copy");
        try {
          latest.value = describePolicy(await apiRequest("/api/v1/rules"));
        } catch {
          latest.value = "Откройте актуальные параметры по ссылке.";
        }
      } else {
        showError(policyStatus, error.validation || (error.status === 401 ? "Войдите повторно." :
          "Публикация не подтверждена. Проверьте параметры и текущую версию."));
      }
      setLoading(button, false);
    }
  });
}

setupAdmin();
