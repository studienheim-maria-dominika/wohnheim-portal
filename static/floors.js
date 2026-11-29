// Floors (Etagen): rota editor and swap page.
(() => {
  "use strict";

  // Rota editor: typing the number of rooms opens that many lines at once.
  // Same number as the current rota: lines keep the current order. New number: empty lines (fill in from scratch).
  const countForm = document.getElementById("kd-count-form");
  const lines = document.getElementById("kd-lines");
  if (countForm && lines) {
    const input = countForm.querySelector('input[name="n"]');
    const hint = document.getElementById("kd-line-hint");
    const current = JSON.parse(input.dataset.names || "[]");
    const okBtn = countForm.querySelector(".kd-count-btn");
    if (okBtn) okBtn.hidden = true;
    const build = () => {
      const n = parseInt(input.value, 10);
      if (!(n >= 1 && n <= 40)) return;
      const same = n === current.length;
      lines.innerHTML = "";
      for (let i = 0; i < n; i++) {
        const label = document.createElement("label");
        label.className = "kd-line";
        const num = document.createElement("span");
        num.textContent = (i + 1) + ".";
        const field = document.createElement("input");
        field.name = "names";
        field.maxLength = 30;
        field.required = true;
        field.setAttribute("list", "kd-known");
        field.setAttribute("aria-label", (hint.dataset.room || "Room {n}").replace("{n}", i + 1));
        if (same) field.value = current[i];
        label.append(num, field);
        lines.appendChild(label);
      }
      if (hint && current.length) hint.textContent = same ? hint.dataset.same : hint.dataset.new;
    };
    input.addEventListener("input", build);
    countForm.addEventListener("submit", e => { e.preventDefault(); build(); });
  }

  // Swap page: one month at a time; the arrows switch months. All months are in the same form,
  // so days picked in different months stay picked. The line below counts them.
  const picker = document.querySelector(".kd-picker");
  if (picker) {
    const months = Array.from(picker.querySelectorAll(".kd-pick-month"));
    const show = i => months.forEach((m, k) => { m.hidden = k !== i; });
    const start = months.findIndex(m => m.hasAttribute("data-show"));
    show(start >= 0 ? start : 0);
    picker.addEventListener("click", e => {
      const btn = e.target.closest("button[data-go]");
      if (btn) show(parseInt(btn.dataset.go, 10));
    });
    const count = document.querySelector(".kd-picked");
    const update = () => {
      const n = picker.querySelectorAll('input[name="days"]:checked').length;
      count.textContent = n === 0 ? "" : (n === 1 ? count.dataset.one : count.dataset.many.replace("{n}", n));
    };
    picker.addEventListener("change", update);
    update();
  }

  // Preview: changing who starts updates the preview right away.
  const first = document.querySelector("select.kd-first");
  if (first) {
    const refresh = first.form.querySelector(".kd-refresh");
    if (refresh) {
      refresh.hidden = true;
      first.addEventListener("change", () => refresh.click());
    }
  }
})();
