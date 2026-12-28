/* Desktop paper presentations. Text is always inserted as text, never markup. */
(function (root) {
  "use strict";
  function blocks(body) {
    const result = [];
    for (const line of String(body || "").slice(0, 8000).split(/\r?\n/)) {
      const text = line.trim();
      if (!text) continue;
      const bullet = text.match(/^(?:[-*•]|\d+[.)])\s+(.+)$/);
      const value = (bullet ? bullet[1] : text).replace(/^#{1,6}\s+/, "");
      result.push({kind: bullet ? "bullet" : "paragraph", text: value});
    }
    return result;
  }

  function wrap(body, limit) {
    return blocks(body).flatMap(block => {
      const text = (block.kind === "bullet" ? "• " : "") + block.text;
      return text.match(new RegExp(`.{1,${limit}}(?:\\s|$)|.{1,${limit}}`, "g"))?.map(s => s.trim()) || [];
    });
  }
  function exportCanvas(canvas, title, body) {
    if (!body.trim()) return canvas;
    const output = document.createElement("canvas");
    const width = Math.max(320, canvas.width);
    const scale = width / 480;
    const lines = wrap(body, 49);
    const header = Math.ceil((65 + lines.length * 20) * scale);
    output.width = width;
    output.height = Math.min(16000, header + canvas.height);
    const ctx = output.getContext("2d");
    ctx.fillStyle = "#f9faf4"; ctx.fillRect(0, 0, width, output.height);
    ctx.fillStyle = "#253247"; ctx.font = `600 ${20 * scale}px Segoe UI`;
    ctx.fillText(title.slice(0, 120), 16 * scale, 28 * scale, width - 32 * scale);
    ctx.font = `${14 * scale}px Segoe UI`;
    lines.forEach((line, index) => ctx.fillText(line, 16 * scale, (52 + index * 20) * scale, width - 32 * scale));
    if (header < output.height) ctx.drawImage(canvas, 0, header, width, canvas.height);
    return output;
  }
  function exportSvg(svg, title, body, width, height) {
    if (!body.trim()) return svg;
    const escape = value => String(value).replace(/[&<>"']/g, c => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&apos;"})[c]);
    const lines = wrap(body, Math.max(16, Math.floor((width - 32) / 8)));
    const header = 58 + lines.length * 20;
    const text = lines.map((line, i) => `<text x="16" y="${48 + i * 20}" font-size="14">${escape(line)}</text>`).join("");
    return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${header + height}" viewBox="0 0 ${width} ${header + height}"><rect width="100%" height="100%" fill="#f9faf4"/><g fill="#253247" font-family="Segoe UI, sans-serif"><text x="16" y="27" font-size="20" font-weight="600">${escape(title)}</text>${text}</g><g transform="translate(0 ${header})">${svg}</g></svg>`;
  }

  function render(doc, card, svgTools, progress = null) {
    const element = (tag, cls, text) => {
      const node = doc.createElement(tag);
      if (cls) node.className = cls;
      if (text != null) node.textContent = text;
      return node;
    };
    const paper = element("main", "paper-sheet");
    const heading = element("h1", "paper-title", String(card.title || "Helpie answer").slice(0, 120));
    paper.appendChild(heading);
    let list = null;
    for (const block of blocks(card.body)) {
      if (block.kind === "bullet") {
        if (!list) { list = element("ul", "paper-bullets"); paper.appendChild(list); }
        list.appendChild(element("li", "", block.text));
      } else {
        list = null;
        paper.appendChild(element("p", "paper-paragraph", block.text));
      }
    }
    const items = Array.isArray(card.visual_items) ? card.visual_items.slice(0, 3) : [];
    const scenes = [];
    for (const [index, item] of items.entries()) {
      if (item.kind === "math_lesson") {
        const lesson = element("section", "math-lesson");
        lesson.setAttribute("aria-label", "Step-by-step solution");
        const problem = element("div", "math-problem");
        problem.appendChild(element("span", "math-answer-label", "Problem"));
        problem.appendChild(element("div", "math-step-equation", String(item.geometry_request || item.expression || "").slice(0, 240)));
        lesson.appendChild(problem);
        const steps = Array.isArray(item.steps) ? item.steps.slice(0, 8) : [];
        const rows = [];
        for (const [number, step] of steps.entries()) {
          const row = element("div", "math-step");
          row.appendChild(element("span", "math-step-number", String(number + 1)));
          const content = element("div", "math-step-content");
          content.appendChild(element("div", "math-step-equation", String(step.equation || "").slice(0, 240)));
          content.appendChild(element("p", "math-step-why", String(step.why || "").slice(0, 240)));
          row.appendChild(content);
          lesson.appendChild(row);
          rows.push(row);
        }
        const answer = element("div", "math-answer");
        answer.appendChild(element("span", "math-answer-label", "Answer"));
        answer.appendChild(element("strong", "math-step-equation",
          String(item.answer || "").slice(0, 240) + (item.geometry_request && item.area_unit ? " " + String(item.area_unit).slice(0, 24) : "")));
        const check = element("p", "math-check", "Check · " + String(item.check || "").slice(0, 300));
        lesson.append(answer, check);
        lesson.setSpeechProgress = state => {
          const count = typeof state?.step_count === "number" ? state.step_count : steps.length + 2;
          rows.forEach((row, i) => { row.hidden = i >= count; });
          answer.hidden = count <= steps.length;
          check.hidden = count <= steps.length + 1;
          const current = count > steps.length + 1 ? check
            : count > steps.length ? answer : rows[count - 1];
          if (current && lesson.followSpeech && current.isConnected) {
            current.scrollIntoView?.({block:"nearest", behavior:"instant"});
          }
        };
        lesson.followSpeech = true;
        lesson.setSpeechProgress(null);
        scenes.push([index, lesson]);
        paper.appendChild(lesson);
      } else if (item.kind === "scene2d") {
        const scene = root.HelpieNote2d?.mount(doc, item.scene)
          || element("p", "paper-paragraph", "This diagram could not be displayed.");
        scenes.push([index, scene]); paper.appendChild(scene);
      } else if (item.kind === "scene3d") {
        const scene = root.HelpieNote3d?.mount(doc, item.scene);
        if (scene) scenes.push([index, scene]);
        paper.appendChild(scene || element("p", "paper-paragraph", "This 3D illustration could not be displayed."));
      } else if (item.kind === "equation") {
        paper.appendChild(element("div", "paper-equation", String(item.text || "").slice(0, 120)));
      } else if (["graph", "geometry"].includes(item.kind)) {
        const figure = element("figure", "paper-figure");
        const normalized = {...item, x: .07, y: .13, width: .86, height: .77};
        const source = svgTools.build([normalized], [], 400, 240);
        const parsed = new DOMParser().parseFromString(source, "image/svg+xml");
        const svg = parsed.documentElement;
        if (svg.localName !== "svg" || parsed.querySelector("parsererror")) continue;
        svg.removeAttribute("aria-labelledby");
        svg.setAttribute("aria-label", item.kind === "graph" ? `Graph of ${item.expression || "function"}` : "Geometry diagram");
        const math = items.find(entry => entry.kind === "math_lesson");
        if (item.kind === "graph" && !item.y_range && Number.isFinite(math?.plot_zero_y)
            && math.plot_zero_y >= 0 && math.plot_zero_y <= 1 && doc.createElementNS) {
          const x = (.07 + .86 * .5) * 400;
          const y = (.13 + .77 * math.plot_zero_y) * 240;
          for (const coordinates of [
            {x1:x, y1:.13 * 240, x2:x, y2:.90 * 240},
            {x1:.07 * 400, y1:y, x2:.93 * 400, y2:y}
          ]) {
            const axis = doc.createElementNS("http://www.w3.org/2000/svg", "line");
            for (const [key, value] of Object.entries(coordinates)) axis.setAttribute(key, String(value));
            axis.setAttribute("stroke", "#d9e6f1");
            axis.setAttribute("stroke-width", "1");
            axis.setAttribute("stroke-dasharray", "3 3");
            svg.appendChild(axis);
          }
        }
        figure.appendChild(doc.importNode(svg, true));
        if (item.kind === "graph" && items.some(entry => entry.kind === "math_lesson")) {
          figure.appendChild(element("figcaption", "math-graph-caption",
            "x runs from −5 to 5. The vertical scale fits the curve."));
        }
        paper.appendChild(figure);
      }
    }
    if (Array.isArray(card.strokes) && card.strokes.length) {
      const figure = element("figure", "paper-figure");
      const source = svgTools.build([], card.strokes, 400, 240);
      const parsed = new DOMParser().parseFromString(source, "image/svg+xml");
      if (parsed.documentElement.localName === "svg") {
        parsed.documentElement.removeAttribute("aria-labelledby");
        parsed.documentElement.setAttribute("aria-label", "Note drawing");
        figure.appendChild(doc.importNode(parsed.documentElement, true));
        paper.appendChild(figure);
      }
    }
    let revision = -1;
    let lessonControls = null;
    paper.setLessonControls = (state, send, silent = false) => {
      if (!lessonControls && state) {
        const entry = scenes.find(([, scene]) => scene.className === "math-lesson");
        const item = items.find(item => item.kind === "math_lesson");
        if (entry && item && root.HelpieLessonControls) {
          lessonControls = root.HelpieLessonControls.mountLessonControls(doc, item, send);
          entry[1].insertBefore(lessonControls.node, entry[1].firstChild);
        }
      }
      lessonControls?.update(state, silent);
    };
    paper.setLessonPosition = state => {
      const entry = scenes.find(([, scene]) => scene.className === "math-lesson");
      if (entry) entry[1].setSpeechProgress(state.mode === "done" ? null : {step_count:state.index + 1});
      if (items.some(item => item.kind === "math_lesson" && item.geometry_request)) {
        for (const [index, scene] of scenes) {
          if (items[index].kind === "scene2d")
            scene.setSpeechProgress?.(state.mode === "done" ? null : {step_count:state.index + 1});
        }
      }
    };
    paper.setSpeechProgress = value => {
      if (value && value.revision === revision) return;
      revision = value?.revision ?? -1;
      for (const [index, scene] of scenes) {
        const state = value?.scenes?.[index];
        scene.hidden = state ? state.visible === false : false;
        if (scene.hidden) scene.setSceneVisible?.(false);
        scene.setSpeechProgress?.(state || null);
        if (!scene.hidden) scene.setSceneVisible?.(true);
      }
    };
    paper.setScenesVisible = visible => {
      for (const [, scene] of scenes) scene.setSceneVisible?.(visible && !scene.hidden);
    };
    paper.disposeScenes = () => {
      for (const [, scene] of scenes) scene.disposeScene?.();
    };
    if (progress) paper.setSpeechProgress(progress);
    return paper;
  }

  async function start(id, request, doc = document) {
    doc.documentElement.classList.add("paper-mode");
    doc.body.classList.add("paper-mode");
    const toolbar = doc.createElement("header");
    toolbar.className = "paper-toolbar";
    const brand = doc.createElement("span");
    brand.textContent = "Helpie Paper";
    toolbar.appendChild(brand);
    const save = doc.createElement("button");
    save.type = "button"; save.textContent = "Save to notebook";
    const rememberLabel = doc.createElement("label");
    const remember = doc.createElement("input");
    remember.type = "checkbox";
    const rememberText = doc.createElement("span");
    rememberText.textContent = " Remember this lesson in this chat";
    rememberLabel.append(remember, rememberText);
    rememberLabel.hidden = true;
    const close = doc.createElement("button");
    close.type = "button"; close.textContent = "Close";
    const status = doc.createElement("div");
    status.className = "paper-status"; status.setAttribute("role", "status");
    toolbar.append(save, rememberLabel, close);
    doc.body.appendChild(toolbar);
    doc.body.appendChild(status);
    let card, paper, pollTimer, poll, closed = false, controlGeneration = 0;
    let stopPresentation;
    let followSpeech = true;
    let silentReview = false, hadLesson = false;
    const schedulePoll = () => {
      clearTimeout(pollTimer);
      if (!closed && poll) pollTimer = setTimeout(poll, 180);
    };
    const control = async (command, lesson) => {
      controlGeneration++;
      clearTimeout(pollTimer);
      try {
        const result = await request("/api/lesson/control", {method:"POST", body:JSON.stringify({
          card_id:id, epoch:lesson.epoch, command
        })});
        if (closed) return null;
        silentReview = false;
        if (result.lesson.mode === "stop") {
          paper.setSpeechProgress(null);
          paper.setLessonControls(null, control);
        } else {
          paper.setLessonPosition(result.lesson);
          schedulePoll();
        }
        return result.lesson;
      } catch (error) {
        if (!closed) schedulePoll();
        throw error;
      }
    };
    const pauseFollowing = () => { followSpeech = false; };
    doc.addEventListener("wheel", pauseFollowing, {passive:true});
    doc.addEventListener("touchstart", pauseFollowing, {passive:true});
    doc.addEventListener("pointerdown", event => {
      if (event.target === doc.documentElement || event.target === doc.body) pauseFollowing();
    });
    doc.addEventListener("keydown", event => {
      if (["PageUp", "PageDown", "Home", "End", "ArrowUp", "ArrowDown"].includes(event.key)) pauseFollowing();
    });
    doc.addEventListener("scroll", () => {
      const scrolling = doc.scrollingElement;
      if (scrolling && scrolling.scrollHeight - scrolling.scrollTop - scrolling.clientHeight < 36) {
        followSpeech = true;
      }
    }, {passive:true});
    save.disabled = true;
    close.onclick = async () => {
      closed = true;
      clearTimeout(pollTimer);
      paper?.setScenesVisible(false);
      try {
        await request("/api/note-cards/close", {method:"POST", body:JSON.stringify({id})});
        paper?.disposeScenes();
      }
      catch (_) {
        closed = false; paper?.setScenesVisible(true);
        status.textContent = "Could not close this card. Use the window close button.";
      }
    };
    doc.defaultView?.addEventListener("pagehide", () => {
      closed = true; clearTimeout(pollTimer); paper?.disposeScenes(); stopPresentation?.();
    });
    doc.addEventListener("keydown", event => { if (event.key === "Escape") close.click(); });
    try {
      const response = await request("/api/note-cards/" + encodeURIComponent(id));
      card = response.card;
      stopPresentation = root.HelpieReduceMotion?.watchPresentation(doc, response.teaching_v1);
      rememberLabel.hidden = !response.can_remember;
      paper = render(doc, card, root.HelpieNoteSvg, response.progress);
      doc.body.insertBefore(paper, status);
      silentReview = !!response.lesson && response.lesson.mode === "pause" && response.lesson.index === 0;
      const initialEpoch = response.lesson?.epoch;
      hadLesson = !!response.lesson;
      paper.setLessonControls(response.lesson, control, silentReview);
      if (silentReview) paper.setSpeechProgress(null);
      poll = async () => {
        if (closed) return;
        const generation = controlGeneration;
        try {
          const result = await request("/api/note-cards/" + encodeURIComponent(id) + "/progress");
          if (closed || generation !== controlGeneration) return;
          for (const lesson of paper.querySelectorAll(".math-lesson")) lesson.followSpeech = followSpeech;
          if (result.lesson?.epoch !== initialEpoch) silentReview = false;
          if (hadLesson && !result.lesson) {
            silentReview = false;
            paper.setSpeechProgress(null);
          } else if (!silentReview) paper.setSpeechProgress(result.progress);
          hadLesson = !!result.lesson;
          paper.setLessonControls(result.lesson, control, silentReview);
          if (result.lesson || (result.progress && !result.progress.done)) schedulePoll();
        } catch (_) {
          if (!closed && !paper.querySelector(".math-lesson")) paper.setSpeechProgress(null);
          if (!closed && hadLesson) schedulePoll();
        }
      };
      if (response.lesson || (response.progress && !response.progress.done)) schedulePoll();
      save.disabled = false;
      save.onclick = async () => {
        save.disabled = true;
        try {
          const result = await request("/api/visual-notes/save", {method:"POST", body:JSON.stringify({
            id:card.note_id || "", title:card.title, body:card.body,
            strokes:card.strokes, visual_items:card.visual_items, card_id:id,
            remember_lesson:!rememberLabel.hidden && remember.checked
          })});
          card.note_id = result.note.id;
          remember.checked = false;
          status.textContent = result.note.lesson_linked === false
            ? "Saved to your notebook. The chat link could not be saved."
            : "Saved to your notebook.";
        } catch (_) { status.textContent = "Could not save this card. Please try again."; }
        finally { save.disabled = false; }
      };
    } catch (_) { status.textContent = "This paper card is no longer available."; }
  }
  const api = {blocks, render, start, exportCanvas, exportSvg};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HelpiePaper = api;
})(globalThis);
