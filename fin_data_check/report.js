// 所有规则及样本已在 HTML 中，筛选仅改变可见性。
(() => {
  const rules = Array.from(document.querySelectorAll(".rule"));
  const filters = document.querySelectorAll("[data-filter]");
  const search = document.querySelector("#search");
  const toggle = document.querySelector("#toggle");
  let status = "all";
  let visible = rules;

  function updateButton() {
    toggle.disabled = visible.length === 0;
    toggle.textContent = visible.length && visible.every(r => r.open) ? "全部收起" : "全部展开";
  }

  function filter() {
    const term = search.value.trim().toLowerCase();
    visible = rules.filter(rule => {
      const text = rule.querySelector("summary").textContent + rule.querySelector(".desc").textContent;
      const matches = status === "partial" ? Number(rule.dataset.skips) > 0 :
        status === "all" || rule.dataset.status === status;
      rule.hidden = !matches || !text.toLowerCase().includes(term);
      return !rule.hidden;
    });
    document.querySelector("#empty").hidden = visible.length > 0;
    document.querySelector("#shown").textContent = "显示 " + visible.length + " / " + rules.length + " 条规则";
    updateButton();
  }

  filters.forEach(button => button.addEventListener("click", () => {
    status = button.dataset.filter;
    filters.forEach(b => b.setAttribute("aria-pressed", String(b === button)));
    filter();
  }));
  search.addEventListener("input", filter);
  rules.forEach(rule => rule.addEventListener("toggle", updateButton));
  toggle.addEventListener("click", () => {
    const expand = visible.some(r => !r.open);
    visible.forEach(r => { r.open = expand; });
    updateButton();
  });

  // 打印当前筛选的全部明细，结束后恢复原来的展开状态。
  let closed = [];
  window.addEventListener("beforeprint", () => {
    closed = visible.filter(r => !r.open);
    closed.forEach(r => { r.open = true; });
  });
  window.addEventListener("afterprint", () => closed.forEach(r => { r.open = false; }));
  document.querySelector("#print").addEventListener("click", () => window.print());
  document.querySelectorAll(".js").forEach(el => el.classList.remove("js"));
  filter();
})();
