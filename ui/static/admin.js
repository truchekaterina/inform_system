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
