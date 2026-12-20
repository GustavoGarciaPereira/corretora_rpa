(() => {
  document.addEventListener("htmx:configRequest", (event) => {
    const meta = document.querySelector('meta[name="csrf-token"]');
    const token = meta ? meta.getAttribute("content") || "" : "";
    const headers = event.detail?.headers;
    if (token && headers) {
      headers["X-CSRF-Token"] = token;
    }
  });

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
  let focusAfterRefreshRowId = null;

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
      const reasonField = target.dataset.reasonInput
        ? document.getElementById(target.dataset.reasonInput)
        : null;
      if (target.value === "DESCARTADA") {
        const reason = window.prompt("Descartar a pendência? Informe o motivo:");
        if (reason === null || !reason.trim()) {
          target.value = previous;
          if (reasonField instanceof HTMLInputElement) {
            reasonField.value = "";
          }
          event.preventDefault();
          event.stopImmediatePropagation();
          return;
        }
        if (reasonField instanceof HTMLInputElement) {
          reasonField.value = reason.trim();
        }
      } else {
        if (reasonField instanceof HTMLInputElement) {
          reasonField.value = "";
        }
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

  document.addEventListener("htmx:afterSwap", (event) => {
    const target = event.detail?.target;
    if (target instanceof Element && target.id === "dashboard-content") {
      const rowId = focusAfterRefreshRowId || pendingStatusRowId;
      if (!rowId) {
        return;
      }
      const refreshedRow = document.getElementById(rowId);
      const refreshedSelect = refreshedRow?.querySelector("select.status-select");
      if (refreshedSelect instanceof HTMLElement) {
        refreshedSelect.focus();
      } else {
        const undo = document.querySelector("#toast-region button");
        const fallback = document.querySelector("#filters select");
        if (undo instanceof HTMLElement) {
          undo.focus();
        } else if (fallback instanceof HTMLElement) {
          fallback.focus();
        }
      }
      focusAfterRefreshRowId = null;
      pendingStatusRowId = null;
      return;
    }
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
      focusAfterRefreshRowId = pendingStatusRowId;
      pendingStatusRowId = null;
    }
  });

  const bulkBoxes = () =>
    Array.from(document.querySelectorAll('input[name="pendency_ids"][form="bulk-form"]'));

  const syncBulkSelection = () => {
    const form = document.getElementById("bulk-form");
    if (!(form instanceof HTMLFormElement)) {
      return;
    }
    const boxes = bulkBoxes();
    const checked = boxes.filter((box) => box instanceof HTMLInputElement && box.checked);
    const selectAll = document.getElementById("bulk-select-all");
    if (selectAll instanceof HTMLInputElement) {
      selectAll.checked = boxes.length > 0 && checked.length === boxes.length;
      selectAll.indeterminate = checked.length > 0 && checked.length < boxes.length;
    }
    const apply = document.getElementById("bulk-apply");
    if (apply instanceof HTMLButtonElement) {
      apply.disabled = checked.length === 0;
    }
    const counter = document.getElementById("bulk-selected-count");
    if (counter) {
      counter.textContent =
        checked.length === 1 ? "1 selecionada" : `${checked.length} selecionadas`;
    }
  };

  document.addEventListener("change", (event) => {
    const target = event.target;
    if (!(target instanceof HTMLInputElement)) {
      return;
    }
    if (target.id === "bulk-select-all") {
      bulkBoxes().forEach((box) => {
        if (box instanceof HTMLInputElement) {
          box.checked = target.checked;
        }
      });
      syncBulkSelection();
    } else if (target.name === "pendency_ids") {
      syncBulkSelection();
    }
  });

  document.addEventListener("htmx:afterSwap", (event) => {
    const target = event.detail?.target;
    if (
      target instanceof Element &&
      (target.id === "dashboard-content" || target.closest("#dashboard-content"))
    ) {
      syncBulkSelection();
    }
  });

  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement) || form.id !== "bulk-form") {
        return;
      }
      const checked = bulkBoxes().filter(
        (box) => box instanceof HTMLInputElement && box.checked,
      );
      if (!checked.length) {
        event.preventDefault();
        event.stopImmediatePropagation();
        return;
      }
      const statusSelect = form.querySelector('select[name="workflow_status"]');
      if (!(statusSelect instanceof HTMLSelectElement)) {
        return;
      }
      const reasonInput = form.querySelector('input[name="change_reason"]');
      if (statusSelect.value === "DESCARTADA") {
        let reason = reasonInput instanceof HTMLInputElement ? reasonInput.value.trim() : "";
        if (!reason) {
          const entered = window.prompt(
            "Descartar as pendências selecionadas? Informe o motivo:",
          );
          if (entered === null || !entered.trim()) {
            event.preventDefault();
            event.stopImmediatePropagation();
            return;
          }
          reason = entered.trim();
          if (reasonInput instanceof HTMLInputElement) {
            reasonInput.value = reason;
          }
        }
      } else if (["REGULARIZADA", "VENCIDA"].includes(statusSelect.value)) {
        const label =
          statusSelect.options[statusSelect.selectedIndex]?.text || statusSelect.value;
        const count = checked.length;
        const noun = count === 1 ? "pendência" : "pendências";
        if (
          !window.confirm(
            `Alterar status de ${count} ${noun} para ${label}? A pendência sairá da fila de abertas.`,
          )
        ) {
          event.preventDefault();
          event.stopImmediatePropagation();
        }
      }
    },
    true,
  );

  syncBulkSelection();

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
