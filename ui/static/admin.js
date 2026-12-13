"use strict";

const filters = document.getElementById("filters");
if (filters) {
  const rows = [...document.querySelectorAll("#versions tr")];
  const [query, source, topic, state] = filters.querySelectorAll("input,select");
  function applyFilters() {
    const term = query.value.trim().toLocaleLowerCase("ru");
    let count = 0;
    for (const row of rows) {
      const data = row.dataset;
      row.hidden = !row.cells[0].textContent.toLocaleLowerCase("ru").includes(term)
        || Boolean(source.value && source.value !== data.source)
        || Boolean(topic.value && topic.value !== data.topic)
        || Boolean(state.value && ![data.trust, data.index].includes(state.value));
      if (!row.hidden) count++;
    }
    document.getElementById("matches").textContent = count + " из " + rows.length;
    document.getElementById("empty").hidden = count !== 0;
  }
  filters.addEventListener("input", applyFilters);
  window.addEventListener("pageshow", applyFilters);
  document.getElementById("reset").addEventListener("click", () => {
    for (const field of [query, source, topic, state]) field.value = "";
    applyFilters();
    query.focus();
  });
}

const loading = document.getElementById("loading");
window.addEventListener("pageshow", () => { loading.hidden = true; });
document.addEventListener("click", event => {
  if (event.target.closest("a") && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
    loading.hidden = false;
  }
});
