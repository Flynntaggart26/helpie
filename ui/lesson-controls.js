/* Commands and controls for the currently presented math lesson. */
(function (root) {
  "use strict";
  function lessonCommand(text) {
    const value = String(text || "").trim().toLocaleLowerCase("tr-TR")
      .replace(/[.!?]+$/u, "").trim();
    const commands = [
      ["explain", /^(?:explain (?:this|the current) step(?: again)?|explain (?:it|that) again|why (?:this|that|does that happen)|burayı anlamadım|(?:bu|şu|mevcut) adımı (?:tekrar )?(?:açıkla|açıklar mısın)|(?:tekrar|yeniden) açıkla(?:r mısın)?|neden (?:böyle|bu şekilde))$/u],
      ["pause", /^(?:pause|pause lesson|duraklat|dersi duraklat)$/u],
      ["play", /^(?:resume|continue|resume lesson|devam et|derse devam et)$/u],
      ["back", /^(?:back|previous step|go back|geri dön|önceki adım)$/u],
      ["replay", /^(?:replay|replay step|repeat this step|tekrar oynat|bu adımı tekrarla)$/u],
      ["stop", /^(?:stop lesson|end lesson|dersi bitir|dersi durdur)$/u]
    ];
    // English casing is independent of Turkish dotted and dotless I.
    const english = String(text || "").trim().toLowerCase().replace(/[.!?]+$/u, "").trim();
    return commands.find(([, pattern]) => pattern.test(value) || pattern.test(english))?.[0] || null;
  }

  function explanation(item, index) {
    const steps = Array.isArray(item.steps) ? item.steps : [];
    const step = steps[index];
    if (step) return String(step.equation || "") + " · " + String(step.why || "");
    if (index === steps.length) return "Answer · " + String(item.answer || "");
    return "Check · " + String(item.check || "");
  }

  function mountLessonControls(doc, item, send) {
    const make = (tag, cls, text) => {
      const node = doc.createElement(tag);
      if (cls) node.className = cls;
      if (text) node.textContent = text;
      return node;
    };
    const node = make("div", "lesson-controls");
    const progress = make("span", "lesson-progress");
    progress.setAttribute("aria-live", "polite");
    const buttons = make("div", "lesson-buttons");
    const detail = make("p", "lesson-explanation");
    detail.setAttribute("role", "status");
    node.append(progress, buttons, detail);
    let state = null, pending = false, silent = false;
    const controls = {};
    const update = (next, silentCard = false) => {
      state = next;
      silent = silentCard;
      node.hidden = !state || state.mode === "stop";
      if (!state) return;
      progress.textContent = "Step " + (state.index + 1) + " of " + state.total;
      controls.toggle.textContent = state.mode === "play" ? "Pause" : "Resume";
      controls.back.setAttribute("aria-disabled", String(pending || (state.index <= 0 && !silent)));
      for (const button of Object.values(controls)) {
        if (button !== controls.back) button.setAttribute("aria-disabled", String(pending));
      }
    };
    const command = async cmd => {
      if (!state || pending || state.mode === "stop" || (cmd === "back" && state.index <= 0 && !silent)) return;
      const current = state;
      if (cmd === "explain") detail.textContent = explanation(item, current.index);
      else detail.textContent = "";
      pending = true;
      update(state);
      try {
        // Explanation pauses playback and uses the already verified step locally.
        const next = await send(cmd, current);
        if (cmd === "explain" && next?.explanation) detail.textContent = next.explanation;
        if (next) update(next);
      } catch (_) {
        if (cmd !== "explain") detail.textContent = "Could not update the lesson. Please try again.";
      } finally {
        pending = false;
        update(state);
      }
    };
    for (const [key, label] of [["back","Back"],["toggle","Pause"],["replay","Replay"],["explain","Explain"],["stop","Stop"]]) {
      const button = make("button", "", label);
      button.type = "button";
      controls[key] = button;
      button.addEventListener("click", () => command(key === "toggle" ? (state?.mode === "play" ? "pause" : "play") : key));
      buttons.appendChild(button);
    }
    update(null);
    return {node, update, command};
  }
  const api = {lessonCommand, mountLessonControls};
  root.HelpieLessonCommand = lessonCommand;
  root.HelpieLessonControls = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(globalThis);
