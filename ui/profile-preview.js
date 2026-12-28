/* Learning preferences affect presentation only. */
(function (root) {
  "use strict";
  const options = {
    level: ["standard", "beginner", "advanced"],
    detail: ["guided", "brief"],
    paper: ["lined", "sticky"],
    motion: ["system", "reduced"]
  };
  function normalize(raw) {
    return Object.fromEntries(Object.entries(options).map(([key, values]) =>
      [key, values.includes(raw?.[key]) ? raw[key] : values[0]]));
  }
  function reduceMotion(mode, system) {
    return mode === "reduced" || !!system;
  }
  function applyPresentation(doc, raw, system) {
    const profile = normalize(raw);
    doc.documentElement.dataset.paper = profile.paper;
    doc.documentElement.classList.toggle("helpie-reduced-motion", reduceMotion(profile.motion, system));
  }
  function watchPresentation(doc, raw) {
    const media = doc.defaultView?.matchMedia?.("(prefers-reduced-motion: reduce)");
    const update = () => applyPresentation(doc, raw, !!media?.matches);
    update();
    media?.addEventListener?.("change", update);
    return () => media?.removeEventListener?.("change", update);
  }
  function mount(doc) {
    const media = doc.defaultView?.matchMedia?.("(prefers-reduced-motion: reduce)");
    const buttons = Array.from(doc.querySelectorAll("[data-learning-field]"));
    const preview = doc.getElementById("learning-preview");
    let saved = normalize(), draft = normalize();
    function draw() {
      for (const button of buttons) {
        button.setAttribute("aria-pressed", String(draft[button.dataset.learningField] === button.dataset.value));
      }
      preview.dataset.paper = draft.paper;
      preview.dataset.motion = reduceMotion(draft.motion, !!media?.matches) ? "reduced" : "full";
      preview.dataset.level = draft.level;
      preview.dataset.detail = draft.detail;
      const example = doc.getElementById("learning-example");
      if (example) example.textContent = draft.level === "beginner"
        ? "Subtract 3 from both sides to keep the equation balanced."
        : draft.level === "advanced" ? "Isolate the variable term." : "Subtract 3 from both sides.";
      const detail = doc.getElementById("learning-example-detail");
      if (detail) detail.hidden = draft.detail === "brief";
    }
    function updateSystem() {
      applyPresentation(doc, saved, !!media?.matches);
      draw();
    }
    function load(raw) {
      saved = normalize(raw);
      draft = {...saved};
      updateSystem();
    }
    function cancel() { draft = {...saved}; draw(); }
    function reset() { draft = normalize(); draw(); }
    for (const button of buttons) {
      button.addEventListener("click", () => {
        const {learningField:field, value} = button.dataset;
        if (Object.hasOwn(options, field) && options[field].includes(value)) {
          draft[field] = value;
          draw();
        }
      });
    }
    doc.getElementById("learning-cancel").addEventListener("click", cancel);
    doc.getElementById("learning-reset").addEventListener("click", reset);
    media?.addEventListener?.("change", updateSystem);
    updateSystem();
    return {load, cancel, reset, value:() => ({...draft})};
  }
  const api = {reduceMotion, normalize, applyPresentation, watchPresentation, mount};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HelpieReduceMotion = api;
})(globalThis);
