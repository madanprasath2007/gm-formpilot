/**
 * OmniForm AI: Chrome Extension Content Script (Manifest V3)
 * Injected natively into https://docs.google.com/forms/*
 * Handles floating HUD widget, DOM question extraction, direct event dispatching,
 * visual telemetry badges, and in-tab missing profile prompt modals.
 */

(function () {
  "use strict";

  const BACKEND_BASE_URL = "http://localhost:8000";
  let activeModelName = "Local AI";
  let backendOnline = false;

  console.log("[OmniForm AI] Native in-tab content script active on Google Forms.");

  // ============================================================================
  // 1. Floating AI HUD Widget Injection
  // ============================================================================

  function injectFloatingHUD() {
    if (document.getElementById("omniform-hud-container")) return;

    const hudContainer = document.createElement("div");
    hudContainer.id = "omniform-hud-container";
    hudContainer.innerHTML = `
      <div class="omniform-hud-card">
        <div class="omniform-brand-icon">⚡</div>
        <button id="omniform-btn-autofill" class="omniform-btn-autofill">
          <span>AI Auto-Fill Page</span>
        </button>
        <div class="omniform-badge-model">
          <span id="omniform-status-dot" class="omniform-status-dot offline"></span>
          <span id="omniform-model-name">Checking...</span>
        </div>
        <div id="omniform-progress" class="omniform-progress-text">0 / 0 Filled</div>
      </div>
    `;

    document.body.appendChild(hudContainer);

    document.getElementById("omniform-btn-autofill").addEventListener("click", onAutoFillClicked);

    // Initial backend health check & question count inspection
    checkBackendHealth();
    updateQuestionCount();
  }

  async function checkBackendHealth() {
    const statusDot = document.getElementById("omniform-status-dot");
    const modelLabel = document.getElementById("omniform-model-name");

    try {
      const resp = await fetch(`${BACKEND_BASE_URL}/api/health`, { method: "GET" });
      if (resp.ok) {
        const data = await resp.json();
        backendOnline = true;
        activeModelName = data.ollama?.available_models?.[0] || "qwen2.5:3b";
        if (data.ollama?.has_primary_model) activeModelName = "qwen2.5:3b";
        else if (data.ollama?.has_fallback_model) activeModelName = "llama3.2:3b";

        statusDot.classList.remove("offline");
        modelLabel.innerText = activeModelName;
      } else {
        throw new Error("Backend response not OK");
      }
    } catch (err) {
      backendOnline = false;
      statusDot.classList.add("offline");
      modelLabel.innerText = "Backend Offline";
      console.warn("[OmniForm AI] Backend check failed:", err);
    }
  }

  function updateQuestionCount() {
    const containers = document.querySelectorAll('div[role="listitem"]');
    const progressEl = document.getElementById("omniform-progress");
    if (progressEl) {
      progressEl.innerText = `0 / ${containers.length} Filled`;
    }
  }

  // ============================================================================
  // 2. Native Google Forms DOM Extractor
  // ============================================================================

  function cleanQuestionTitle(rawTitle) {
    if (!rawTitle) return "";
    return rawTitle.replace(/[\s\*]+$/, "").trim().replace(/\s+/g, " ");
  }

  function extractFormQuestions() {
    const containers = Array.from(document.querySelectorAll('div[role="listitem"]'));
    const questions = [];

    containers.forEach((container, index) => {
      const heading = container.querySelector('div[role="heading"]');
      if (!heading) return;

      const title = cleanQuestionTitle(heading.innerText);
      const isRequired = container.querySelector('span.vRMG3c, span[aria-label*="Required"]') !== null || heading.innerText.includes("*");

      // Extract image embeds
      const images = Array.from(container.querySelectorAll("img"))
        .map((img) => img.src)
        .filter((src) => src && !src.startsWith("data:image/svg"));

      // Determine input type and options
      let inputType = "short_text";
      const options = [];

      // Check radio
      const radioGroup = container.querySelector('div[role="radiogroup"]');
      const radios = container.querySelectorAll('div[role="radio"]');
      if (radioGroup && radios.length > 0) {
        radios.forEach((r) => {
          let val = r.getAttribute("data-value") || r.getAttribute("aria-label") || r.innerText.trim();
          if (!val) {
            const parent = r.closest(".docssharedWizToggleLabeledContainer, label, .freebirdFormviewerViewItemsRadioChoice");
            if (parent) val = parent.innerText.trim();
          }
          if (val && val !== "__other_option__" && !options.includes(val)) options.push(val);
        });
        inputType = "radio";
      }

      // Check checkbox
      const checkboxes = container.querySelectorAll('div[role="checkbox"]');
      if (checkboxes.length > 0 && inputType !== "radio") {
        checkboxes.forEach((cb) => {
          let val = cb.getAttribute("data-answer-value") || cb.getAttribute("aria-label") || cb.innerText.trim();
          if (!val) {
            const parent = cb.closest(".docssharedWizToggleLabeledContainer, label, .freebirdFormviewerViewItemsCheckboxChoice");
            if (parent) val = parent.innerText.trim();
          }
          if (val && !val.includes("Other") && !options.includes(val)) options.push(val);
        });
        inputType = "checkbox";
      }

      // Check dropdown / listbox
      const listbox = container.querySelector('div[role="listbox"]');
      if (listbox && inputType === "short_text") {
        inputType = "dropdown";
      }

      // Check textarea
      const textarea = container.querySelector("textarea");
      if (textarea && inputType === "short_text") {
        inputType = "paragraph";
      }

      // Check date
      const dateInput = container.querySelector('input[type="date"], input[aria-label="Day"]');
      if (dateInput && inputType === "short_text") {
        inputType = "date";
      }

      questions.push({
        id: `q_${index}`,
        index: index,
        title: title,
        input_type: inputType,
        options: options,
        image_urls: images,
        is_required: isRequired,
        containerElement: container,
      });
    });

    return questions;
  }

  // ============================================================================
  // 3. Auto-Fill Trigger & Native Event Dispatcher
  // ============================================================================

  async function onAutoFillClicked() {
    const autofillBtn = document.getElementById("omniform-btn-autofill");
    const progressEl = document.getElementById("omniform-progress");

    autofillBtn.disabled = true;
    autofillBtn.innerHTML = `<span>⏳ Analyzing & Solving...</span>`;

    const questions = extractFormQuestions();
    if (questions.length === 0) {
      alert("No Google Form questions detected on this page.");
      autofillBtn.disabled = false;
      autofillBtn.innerHTML = `<span>⚡ AI Auto-Fill Page</span>`;
      return;
    }

    try {
      // Prepare payload (exclude DOM element references from JSON serialization)
      const payloadQuestions = questions.map((q) => ({
        id: q.id,
        index: q.index,
        title: q.title,
        input_type: q.input_type,
        options: q.options,
        image_urls: q.image_urls,
        is_required: q.is_required,
      }));

      const response = await fetch(`${BACKEND_BASE_URL}/api/extension/solve-batch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          form_url: window.location.href,
          form_title: document.title,
          questions: payloadQuestions,
        }),
      });

      if (!response.ok) {
        throw new Error(`Backend error HTTP ${response.status}`);
      }

      const batchResult = await response.json();
      let filledCount = 0;

      for (const item of batchResult.results) {
        const matchedQuestion = questions.find((q) => q.index === item.index);
        if (!matchedQuestion) continue;

        const container = matchedQuestion.containerElement;

        // 1. Attach Visual AI Telemetry Badge to Heading
        attachTelemetryBadge(container, item);

        // 2. Handle PROFILE_MISSING prompt if applicable
        if (item.category === "PROFILE_MISSING") {
          await promptMissingProfileField(item, container);
          filledCount++;
          progressEl.innerText = `${filledCount} / ${questions.length} Filled`;
          continue;
        }

        // 3. Perform Direct DOM Auto-Filling
        const success = await fillDOMQuestion(container, matchedQuestion.input_type, item);
        if (success) {
          filledCount++;
          progressEl.innerText = `${filledCount} / ${questions.length} Filled`;
        }
      }

      // Safe Submission Guard: Highlight submit button with green glowing outline
      highlightSubmitButton();

      autofillBtn.innerHTML = `<span>✅ Finished (${filledCount}/${questions.length})</span>`;
      setTimeout(() => {
        autofillBtn.disabled = false;
        autofillBtn.innerHTML = `<span>⚡ AI Auto-Fill Page</span>`;
      }, 3000);
    } catch (err) {
      console.error("[OmniForm AI] Auto-fill failed:", err);
      alert(`Auto-fill error: ${err.message}. Ensure backend is running on http://localhost:8000.`);
      autofillBtn.disabled = false;
      autofillBtn.innerHTML = `<span>⚡ AI Auto-Fill Page</span>`;
    }
  }

  // ============================================================================
  // 4. Direct DOM Input Manipulation & Event Dispatching
  // ============================================================================

  async function fillDOMQuestion(container, inputType, item) {
    const val = item.answer_value;
    const selectedOptions = item.selected_options_exact || [];

    if (inputType === "short_text" || inputType === "date") {
      const input = container.querySelector('input[type="text"], input[type="email"], input[type="tel"], input[type="number"], input[type="date"]');
      if (input) {
        input.focus();
        input.value = val;
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
        input.dispatchEvent(new Event("blur", { bubbles: true }));
        return true;
      }
    } else if (inputType === "paragraph") {
      const textarea = container.querySelector("textarea");
      if (textarea) {
        textarea.focus();
        textarea.value = val;
        textarea.dispatchEvent(new Event("input", { bubbles: true }));
        textarea.dispatchEvent(new Event("change", { bubbles: true }));
        textarea.dispatchEvent(new Event("blur", { bubbles: true }));
        return true;
      }
    } else if (inputType === "radio") {
      const choice = selectedOptions[0] || String(val);
      const radios = Array.from(container.querySelectorAll('div[role="radio"]'));

      const stripPrefix = (t) => t ? t.toLowerCase().replace(/^(?:(?:option|choice|answer)\s*[a-z0-9]?[\:\.\-]?\s*)?(?:\([a-z0-9]+\)|[a-z0-9]+[\.\)\:\-])\s*/i, "").trim() : "";
      const choiceClean = stripPrefix(choice);
      const choiceLower = choice.trim().toLowerCase();

      // Check letter reference e.g. "Option B" or "B"
      const letterMatch = choice.trim().match(/^(?:(?:option|choice|answer)\s*[:\-]?)?\s*\(?([a-z])[\.\)\:]?$/i);
      if (letterMatch) {
        const lIdx = letterMatch[1].toLowerCase().charCodeAt(0) - 97;
        if (lIdx >= 0 && lIdx < radios.length) {
          const r = radios[lIdx];
          if (r.getAttribute("aria-checked") !== "true") r.click();
          return true;
        }
      }

      let bestRadio = null;
      let bestScore = 0;

      for (let i = 0; i < radios.length; i++) {
        const r = radios[i];
        let rVal = r.getAttribute("data-value") || r.getAttribute("aria-label") || r.innerText.trim();
        if (!rVal) {
          const parent = r.closest(".docssharedWizToggleLabeledContainer, label, .freebirdFormviewerViewItemsRadioChoice");
          if (parent) rVal = parent.innerText.trim();
        }
        if (!rVal) continue;

        const rLower = rVal.trim().toLowerCase();
        const rClean = stripPrefix(rVal);

        // 1. Exact match (full or stripped prefix)
        if (rLower === choiceLower || (choiceClean && rClean && rClean === choiceClean)) {
          bestRadio = r;
          bestScore = 100;
          break;
        }

        // 2. Substring match (min 5 chars)
        if (choiceClean.length >= 5 && rClean.length >= 5) {
          if (choiceClean.includes(rClean) || rClean.includes(choiceClean)) {
            if (bestScore < 90) {
              bestRadio = r;
              bestScore = 90;
            }
          }
        }
      }

      if (bestRadio) {
        if (bestRadio.getAttribute("aria-checked") !== "true") {
          bestRadio.click();
        }
        return true;
      }
    } else if (inputType === "checkbox") {
      const choices = selectedOptions.length > 0 ? selectedOptions : [String(val)];
      const checkboxes = Array.from(container.querySelectorAll('div[role="checkbox"]'));
      let ticked = false;

      const stripPrefix = (t) => t ? t.toLowerCase().replace(/^(?:(?:option|choice|answer)\s*[a-z0-9]?[\:\.\-]?\s*)?(?:\([a-z0-9]+\)|[a-z0-9]+[\.\)\:\-])\s*/i, "").trim() : "";

      for (const cb of checkboxes) {
        let cbVal = cb.getAttribute("data-answer-value") || cb.getAttribute("aria-label") || cb.innerText.trim();
        if (!cbVal) {
          const parent = cb.closest(".docssharedWizToggleLabeledContainer, label, .freebirdFormviewerViewItemsCheckboxChoice");
          if (parent) cbVal = parent.innerText.trim();
        }
        if (!cbVal) continue;

        const cbLower = cbVal.trim().toLowerCase();
        const cbClean = stripPrefix(cbVal);

        const isMatch = choices.some((c) => {
          const cLower = c.trim().toLowerCase();
          const cClean = stripPrefix(c);
          if (cLower === cbLower || (cClean && cbClean && cClean === cbClean)) return true;
          if (cClean.length >= 5 && cbClean.length >= 5 && (cClean.includes(cbClean) || cbClean.includes(cClean))) return true;
          return false;
        });

        if (isMatch) {
          if (cb.getAttribute("aria-checked") !== "true") {
            cb.click();
            ticked = true;
          }
        }
      }
      return ticked;
    } else if (inputType === "dropdown") {
      const choice = selectedOptions[0] || String(val);
      const listbox = container.querySelector('div[role="listbox"]');
      if (listbox) {
        listbox.click();
        await new Promise((r) => setTimeout(r, 250));

        const options = Array.from(document.querySelectorAll('div[role="option"]'));
        for (const opt of options) {
          const optVal = opt.getAttribute("data-value") || opt.innerText.trim();
          if (optVal && optVal.toLowerCase() === choice.toLowerCase()) {
            opt.click();
            return true;
          }
        }
        document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      }
    }

    return false;
  }

  // ============================================================================
  // 5. Visual AI Telemetry Badges & Hover Tooltips
  // ============================================================================

  function attachTelemetryBadge(container, item) {
    // Remove any existing badge
    const existingBadge = container.querySelector(".omniform-badge-container");
    if (existingBadge) existingBadge.remove();

    const heading = container.querySelector('div[role="heading"]');
    if (!heading) return;

    const badgeContainer = document.createElement("div");
    badgeContainer.className = "omniform-badge-container";

    let pillClass = "omniform-pill-quiz";
    let pillText = `🟩 AI Solved • ${Math.round(item.confidence * 100)}% Conf`;

    if (item.category === "PROFILE_KNOWN") {
      pillClass = "omniform-pill-profile";
      pillText = `🟦 Profile Matched (0ms)`;
    } else if (item.category === "PROFILE_MISSING") {
      pillClass = "omniform-pill-missing";
      pillText = `🟨 Action Needed`;
    }

    badgeContainer.innerHTML = `
      <span class="omniform-pill ${pillClass}">
        ${pillText}
      </span>
      <div class="omniform-tooltip">
        <div class="omniform-tooltip-header">${item.tier_used} (${item.latency_ms}ms)</div>
        <div><strong>Source:</strong> ${item.source_model}</div>
        <div><strong>Reasoning:</strong> ${item.reasoning || "Direct deterministic profile resolution."}</div>
      </div>
    `;

    heading.appendChild(badgeContainer);
  }

  // ============================================================================
  // 6. In-Tab Missing Profile Modal
  // ============================================================================

  function promptMissingProfileField(item, container) {
    return new Promise((resolve) => {
      const existingModal = document.getElementById("omniform-modal-backdrop");
      if (existingModal) existingModal.remove();

      const modalBackdrop = document.createElement("div");
      modalBackdrop.id = "omniform-modal-backdrop";

      const suggestedKey = item.suggested_key || item.title.toLowerCase().replace(/[^a-z0-9]+/g, "_");

      modalBackdrop.innerHTML = `
        <div class="omniform-modal-card">
          <div class="omniform-modal-header">
            <div class="omniform-modal-title">Missing Profile Field</div>
            <span style="font-size: 11px; padding: 2px 8px; background: #fef3c7; color: #b45309; border-radius: 9999px; font-weight: 600;">Action Required</span>
          </div>
          <div class="omniform-modal-desc">
            This form asks for <strong>${item.title}</strong>, which is not yet saved in your OmniForm profile. Enter it once to save it permanently in SQLite and auto-fill.
          </div>
          <label class="omniform-modal-label">Your Value:</label>
          <input type="text" id="omniform-modal-input-val" class="omniform-modal-input" placeholder="e.g. Value for ${item.title}" autofocus />
          <div class="omniform-modal-actions">
            <button id="omniform-modal-btn-skip" class="omniform-btn-secondary">Skip</button>
            <button id="omniform-modal-btn-save" class="omniform-btn-primary">Save & Fill</button>
          </div>
        </div>
      `;

      document.body.appendChild(modalBackdrop);

      const inputVal = document.getElementById("omniform-modal-input-val");
      inputVal.focus();

      // Skip action
      document.getElementById("omniform-modal-btn-skip").addEventListener("click", () => {
        modalBackdrop.remove();
        resolve();
      });

      // Save & Fill action
      document.getElementById("omniform-modal-btn-save").addEventListener("click", async () => {
        const userValue = inputVal.value.trim();
        if (userValue) {
          // 1. Post to SQLite user_profile table
          try {
            await fetch(`${BACKEND_BASE_URL}/api/profile`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                field_key: suggestedKey,
                display_name: item.title,
                aliases: [item.title.toLowerCase()],
                field_value: userValue,
                category: "custom",
              }),
            });
            console.log(`[OmniForm AI] Saved new profile field '${suggestedKey}' to SQLite.`);
          } catch (e) {
            console.warn("[OmniForm AI] Could not persist to profile:", e);
          }

          // 2. Fill DOM input
          await fillDOMQuestion(container, "short_text", { answer_value: userValue });

          // 3. Update badge
          item.category = "PROFILE_KNOWN";
          item.answer_value = userValue;
          item.reasoning = "Filled via instant in-tab profile input modal.";
          attachTelemetryBadge(container, item);
        }
        modalBackdrop.remove();
        resolve();
      });

      // Enter key support
      inputVal.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          document.getElementById("omniform-modal-btn-save").click();
        }
      });
    });
  }

  // ============================================================================
  // 7. Safe Submission Guard Indicator
  // ============================================================================

  function highlightSubmitButton() {
    const submitBtn = document.querySelector('div[role="button"]:has-text("Submit"), div[role="button"][aria-label*="Submit"], div[role="button"] span:text-is("Submit")');
    const buttons = Array.from(document.querySelectorAll('div[role="button"]'));
    const actualSubmit = buttons.find((b) => b.innerText && b.innerText.trim().toLowerCase() === "submit");

    const target = submitBtn || actualSubmit;
    if (target) {
      target.style.outline = "4px solid #10b981";
      target.style.boxShadow = "0 0 20px rgba(16, 185, 129, 0.8)";
      target.style.transition = "all 0.3s ease";
      target.scrollIntoView({ behavior: "smooth", block: "center" });
      console.log("[OmniForm AI] Safe Submission Guard: Submit button highlighted in green.");
    }
  }

  // ============================================================================
  // 8. Initialization Lifecycle
  // ============================================================================

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", injectFloatingHUD);
  } else {
    injectFloatingHUD();
  }

  // Re-check count on dynamic section navigation
  setInterval(updateQuestionCount, 2500);
})();

