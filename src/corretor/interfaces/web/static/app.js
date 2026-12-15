(() => {
  document.addEventListener(
    "submit",
    (event) => {
      const target = event.target;
      if (!(target instanceof Element)) {
        return;
      }
      const form = target.closest("form[data-confirm]");
      if (!form) {
        return;
      }
      const message = form.getAttribute("data-confirm") || "Confirmar ação?";
      if (!window.confirm(message)) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    },
    true,
  );

  let pendingStatusRowId = null;

  document.addEventListener("focusin", (event) => {
    const target = event.target;
    if (target instanceof HTMLSelectElement && target.matches("select.status-select")) {
      target.dataset.previousValue = target.value;
    }
  });

  document.addEventListener(
    "change",
    (event) => {
      const target = event.target;
      if (!(target instanceof HTMLSelectElement) || !target.matches("select.status-select")) {
        return;
      }
      const closing = (target.dataset.closingStatuses || "").split(",").filter(Boolean);
      const previous = target.dataset.previousValue || "";
      if (closing.includes(target.value)) {
        const label = target.options[target.selectedIndex]?.text || target.value;
        const template = target.dataset.confirmClosing || "Alterar status para {status}?";
        if (!window.confirm(template.replace("{status}", label))) {
          target.value = previous;
          event.preventDefault();
          event.stopImmediatePropagation();
          return;
        }
      }
      target.dataset.previousValue = target.value;
    },
    true,
  );

  document.addEventListener("htmx:beforeRequest", (event) => {
    const elt = event.detail?.elt;
    if (!(elt instanceof Element)) {
      return;
    }
    const select = elt.matches("select.status-select") ? elt : elt.querySelector("select.status-select");
    if (select) {
      const row = select.closest("tr[id^='pendency-']");
      pendingStatusRowId = row ? row.id : null;
      return;
    }
    const trigger = elt.closest("[data-status-row]");
    if (trigger) {
      pendingStatusRowId = trigger.dataset.statusRow || null;
    }
  });

  document.addEventListener("htmx:afterSwap", () => {
    if (!pendingStatusRowId) {
      return;
    }
    const row = document.getElementById(pendingStatusRowId);
    if (!row) {
      return;
    }
    const select = row.querySelector("select.status-select");
    if (select instanceof HTMLElement) {
      select.focus();
      pendingStatusRowId = null;
    }
  });

  const dirtyForms = new Set();
  document.querySelectorAll("form[data-dirty-check]").forEach((form) => {
    const state = () => new URLSearchParams(new FormData(form)).toString();
    const initial = state();
    const warning = form.querySelector(".unsaved-warning");
    const update = () => {
      const dirty = state() !== initial;
      if (dirty) {
        dirtyForms.add(form);
      } else {
        dirtyForms.delete(form);
      }
      if (warning) {
        warning.hidden = !dirty;
      }
    };
    form.addEventListener("input", update);
    form.addEventListener("change", update);
    form.addEventListener("submit", () => {
      dirtyForms.delete(form);
      if (warning) {
        warning.hidden = true;
      }
    });
  });

  window.addEventListener("beforeunload", (event) => {
    if (dirtyForms.size > 0) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  const statusSelect = document.getElementById("workflow_status");
  const reasonField = document.getElementById("change_reason");
  if (statusSelect instanceof HTMLSelectElement && reasonField instanceof HTMLTextAreaElement) {
    const help = document.getElementById("change-reason-help");
    const syncReason = () => {
      const required = statusSelect.value === "DESCARTADA";
      reasonField.required = required;
      if (help) {
        help.textContent = required
          ? "Obrigatório ao descartar a pendência."
          : "Opcional; fica registrado no histórico.";
      }
    };
    syncReason();
    statusSelect.addEventListener("change", syncReason);
  }
})();
