from __future__ import annotations

from typing import Any

from .backend_client import BackendClient


OBSERVATION_SCRIPT = """
(() => {
  if (window.__brokerflowObservationInstalled) return;
  window.__brokerflowObservationInstalled = true;
  window.__brokerflowObservationEvents = [];

  function cssEscape(value) {
    if (window.CSS && window.CSS.escape) return window.CSS.escape(value);
    return String(value).replace(/[^a-zA-Z0-9_-]/g, "\\\\$&");
  }

  function labelFor(el) {
    if (!el) return "";
    if (el.labels && el.labels.length) return Array.from(el.labels).map((label) => label.innerText.trim()).filter(Boolean).join(" ");
    if (el.getAttribute("aria-label")) return el.getAttribute("aria-label");
    if (el.getAttribute("placeholder")) return el.getAttribute("placeholder");
    const id = el.getAttribute("id");
    if (id) {
      const label = document.querySelector(`label[for="${cssEscape(id)}"]`);
      if (label) return label.innerText.trim();
    }
    return "";
  }

  function selectorsFor(el) {
    const selectors = [];
    const tag = el.tagName.toLowerCase();
    const label = labelFor(el);
    if (label) selectors.push({ strategy: "label", value: label, priority: 1 });
    if (el.getAttribute("role") && label) selectors.push({ strategy: "role", value: `${el.getAttribute("role")}:${label}`, priority: 2 });
    if (el.id) selectors.push({ strategy: "css", value: `#${cssEscape(el.id)}`, priority: 3 });
    if (el.name) selectors.push({ strategy: "css", value: `${tag}[name="${cssEscape(el.name)}"]`, priority: 4 });
    const stable = ["data-testid", "data-test", "data-cy", "aria-controls"].find((attr) => el.getAttribute(attr));
    if (stable) selectors.push({ strategy: "css", value: `[${stable}="${cssEscape(el.getAttribute(stable))}"]`, priority: 5 });
    return selectors;
  }

  function fieldType(el) {
    const tag = el.tagName.toLowerCase();
    if (tag === "select") return "select";
    if (tag === "button" || el.getAttribute("role") === "button") return "button";
    if (tag === "input") {
      const type = (el.getAttribute("type") || "text").toLowerCase();
      if (["checkbox", "date", "file"].includes(type)) return type;
      return "text";
    }
    if (el.getAttribute("role") === "combobox" || el.getAttribute("aria-haspopup") === "listbox") return "select";
    return "text";
  }

  function eventType(el, browserEventType) {
    const type = fieldType(el);
    if (type === "button" && browserEventType === "click") return /submit|generate|quote|download/i.test(el.innerText || "") ? "click_submit" : "click";
    return browserEventType === "change" || browserEventType === "input" ? "fill" : "click";
  }

  function capture(event) {
    const el = event.target;
    if (!el || !el.tagName) return;
    const selectors = selectorsFor(el);
    if (!selectors.length) return;
    window.__brokerflowObservationEvents.push({
      eventType: eventType(el, event.type),
      step: "manual_observation",
      url: location.href,
      fieldLabel: labelFor(el) || (el.innerText || "").trim().slice(0, 120),
      fieldType: fieldType(el),
      selectorCandidates: selectors,
      valueSample: fieldType(el) === "button" ? "" : String(el.value || ""),
      frameIndex: window === window.top ? 0 : -1
    });
  }

  document.addEventListener("change", capture, true);
  document.addEventListener("input", capture, true);
  document.addEventListener("click", capture, true);
})();
"""


async def install_observation_recorder(page) -> None:
    await page.add_init_script(OBSERVATION_SCRIPT)
    await page.evaluate(OBSERVATION_SCRIPT)


async def flush_observation_events(page, backend: BackendClient, session_id: str) -> dict[str, Any]:
    events = await page.evaluate(
        """() => {
            const events = window.__brokerflowObservationEvents || [];
            window.__brokerflowObservationEvents = [];
            return events;
        }"""
    )
    if not events:
        return {"data": []}
    return backend.record_observation_events(session_id, events)
