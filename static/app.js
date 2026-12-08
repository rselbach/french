(() => {
  const STORAGE_KEY = "qc_french_recent_v1";
  const MAX_RECENT = 12;
  const BASE_PATH = (
    document.querySelector('meta[name="app-base-path"]')?.getAttribute("content") || ""
  ).replace(/\/+$/, "");

  const MODE_LABELS = {
    default: "Québécois",
    formal: "Formal",
    meta: "Meta",
  };

  const MODE_SHORT_TAGS = {
    default: "QC",
    formal: "Formal",
    meta: "Meta",
  };

  const inputEl = document.getElementById("sourceInput");
  const outputEl = document.getElementById("outputBody");
  const charCountEl = document.getElementById("charCount");
  const clearBtn = document.getElementById("clearBtn");
  const splitWrap = document.getElementById("splitWrap");
  const splitBtn = document.getElementById("splitBtn");
  const translateBtn = document.getElementById("translateBtn");
  const translateLabel = document.getElementById("translateLabel");
  const menuToggle = document.getElementById("menuToggle");
  const modeMenu = document.getElementById("modeMenu");
  const menuItems = Array.from(modeMenu.querySelectorAll(".menu-item"));
  const modePill = document.getElementById("modePill");
  const modePillLabel = document.getElementById("modePillLabel");
  const retryBtn = document.getElementById("retryBtn");
  const copyBtn = document.getElementById("copyBtn");
  const copyIcon = document.getElementById("copyIcon");
  const checkIcon = document.getElementById("checkIcon");
  const copyLabel = document.getElementById("copyLabel");
  const statusText = document.getElementById("statusText");
  const recentSection = document.getElementById("recentSection");
  const recentList = document.getElementById("recentList");
  const clearHistoryBtn = document.getElementById("clearHistoryBtn");

  let activeController = null;
  let lastMode = "default";
  let currentOutput = "";
  let copyTimer = null;
  let recentItems = loadRecent();

  // Platform-appropriate keyboard shortcut labels.
  const isMac = /Mac|iPhone|iPad|iPod/i.test(
    navigator.userAgentData?.platform || navigator.platform || navigator.userAgent
  );
  if (!isMac) {
    document.getElementById("kbdDefault").textContent = "Ctrl↵";
    document.getElementById("kbdFormal").textContent = "Ctrl⇧↵";
    document.getElementById("kbdMeta").textContent = "Alt↵";
    document.getElementById("kbdCopy").textContent = "Ctrl⇧C";
  }

  function autoSizeInput() {
    inputEl.style.height = "auto";
    inputEl.style.height = `${Math.max(200, Math.min(inputEl.scrollHeight, 460))}px`;
  }

  function updateInputMeta() {
    const len = inputEl.value.length;
    charCountEl.textContent = len === 1 ? "1 char" : `${len} chars`;
    clearBtn.hidden = len === 0;
    autoSizeInput();
  }

  function setModeBadge(mode) {
    modePill.dataset.mode = mode;
    modePillLabel.textContent = MODE_LABELS[mode] || MODE_LABELS.default;
  }

  function setOutputState({ text = "", empty = false, error = false, streaming = false }) {
    currentOutput = empty || error ? "" : text;
    outputEl.textContent = empty ? "Translation will appear here…" : text;
    outputEl.classList.toggle("is-empty", empty);
    outputEl.classList.toggle("is-error", error);
    outputEl.classList.toggle("is-streaming", streaming);
    copyBtn.disabled = !currentOutput || streaming;
    retryBtn.disabled = !inputEl.value.trim() || streaming;
  }

  function setStreamingUI(streaming) {
    splitBtn.classList.toggle("is-streaming", streaming);
    translateLabel.textContent = streaming ? "Stop" : "Translate";
    document.getElementById("kbdDefault").hidden = streaming;
    menuToggle.disabled = streaming;
    if (streaming) {
      setMenuOpen(false);
    }
  }

  function setMenuOpen(open) {
    modeMenu.classList.toggle("is-open", open);
    menuToggle.setAttribute("aria-expanded", String(open));
    menuItems.forEach((el) => el.classList.remove("is-active"));
  }

  async function copyText(text) {
    if (!text) return false;
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        // Fall through to legacy execCommand copy (e.g. plain HTTP over Tailscale).
      }
    }
    const helper = document.createElement("textarea");
    helper.value = text;
    helper.setAttribute("readonly", "");
    helper.style.position = "fixed";
    helper.style.top = "-9999px";
    helper.style.opacity = "0";
    document.body.appendChild(helper);
    helper.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    document.body.removeChild(helper);
    return ok;
  }

  async function handleCopyOutput() {
    if (!currentOutput) return;
    const ok = await copyText(currentOutput);
    if (!ok) return;

    clearTimeout(copyTimer);
    copyBtn.classList.add("is-copied");
    copyIcon.hidden = true;
    checkIcon.hidden = false;
    copyLabel.textContent = "Copied";

    copyTimer = setTimeout(() => {
      copyBtn.classList.remove("is-copied");
      copyIcon.hidden = false;
      checkIcon.hidden = true;
      copyLabel.textContent = "Copy";
    }, 1500);
  }

  function stopStreaming() {
    if (activeController) {
      activeController.abort();
      activeController = null;
    }
  }

  async function runTranslate(mode = "default") {
    const text = inputEl.value.trim();
    if (!text) {
      inputEl.focus();
      return;
    }

    stopStreaming();
    setMenuOpen(false);

    lastMode = mode;
    setModeBadge(mode);
    setStreamingUI(true);
    setOutputState({ text: "", empty: false, error: false, streaming: true });
    statusText.textContent = "translating…";

    const startedAt = performance.now();
    const controller = new AbortController();
    activeController = controller;

    let accumulated = "";

    try {
      const response = await fetch(`${BASE_PATH}/api/translate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, mode }),
        signal: controller.signal,
      });

      if (!response.ok) {
        let message = `Request failed (${response.status})`;
        try {
          const errData = await response.json();
          if (errData && typeof errData.error === "string") {
            message = errData.error;
          }
        } catch {
          // Use fallback message.
        }
        setOutputState({ text: message, error: true, streaming: false });
        statusText.textContent = "";
        return;
      }

      if (!response.body) {
        setOutputState({ text: "Streaming response unavailable.", error: true, streaming: false });
        statusText.textContent = "";
        return;
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

        let splitIdx;
        while ((splitIdx = buffer.indexOf("\n\n")) !== -1) {
          const rawEvent = buffer.slice(0, splitIdx);
          buffer = buffer.slice(splitIdx + 2);

          for (const line of rawEvent.split("\n")) {
            if (!line.startsWith("data:")) continue;
            const rawJson = line.slice(5).trim();
            if (!rawJson) continue;

            let evt;
            try {
              evt = JSON.parse(rawJson);
            } catch {
              continue;
            }

            if (typeof evt.error === "string") {
              setOutputState({ text: evt.error, error: true, streaming: false });
              statusText.textContent = "";
              return;
            }

            if (typeof evt.delta === "string") {
              accumulated += evt.delta;
              setOutputState({ text: accumulated, streaming: true });
            }
          }
        }
      }

      const finalOutput = accumulated.trim();
      const elapsedSec = ((performance.now() - startedAt) / 1000).toFixed(1);

      if (finalOutput) {
        setOutputState({ text: finalOutput, streaming: false });
        statusText.textContent = `${elapsedSec}s`;
        saveRecent({ mode, input: text, output: finalOutput, ts: Date.now() });
      } else {
        setOutputState({ text: "Empty response from model.", error: true, streaming: false });
        statusText.textContent = "";
      }
    } catch (err) {
      if (err && err.name === "AbortError") {
        const partial = accumulated.trim();
        if (partial) {
          setOutputState({ text: partial, streaming: false });
          statusText.textContent = "stopped";
        } else {
          setOutputState({ empty: true, streaming: false });
          statusText.textContent = "";
        }
        return;
      }
      setOutputState({
        text: err instanceof Error ? err.message : "Network error",
        error: true,
        streaming: false,
      });
      statusText.textContent = "";
    } finally {
      if (activeController === controller) {
        activeController = null;
      }
      setStreamingUI(false);
    }
  }

  function loadRecent() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed.slice(0, MAX_RECENT) : [];
    } catch {
      return [];
    }
  }

  function persistRecent() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(recentItems));
    } catch {
      // Ignore quota / private-mode storage errors.
    }
  }

  function saveRecent(entry) {
    recentItems = [
      entry,
      ...recentItems.filter(
        (item) => !(item.mode === entry.mode && item.input === entry.input)
      ),
    ].slice(0, MAX_RECENT);
    persistRecent();
    renderRecent();
  }

  function formatRelativeTime(ts) {
    const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
    if (diffSec < 45) return "now";
    const diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return `${diffMin}m`;
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return `${diffHr}h`;
    return `${Math.floor(diffHr / 24)}d`;
  }

  function renderRecent() {
    recentList.textContent = "";
    recentSection.hidden = recentItems.length === 0;
    if (recentItems.length === 0) return;

    for (const item of recentItems) {
      const wrapper = document.createElement("div");
      wrapper.className = "recent-item";

      const rowBtn = document.createElement("button");
      rowBtn.type = "button";
      rowBtn.className = "recent-row";
      rowBtn.addEventListener("click", () => {
        stopStreaming();
        inputEl.value = item.input;
        updateInputMeta();
        lastMode = item.mode;
        setModeBadge(item.mode);
        setOutputState({ text: item.output, streaming: false });
        statusText.textContent = "";
      });

      const tag = document.createElement("span");
      tag.className = "recent-tag";
      tag.dataset.mode = item.mode;
      tag.textContent = MODE_SHORT_TAGS[item.mode] || "QC";

      const preview = document.createElement("span");
      preview.className = "recent-text";
      preview.textContent = item.output.replace(/\s+/g, " ");

      const time = document.createElement("span");
      time.className = "recent-time";
      time.textContent = formatRelativeTime(item.ts);

      rowBtn.append(tag, preview, time);

      const quickCopy = document.createElement("button");
      quickCopy.type = "button";
      quickCopy.className = "icon-btn recent-copy";
      quickCopy.title = "Copy translation";
      quickCopy.setAttribute("aria-label", "Copy translation");
      quickCopy.innerHTML =
        '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>';
      quickCopy.addEventListener("click", async (e) => {
        e.stopPropagation();
        const ok = await copyText(item.output);
        if (!ok) return;
        quickCopy.classList.add("is-copied");
        setTimeout(() => quickCopy.classList.remove("is-copied"), 1000);
      });

      wrapper.append(rowBtn, quickCopy);
      recentList.appendChild(wrapper);
    }
  }

  // Event wiring
  translateBtn.addEventListener("click", () => {
    if (activeController) {
      stopStreaming();
    } else {
      runTranslate("default");
    }
  });

  menuToggle.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = !modeMenu.classList.contains("is-open");
    setMenuOpen(open);
    if (open) {
      menuItems[0]?.focus();
    }
  });

  menuItems.forEach((item, idx) => {
    item.addEventListener("click", () => {
      runTranslate(item.dataset.mode);
    });
    item.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        menuItems[(idx + 1) % menuItems.length].focus();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        menuItems[(idx - 1 + menuItems.length) % menuItems.length].focus();
      } else if (e.key === "Escape") {
        e.preventDefault();
        setMenuOpen(false);
        menuToggle.focus();
      }
    });
  });

  document.addEventListener("click", (e) => {
    if (!splitWrap.contains(e.target)) {
      setMenuOpen(false);
    }
  });

  retryBtn.addEventListener("click", () => {
    if (!activeController) {
      runTranslate(lastMode);
    }
  });

  copyBtn.addEventListener("click", handleCopyOutput);

  clearBtn.addEventListener("click", () => {
    stopStreaming();
    inputEl.value = "";
    updateInputMeta();
    setModeBadge("default");
    setOutputState({ empty: true });
    statusText.textContent = "";
    inputEl.focus();
  });

  clearHistoryBtn.addEventListener("click", () => {
    recentItems = [];
    persistRecent();
    renderRecent();
  });

  inputEl.addEventListener("input", () => {
    updateInputMeta();
    retryBtn.disabled = !inputEl.value.trim() || Boolean(activeController);
  });

  document.addEventListener("keydown", (e) => {
    const mod = isMac ? e.metaKey : e.ctrlKey;

    if (mod && e.key === "Enter") {
      e.preventDefault();
      if (e.shiftKey) {
        runTranslate("formal");
      } else if (e.altKey) {
        runTranslate("meta");
      } else {
        runTranslate("default");
      }
      return;
    }

    if (!isMac && e.altKey && !e.ctrlKey && e.key === "Enter") {
      e.preventDefault();
      runTranslate("meta");
      return;
    }

    if (mod && e.shiftKey && e.key.toLowerCase() === "c") {
      if (currentOutput) {
        e.preventDefault();
        handleCopyOutput();
      }
      return;
    }

    if (e.key === "Escape") {
      if (modeMenu.classList.contains("is-open")) {
        setMenuOpen(false);
        menuToggle.focus();
      } else if (activeController) {
        stopStreaming();
      }
    }
  });

  function parseHashParams(rawHash) {
    const trimmed = rawHash.startsWith("#") ? rawHash.slice(1) : rawHash;
    if (!trimmed) return null;
    const params = new URLSearchParams(trimmed);
    const q = params.get("q");
    if (!q || !q.trim()) return null;
    const rawMode = (params.get("mode") || "").trim().toLowerCase();
    const mode = Object.hasOwn(MODE_LABELS, rawMode) ? rawMode : "default";
    return { text: q.trim(), mode };
  }

  function applyHashTranslation() {
    const parsed = parseHashParams(window.location.hash);
    if (!parsed) return;
    history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
    inputEl.value = parsed.text;
    updateInputMeta();
    runTranslate(parsed.mode);
  }

  window.addEventListener("hashchange", applyHashTranslation);

  // Initial paint
  updateInputMeta();
  renderRecent();
  applyHashTranslation();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker
      .register(`${BASE_PATH}/sw.js`, { scope: `${BASE_PATH}/` })
      .catch(() => {
        // Service workers require HTTPS (or localhost); ignore over plain HTTP.
      });
  }
})();
