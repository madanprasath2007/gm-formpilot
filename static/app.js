/**
 * GM FormPilot: Frontend Command Center Core Application
 * Vanilla JS, WebSocket Client, Web Audio Synthesizer, Mobile PWA & REST Client.
 */

(function () {
    "use strict";

    // Application State
    let activeTab = "console";
    let ws = null;
    let profilesList = [];
    let cacheList = [];
    let totalQuestionsTally = 0;
    let profileTally = 0;
    let aiTally = 0;
    let editedQuestionsCount = 0;
    let currentSessionId = null;
    let soundEnabled = localStorage.getItem("gm_sound_enabled") !== "false";
    let activeStreamFilter = "all";

    // Web Audio Synthesizer Suite
    function playHitlChime() {
        if (!soundEnabled) return;
        try {
            const AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) return;
            const ctx = new AudioCtx();
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();

            osc.type = "sine";
            osc.frequency.setValueAtTime(587.33, ctx.currentTime); // D5
            osc.frequency.exponentialRampToValueAtTime(880.0, ctx.currentTime + 0.15); // A5

            gain.gain.setValueAtTime(0.15, ctx.currentTime);
            gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + 0.35);

            osc.connect(gain);
            gain.connect(ctx.destination);

            osc.start();
            osc.stop(ctx.currentTime + 0.35);
        } catch (e) {
            console.debug("Web Audio chime omitted:", e);
        }
    }

    function playPopChime() {
        if (!soundEnabled) return;
        try {
            const AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) return;
            const ctx = new AudioCtx();
            const osc = ctx.createOscillator();
            const gain = ctx.createGain();

            osc.type = "sine";
            osc.frequency.setValueAtTime(440.0, ctx.currentTime);
            osc.frequency.exponentialRampToValueAtTime(659.25, ctx.currentTime + 0.08);

            gain.gain.setValueAtTime(0.08, ctx.currentTime);
            gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.12);

            osc.connect(gain);
            gain.connect(ctx.destination);

            osc.start();
            osc.stop(ctx.currentTime + 0.12);
        } catch (e) { }
    }

    function playSuccessChime() {
        if (!soundEnabled) return;
        try {
            const AudioCtx = window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) return;
            const ctx = new AudioCtx();
            const notes = [523.25, 659.25, 783.99, 1046.5]; // C5, E5, G5, C6
            notes.forEach((freq, idx) => {
                const osc = ctx.createOscillator();
                const gain = ctx.createGain();
                const start = ctx.currentTime + idx * 0.07;
                osc.type = "triangle";
                osc.frequency.setValueAtTime(freq, start);
                gain.gain.setValueAtTime(0.12, start);
                gain.gain.exponentialRampToValueAtTime(0.001, start + 0.3);
                osc.connect(gain);
                gain.connect(ctx.destination);
                osc.start(start);
                osc.stop(start + 0.3);
            });
        } catch (e) { }
    }

    // =========================================================================
    // 1. WebSocket Orchestrator Connection
    // =========================================================================

    function initWebSocket() {
        const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
        const wsUrl = `${protocol}//${window.location.host}/ws/automation`;

        const wsDot = document.getElementById("ws-dot");
        const wsLabel = document.getElementById("ws-status-text");

        try {
            ws = new WebSocket(wsUrl);

            ws.onopen = () => {
                wsDot.className = "w-2 h-2 rounded-full bg-emerald-500 shadow-sm shadow-emerald-500";
                wsLabel.innerText = "Live WS Online";
                console.log("[GM FormPilot] WebSocket connected.");
            };

            ws.onmessage = (event) => {
                try {
                    const msg = JSON.parse(event.data);
                    handleWebSocketEvent(msg);
                } catch (err) {
                    console.error("WS Parse error:", err);
                }
            };

            ws.onclose = () => {
                wsDot.className = "w-2 h-2 rounded-full bg-rose-500 shadow-sm shadow-rose-500";
                wsLabel.innerText = "WS Reconnecting...";
                setTimeout(initWebSocket, 2500);
            };

            ws.onerror = (err) => {
                console.warn("WS error:", err);
                ws.close();
            };
        } catch (e) {
            console.error("WebSocket init failed:", e);
        }
    }

    function handleWebSocketEvent(msg) {
        const ev = msg.event;
        const data = msg.data || {};

        switch (ev) {
            case "ORCHESTRATOR_STATE":
                if (data.status === "RUNNING") {
                    setBotRunningUI(true);
                } else if (data.status === "PAUSED_FOR_HUMAN" && data.pending_human_question) {
                    showHitlModal(data.pending_human_question);
                } else if (data.status === "PAUSED_FOR_SUBMISSION_APPROVAL" && data.pending_submission_preview) {
                    showSubmissionApprovalModal(data.pending_submission_preview);
                }
                break;

            case "SESSION_STARTED":
                currentSessionId = data.session_id;
                setBotRunningUI(true);
                clearExecutionStream();
                addStreamEventCard("info", "Session Started", `Navigating to form: ${data.form_url}`, data.active_model);
                break;

            case "QUESTION_PROCESSING":
                addStreamPendingCard(data.index, data.title, data.input_type);
                break;

            case "QUESTION_FILLED":
                updateStreamFilledCard(data);
                tallyQuestionFilled(data);
                break;

            case "PAGE_NAVIGATION":
                addStreamDivider(`Page Navigation: Section ${data.from_page} → Section ${data.to_page}`);
                break;

            case "HUMAN_INPUT_REQUIRED":
                playHitlChime();
                showHitlModal(data);
                break;

            case "SUBMISSION_APPROVAL_REQUIRED":
                playHitlChime();
                showSubmissionApprovalModal(data);
                break;

            case "SUBMISSION_PREVIEW_UPDATED":
                if (data.preview) {
                    showSubmissionApprovalModal(data.preview);
                }
                break;

            case "FORM_SUBMITTED_SUCCESS":
                hideSubmissionApprovalModal();
                addStreamEventCard(
                    "success",
                    "Form Submitted Successfully",
                    data.confirmation_text || "Google Form accepted response.",
                    "Submission Confirmed"
                );
                break;

            case "FORM_SUBMISSION_REJECTED":
                hideSubmissionApprovalModal();
                addStreamEventCard(
                    "warning",
                    "Submission Held for Review",
                    data.reason || "Form kept unsubmitted per user decision.",
                    "Safe Guard Active"
                );
                break;

            case "SESSION_COMPLETED":
                hideSubmissionApprovalModal();
                setBotRunningUI(false);
                addStreamEventCard(
                    "success",
                    "Form Run Completed",
                    `Processed ${data.total_questions} fields in ${data.duration_ms}ms. Status: ${data.status}`,
                    `Profile: ${data.profile_matched} | AI: ${data.ai_solved} | Human: ${data.user_prompted}`
                );
                loadMCQCache(); // Refresh cache table
                break;

            case "SESSION_ABORTED":
                setBotRunningUI(false);
                addStreamEventCard("warning", "Run Aborted", data.reason || "Execution stopped by user.");
                break;

            case "SESSION_ERROR":
                setBotRunningUI(false);
                addStreamEventCard("error", "Execution Error", data.error || "Unexpected failure during run.");
                break;
        }
    }

    // =========================================================================
    // 2. Stream Feed UI Rendering
    // =========================================================================

    function clearExecutionStream() {
        const container = document.getElementById("stream-container");
        container.innerHTML = "";
        totalQuestionsTally = 0;
        profileTally = 0;
        aiTally = 0;
        updateMetricsDisplay(0);
    }

    function setBotRunningUI(isRunning) {
        const btnLaunch = document.getElementById("btn-launch-bot");
        const btnAbort = document.getElementById("btn-abort-bot");

        if (isRunning) {
            btnLaunch.classList.add("hidden");
            btnAbort.classList.remove("hidden");
        } else {
            btnLaunch.classList.remove("hidden");
            btnAbort.classList.add("hidden");
        }
    }

    function tallyQuestionFilled(data) {
        totalQuestionsTally++;
        if (data.tier_used === "TIER_0_FUZZY" || data.tier_used === "HUMAN_INPUT") {
            profileTally++;
        } else {
            aiTally++;
        }
        updateMetricsDisplay(data.latency_ms || 0);
    }

    function updateMetricsDisplay(lastLatency) {
        document.getElementById("stat-total").innerText = totalQuestionsTally;
        document.getElementById("stat-profile").innerText = profileTally;
        document.getElementById("stat-ai").innerText = aiTally;
        document.getElementById("stat-latency").innerText = `${lastLatency}ms`;
    }

    function addStreamPendingCard(index, title, inputType) {
        const container = document.getElementById("stream-container");
        const cardId = `stream-q-${index}`;

        const existing = document.getElementById(cardId);
        if (existing) existing.remove();

        const card = document.createElement("div");
        card.id = cardId;
        card.className = "bg-slate-900 border border-indigo-500/30 rounded-xl p-4 shadow-sm animate-pulse";
        card.innerHTML = `
            <div class="flex items-center justify-between text-xs text-slate-400 mb-1.5">
                <span class="font-semibold text-indigo-400">Question #${index + 1}</span>
                <span class="px-2 py-0.5 rounded bg-slate-800 text-slate-400 font-mono text-[11px]">${inputType}</span>
            </div>
            <div class="text-sm font-semibold text-slate-100 mb-2">${title}</div>
            <div class="text-xs text-slate-500 flex items-center gap-1.5">
                <span class="w-2 h-2 rounded-full bg-indigo-500 animate-ping"></span>
                <span>Evaluating via 3-Tier AI router...</span>
            </div>
        `;
        container.prepend(card);
    }

    function updateStreamFilledCard(data) {
        const container = document.getElementById("stream-container");
        const cardId = `stream-q-${data.index}`;
        const existing = document.getElementById(cardId);

        let badgeClass = "bg-emerald-500/15 text-emerald-400 border-emerald-500/30";
        let badgeText = `AI Solved (${Math.round((data.confidence || 0.95) * 100)}%)`;

        if (data.tier_used === "TIER_0_FUZZY" || data.tier_used === "HUMAN_INPUT") {
            badgeClass = "bg-sky-500/15 text-sky-400 border-sky-500/30";
            badgeText = "Profile Matched (0ms)";
        } else if (data.tier_used === "TIER_0_CACHE") {
            badgeClass = "bg-purple-500/15 text-purple-400 border-purple-500/30";
            badgeText = "Cache Hit (0ms)";
        }

        const displayAns = Array.isArray(data.answer_value) ? data.answer_value.join(", ") : data.answer_value;

        const cardHtml = `
            <div class="flex items-center justify-between text-xs mb-2">
                <div class="flex items-center gap-2">
                    <span class="font-bold text-slate-300 font-mono">Q#${data.index + 1}</span>
                    <span class="px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${badgeClass}">${badgeText}</span>
                    <span id="badge-edited-${data.index}" class="hidden px-2 py-0.5 rounded-full text-[10px] bg-indigo-500/20 text-indigo-300 font-semibold border border-indigo-500/30">✏️ User Corrected</span>
                </div>
                <div class="flex items-center gap-2">
                    <span class="text-slate-500 font-mono text-[11px]">${data.latency_ms || 0}ms</span>
                </div>
            </div>
            <div class="text-sm font-semibold text-slate-100 mb-2.5 leading-snug">${data.title}</div>
            <div class="bg-slate-950/90 p-3 rounded-xl border border-slate-800 flex items-center justify-between gap-3 text-xs mb-2">
                <div class="flex items-center gap-2 min-w-0">
                    <span class="text-slate-400 font-medium shrink-0">Filled Solution:</span>
                    <span id="stream-ans-val-${data.index}" class="font-semibold text-white font-mono truncate text-emerald-300">${displayAns}</span>
                </div>
                <button onclick="window.openEditModalForStreamQuestion(${data.index})" class="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold border border-indigo-400/40 inline-flex items-center gap-1.5 shadow-md shadow-indigo-600/30 btn-interactive transition-all cursor-pointer shrink-0">
                    <i data-lucide="edit-3" class="w-3.5 h-3.5"></i>
                    <span>Edit Answer</span>
                </button>
            </div>
            ${data.reasoning ? `
                <details class="text-[11px] text-slate-400 mt-1 cursor-pointer">
                    <summary class="hover:text-indigo-300 font-medium select-none flex items-center gap-1">
                        <i data-lucide="sparkles" class="w-3 h-3 text-indigo-400"></i>
                        <span>AI Reasoning Verification</span>
                    </summary>
                    <p class="mt-1 pl-2 border-l-2 border-indigo-500/40 text-slate-300 italic">${data.reasoning}</p>
                </details>
            ` : ""}
        `;

        let card = existing;
        if (existing) {
            existing.className = "bg-slate-900/90 border border-slate-800 rounded-xl p-4 shadow-sm card-glow transition-all";
            existing.innerHTML = cardHtml;
        } else {
            card = document.createElement("div");
            card.id = cardId;
            card.className = "bg-slate-900/90 border border-slate-800 rounded-xl p-4 shadow-sm card-glow transition-all";
            card.innerHTML = cardHtml;
            container.prepend(card);
        }

        card.setAttribute("data-tier", data.tier_used || "");
        card.setAttribute("data-edited", "false");

        playPopChime();
        updateFilterCounts();
        applyStreamFilters();
        if (window.lucide) lucide.createIcons();
    }

    function addStreamEventCard(type, title, message, subtext) {
        const container = document.getElementById("stream-container");
        const colors = {
            info: "border-sky-500/30 bg-sky-950/20 text-sky-300",
            success: "border-emerald-500/30 bg-emerald-950/20 text-emerald-300",
            warning: "border-amber-500/30 bg-amber-950/20 text-amber-300",
            error: "border-rose-500/30 bg-rose-950/20 text-rose-300",
        };

        const card = document.createElement("div");
        card.className = `p-3 rounded-xl border ${colors[type] || colors.info} text-xs`;
        card.innerHTML = `
            <div class="font-bold mb-0.5">${title}</div>
            <div class="text-slate-300">${message}</div>
            ${subtext ? `<div class="text-[11px] text-slate-400 mt-1">${subtext}</div>` : ""}
        `;
        container.prepend(card);
    }

    function addStreamDivider(text) {
        const container = document.getElementById("stream-container");
        const div = document.createElement("div");
        div.className = "py-2 text-center text-[11px] font-semibold uppercase tracking-wider text-indigo-400/80 border-y border-slate-800/80 my-2";
        div.innerText = text;
        container.prepend(div);
    }

    // =========================================================================
    // 3. Human-in-the-Loop (HITL) Interactive Modal
    // =========================================================================

    function showHitlModal(data) {
        const modal = document.getElementById("modal-hitl");
        const qText = document.getElementById("hitl-question-text");
        const inputVal = document.getElementById("hitl-input-val");
        const optContainer = document.getElementById("hitl-options-container");
        const optList = document.getElementById("hitl-options-list");

        qText.innerText = data.question_text || data.title;
        inputVal.value = "";

        // Check if options exist
        if (data.options && data.options.length > 0) {
            optContainer.classList.remove("hidden");
            optList.innerHTML = "";
            data.options.forEach((opt) => {
                const pill = document.createElement("button");
                pill.className = "px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-indigo-600 text-slate-200 text-xs font-semibold border border-slate-700 transition-colors";
                pill.innerText = opt;
                pill.onclick = () => {
                    inputVal.value = opt;
                    submitHitlAnswer(data.suggested_key);
                };
                optList.appendChild(pill);
            });
        } else {
            optContainer.classList.add("hidden");
        }

        modal.classList.remove("hidden");
        inputVal.focus();

        // Submit button click
        document.getElementById("btn-hitl-submit").onclick = () => {
            submitHitlAnswer(data.suggested_key);
        };

        // Enter key in input
        inputVal.onkeydown = (e) => {
            if (e.key === "Enter") {
                submitHitlAnswer(data.suggested_key);
            }
        };
    }

    function submitHitlAnswer(suggestedKey) {
        const modal = document.getElementById("modal-hitl");
        const inputVal = document.getElementById("hitl-input-val");
        const savePerm = document.getElementById("hitl-save-perm").checked;
        const val = inputVal.value.trim();

        if (!val) {
            alert("Please provide a value before resuming.");
            return;
        }

        // Send over WebSocket action SUBMIT_HUMAN_INPUT
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({
                action: "SUBMIT_HUMAN_INPUT",
                field_key: suggestedKey || "custom_field",
                value: val,
                save_permanent: savePerm,
            }));
        } else {
            // REST Fallback
            fetch("/api/orchestrator/human-input", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    field_key: suggestedKey || "custom_field",
                    value: val,
                    save_permanent: savePerm,
                }),
            });
        }

        modal.classList.add("hidden");
        loadProfiles(); // Refresh profile table if saved permanently
    }

    // =========================================================================
    // Form Verification Preview & Submission Approval Modal
    // =========================================================================

    let currentPreviewData = null;
    let activeEditQuestionIdx = null;

    function escapeHtml(str) {
        if (str == null) return "";
        return String(str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    function showSubmissionApprovalModal(data) {
        const modal = document.getElementById("modal-submission-approval");
        const titleEl = document.getElementById("submission-approval-form-title");
        const badgeEl = document.getElementById("submission-approval-badge");
        const validCountEl = document.getElementById("submission-valid-count");
        const tableBody = document.getElementById("submission-audit-table-body");
        const imgEl = document.getElementById("submission-preview-img");
        const placeholderEl = document.getElementById("submission-preview-placeholder");

        currentPreviewData = data;

        if (titleEl) titleEl.textContent = data.form_title || "Google Form";
        if (validCountEl) {
            validCountEl.textContent = `${data.verified_count || 0} / ${data.total_questions || 0} Validated`;
        }
        if (badgeEl) {
            if (data.all_valid) {
                badgeEl.className = "text-xs px-3 py-1 rounded-full bg-emerald-500/20 text-emerald-300 font-semibold border border-emerald-500/30";
                badgeEl.textContent = "All Answers Verified (100%)";
            } else {
                badgeEl.className = "text-xs px-3 py-1 rounded-full bg-amber-500/20 text-amber-300 font-semibold border border-amber-500/30";
                badgeEl.textContent = "Review Suggested";
            }
        }

        // Populate Answers Audit Table
        if (tableBody) {
            tableBody.innerHTML = "";
            const questions = data.questions || [];
            questions.forEach((q, idx) => {
                const tr = document.createElement("tr");
                tr.className = "hover:bg-slate-800/60 transition-colors cursor-pointer group";
                tr.title = "Click to edit or re-select this question's answer";
                tr.addEventListener("click", (e) => {
                    if (!e.target.closest("button")) {
                        window.openQuestionEditModal(idx);
                    }
                });

                let badgeClass = "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30";
                let badgeText = "✅ Verified";
                if (!q.is_valid) {
                    badgeClass = "bg-rose-500/20 text-rose-300 border border-rose-500/30";
                    badgeText = "⚠️ Attention";
                } else if (q.validation_badge === "Verified (User)" || q.tier_used === "HUMAN_OVERRIDE") {
                    badgeClass = "bg-indigo-500/20 text-indigo-300 border border-indigo-500/30";
                    badgeText = "✏️ User Verified";
                } else if (q.validation_badge === "LOW_CONFIDENCE_REVIEW") {
                    badgeClass = "bg-amber-500/20 text-amber-300 border border-amber-500/30";
                    badgeText = "🔍 Review";
                }

                const rawAnswer = (q.selected_options && q.selected_options.length > 0)
                    ? q.selected_options.join(", ")
                    : (q.answer_value != null && String(q.answer_value).trim() !== "" ? String(q.answer_value) : "");

                const displayAnswer = rawAnswer ? escapeHtml(rawAnswer) : '<span class="text-slate-500 italic">None</span>';
                const safeTooltip = escapeHtml(rawAnswer || "No answer recorded");

                tr.innerHTML = `
                    <td class="py-2.5 px-2.5 font-mono text-slate-500">${idx + 1}</td>
                    <td class="py-2.5 px-2 font-medium text-slate-200 max-w-[125px] truncate group-hover:text-indigo-300" title="${escapeHtml(q.title)}">
                        <span class="cursor-pointer" onclick="window.openQuestionEditModal(${idx})">${escapeHtml(q.title)}</span>
                    </td>
                    <td class="py-2.5 px-2 text-slate-300 max-w-[130px] font-mono text-[11px]">
                        <div class="flex items-center justify-between gap-1">
                            <span class="truncate cursor-pointer hover:text-white" onclick="window.openQuestionEditModal(${idx})" title="${safeTooltip}">${displayAnswer}</span>
                            <button onclick="window.openQuestionEditModal(${idx})" class="p-1 rounded text-slate-400 hover:text-indigo-300 hover:bg-indigo-500/20 shrink-0" title="Edit this solution">
                                <i data-lucide="edit-3" class="w-3 h-3 text-indigo-400"></i>
                            </button>
                        </div>
                    </td>
                    <td class="py-2.5 px-2">
                        <button onclick="window.openQuestionEditModal(${idx})" class="px-2 py-1 rounded text-[10px] font-semibold ${badgeClass} hover:ring-1 hover:ring-indigo-400 cursor-pointer inline-flex items-center gap-1 transition-all shadow-sm" title="Verified — Click to edit or change answer">
                            <span>${badgeText}</span>
                            <i data-lucide="edit-2" class="w-2.5 h-2.5 opacity-75"></i>
                        </button>
                    </td>
                    <td class="py-2.5 px-2 text-right">
                        <button onclick="window.openQuestionEditModal(${idx})" class="px-2.5 py-1 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-[11px] font-semibold border border-indigo-500/40 transition-all inline-flex items-center gap-1 shadow-md shadow-indigo-600/30">
                            <i data-lucide="edit-3" class="w-3 h-3"></i>
                            <span>Edit</span>
                        </button>
                    </td>
                `;
                tableBody.appendChild(tr);
            });
        }

        // Preview Image
        if (imgEl && placeholderEl) {
            if (data.preview_image_url) {
                const fullImgUrl = data.preview_image_url + "?t=" + Date.now();
                imgEl.src = fullImgUrl;
                imgEl.classList.remove("hidden");
                imgEl.classList.add("cursor-zoom-in");
                imgEl.onclick = () => {
                    const lbModal = document.getElementById("modal-preview-lightbox");
                    const lbImg = document.getElementById("lightbox-img");
                    if (lbModal && lbImg) {
                        lbImg.src = fullImgUrl;
                        lbModal.classList.remove("hidden");
                        if (window.lucide) lucide.createIcons();
                    }
                };
                placeholderEl.classList.add("hidden");
            } else {
                imgEl.classList.add("hidden");
                placeholderEl.classList.remove("hidden");
            }
        }

        playSuccessChime();
        updateLiveProgressBar(data.total_questions || 30, data.total_questions || 30);
        if (navigator.vibrate) navigator.vibrate([40, 80, 40]);

        if (modal) modal.classList.remove("hidden");
        if (window.lucide) lucide.createIcons();

        // Also display persistent banner on stream container so user can review even if modal is minimized
        showSubmissionApprovalBanner(data);
    }

    function showSubmissionApprovalBanner(data) {
        const streamContainer = document.getElementById("stream-container");
        if (!streamContainer) return;
        let banner = document.getElementById("banner-submission-approval-persistent");
        if (!banner) {
            banner = document.createElement("div");
            banner.id = "banner-submission-approval-persistent";
            streamContainer.prepend(banner);
        }
        banner.className = "mb-4 p-4 rounded-xl bg-gradient-to-r from-amber-500/20 via-indigo-500/20 to-emerald-500/20 border-2 border-indigo-500/50 shadow-xl flex flex-wrap items-center justify-between gap-3 animate-pulse";
        banner.innerHTML = `
            <div class="flex items-center gap-3">
                <span class="w-3.5 h-3.5 rounded-full bg-emerald-400 shadow-md shadow-emerald-400"></span>
                <div>
                    <h4 class="font-bold text-sm text-white flex items-center gap-2">
                        <span>Form Ready For Submission Review</span>
                        <span class="px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/30 text-emerald-300 font-mono">${data.total_questions || 30} Questions Filled</span>
                    </h4>
                    <p class="text-xs text-slate-300 mt-0.5">Click 'Edit Answer' on any question card below, or open the review modal.</p>
                </div>
            </div>
            <div class="flex items-center gap-2">
                <button onclick="window.reopenSubmissionModal()" class="px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-semibold text-xs flex items-center gap-1.5 shadow-md shadow-indigo-600/30 transition-all cursor-pointer">
                    <i data-lucide="list-checks" class="w-4 h-4"></i>
                    <span>Review & Edit All Questions</span>
                </button>
                <button onclick="window.confirmAndSubmitFormDirectly()" class="px-4 py-2 rounded-xl bg-gradient-to-r from-emerald-500 to-teal-600 hover:from-emerald-600 text-white font-semibold text-xs flex items-center gap-1.5 shadow-md shadow-emerald-500/30 transition-all cursor-pointer">
                    <i data-lucide="send" class="w-4 h-4"></i>
                    <span>Confirm & Submit Form</span>
                </button>
            </div>
        `;
        if (window.lucide) lucide.createIcons();
    }

    window.reopenSubmissionModal = function () {
        if (currentPreviewData) {
            showSubmissionApprovalModal(currentPreviewData);
        } else {
            fetch("/api/orchestrator/submission-preview")
                .then(r => r.json())
                .then(res => {
                    if (res.success && res.data) {
                        currentPreviewData = res.data;
                        showSubmissionApprovalModal(currentPreviewData);
                    }
                });
        }
    };

    window.confirmAndSubmitFormDirectly = async function () {
        if (!confirm("Are you sure you want to submit the Google Form with all current answers?")) return;
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({
                action: "APPROVE_SUBMISSION",
                approved: true,
                reason: "User approved form submission.",
            }));
        } else {
            await fetch("/api/orchestrator/approve-submission", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ approved: true, reason: "User approved form submission." }),
            });
        }
        hideSubmissionApprovalModal();
        const banner = document.getElementById("banner-submission-approval-persistent");
        if (banner) banner.remove();
    };

    window.openEditModalForStreamQuestion = async function (questionIdx) {
        if (!currentPreviewData) {
            try {
                const resp = await fetch("/api/orchestrator/submission-preview");
                const resJson = await resp.json();
                if (resJson.success && resJson.data) {
                    currentPreviewData = resJson.data;
                }
            } catch (err) {
                console.warn("Could not load preview:", err);
            }
        }
        if (currentPreviewData && currentPreviewData.questions) {
            let pIdx = currentPreviewData.questions.findIndex(q => q.index === questionIdx || q.index === Number(questionIdx));
            if (pIdx === -1 && 0 <= questionIdx && questionIdx < currentPreviewData.questions.length) {
                pIdx = questionIdx;
            }
            if (pIdx !== -1) {
                window.openQuestionEditModal(pIdx);
                return;
            }
        }
        if (currentPreviewData) {
            showSubmissionApprovalModal(currentPreviewData);
        } else {
            alert(`Opening edit for Question #${questionIdx + 1}... Please wait for form processing.`);
        }
    };

    function hideSubmissionApprovalModal() {
        const modal = document.getElementById("modal-submission-approval");
        if (modal) modal.classList.add("hidden");
    }

    // =========================================================================
    // Edit / Re-Select Question Answer Modal Logic
    // =========================================================================

    window.openQuestionEditModal = function (idx) {
        if (!currentPreviewData || !currentPreviewData.questions || !currentPreviewData.questions[idx]) return;
        const q = currentPreviewData.questions[idx];
        activeEditQuestionIdx = idx;

        document.getElementById("modal-edit-q-index").textContent = `Question #${idx + 1}`;
        document.getElementById("modal-edit-q-title-header").textContent = `Edit / Re-Select: Q${idx + 1}`;
        document.getElementById("modal-edit-q-text").textContent = q.title;
        document.getElementById("modal-edit-q-type-badge").textContent = (q.input_type || "short_text").toUpperCase();

        const currentAns = (q.selected_options && q.selected_options.length > 0)
            ? q.selected_options.join(", ")
            : (q.answer_value || "None");
        document.getElementById("modal-edit-q-current-ans").textContent = currentAns;

        const optionsContainer = document.getElementById("modal-edit-options-container");
        const optionsList = document.getElementById("modal-edit-options-list");
        const textContainer = document.getElementById("modal-edit-text-container");
        const textInput = document.getElementById("modal-edit-text-input");

        const options = q.options || [];
        textInput.value = q.answer_value || "";

        const btnToggleCustom = document.getElementById("btn-toggle-custom-input");
        if (btnToggleCustom) {
            btnToggleCustom.innerHTML = '<i data-lucide="edit-2" class="w-3 h-3"></i><span>Or type a custom text answer...</span>';
        }

        if (options.length > 0) {
            // Render options as clickable choice cards
            optionsContainer.classList.remove("hidden");
            optionsList.classList.remove("hidden");
            textContainer.classList.add("hidden");
            optionsList.innerHTML = "";

            const isCheckbox = q.input_type === "checkbox";

            options.forEach((opt) => {
                const isSelected = (q.selected_options && q.selected_options.includes(opt)) || (String(q.answer_value) === opt);
                const optCard = document.createElement("label");
                optCard.className = `flex items-center gap-2.5 p-2.5 rounded-xl border cursor-pointer transition-all ${isSelected
                        ? "bg-indigo-600/20 border-indigo-500 text-white shadow-sm"
                        : "bg-slate-950/60 border-slate-800 text-slate-300 hover:bg-slate-800/50"
                    }`;

                const inputType = isCheckbox ? "checkbox" : "radio";
                optCard.innerHTML = `
                    <input type="${inputType}" name="modal-edit-option" value="${escapeHtml(opt)}" ${isSelected ? "checked" : ""} class="rounded-full text-indigo-500 focus:ring-0">
                    <span class="text-xs font-medium leading-tight">${escapeHtml(opt)}</span>
                `;

                optCard.querySelector("input").addEventListener("change", (e) => {
                    if (!isCheckbox) {
                        optionsList.querySelectorAll("label").forEach(l => {
                            l.className = "flex items-center gap-2.5 p-2.5 rounded-xl border cursor-pointer transition-all bg-slate-950/60 border-slate-800 text-slate-300 hover:bg-slate-800/50";
                        });
                        if (e.target.checked) {
                            optCard.className = "flex items-center gap-2.5 p-2.5 rounded-xl border cursor-pointer transition-all bg-indigo-600/20 border-indigo-500 text-white shadow-sm";
                        }
                    } else {
                        if (e.target.checked) {
                            optCard.className = "flex items-center gap-2.5 p-2.5 rounded-xl border cursor-pointer transition-all bg-indigo-600/20 border-indigo-500 text-white shadow-sm";
                        } else {
                            optCard.className = "flex items-center gap-2.5 p-2.5 rounded-xl border cursor-pointer transition-all bg-slate-950/60 border-slate-800 text-slate-300 hover:bg-slate-800/50";
                        }
                    }
                });

                optionsList.appendChild(optCard);
            });
        } else {
            // Render text area for text/number/paragraph
            optionsContainer.classList.add("hidden");
            textContainer.classList.remove("hidden");
        }

        const editModal = document.getElementById("modal-edit-question-answer");
        if (editModal) editModal.classList.remove("hidden");
        if (window.lucide) lucide.createIcons();
    };

    // Toggle custom text override for MCQ questions
    const btnToggleCustom = document.getElementById("btn-toggle-custom-input");
    if (btnToggleCustom) {
        btnToggleCustom.addEventListener("click", () => {
            const optionsList = document.getElementById("modal-edit-options-list");
            const textContainer = document.getElementById("modal-edit-text-container");
            if (textContainer.classList.contains("hidden")) {
                textContainer.classList.remove("hidden");
                optionsList.classList.add("hidden");
                btnToggleCustom.innerHTML = '<i data-lucide="list" class="w-3 h-3"></i><span>← Back to choices list</span>';
            } else {
                textContainer.classList.add("hidden");
                optionsList.classList.remove("hidden");
                btnToggleCustom.innerHTML = '<i data-lucide="edit-2" class="w-3 h-3"></i><span>Or type a custom text answer...</span>';
            }
            if (window.lucide) lucide.createIcons();
        });
    }

    window.closeQuestionEditModal = function () {
        const editModal = document.getElementById("modal-edit-question-answer");
        if (editModal) editModal.classList.add("hidden");
        activeEditQuestionIdx = null;
    };

    const btnCloseEditModal = document.getElementById("btn-close-edit-q-modal");
    if (btnCloseEditModal) btnCloseEditModal.addEventListener("click", window.closeQuestionEditModal);

    const btnCancelEdit = document.getElementById("btn-cancel-edit-q");
    if (btnCancelEdit) btnCancelEdit.addEventListener("click", window.closeQuestionEditModal);

    const btnSaveEdit = document.getElementById("btn-save-edit-q");
    if (btnSaveEdit) {
        btnSaveEdit.addEventListener("click", async () => {
            if (activeEditQuestionIdx === null || !currentPreviewData) return;
            const q = currentPreviewData.questions[activeEditQuestionIdx];
            const options = q.options || [];
            const textContainer = document.getElementById("modal-edit-text-container");
            const isCustomTextActive = !textContainer.classList.contains("hidden");

            let newValue = "";
            let selectedOptions = [];

            if (isCustomTextActive || options.length === 0) {
                newValue = document.getElementById("modal-edit-text-input").value.trim();
                selectedOptions = [newValue];
                if (!newValue) {
                    alert("Please type an answer value before saving.");
                    return;
                }
            } else {
                const checkedBoxes = Array.from(document.querySelectorAll('input[name="modal-edit-option"]:checked'));
                selectedOptions = checkedBoxes.map(cb => cb.value);
                newValue = selectedOptions.join(", ");
                if (!newValue) {
                    alert("Please select at least one option, or click 'Or type a custom text answer'.");
                    return;
                }
            }

            const savePermanent = document.getElementById("modal-edit-save-permanent").checked;

            btnSaveEdit.disabled = true;
            btnSaveEdit.innerHTML = `<span class="animate-spin inline-block w-3.5 h-3.5 border-2 border-white border-t-transparent rounded-full mr-1.5"></span> Applying to Form...`;

            try {
                if (ws && ws.readyState === WebSocket.OPEN) {
                    ws.send(JSON.stringify({
                        action: "UPDATE_QUESTION_ANSWER",
                        index: q.index != null ? q.index : activeEditQuestionIdx,
                        answer_value: newValue,
                        selected_options: selectedOptions,
                        save_permanent: savePermanent,
                    }));
                } else {
                    const resp = await fetch("/api/orchestrator/update-question-answer", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                            index: q.index != null ? q.index : activeEditQuestionIdx,
                            answer_value: newValue,
                            selected_options: selectedOptions,
                            save_permanent: savePermanent,
                        }),
                    });
                    const resJson = await resp.json();
                    if (!resp.ok) throw new Error(resJson.detail || "Update failed");
                    if (resJson.data && resJson.data.preview) {
                        showSubmissionApprovalModal(resJson.data.preview);
                    }
                }

                // Optimistic local update
                q.answer_value = newValue;
                q.selected_options = selectedOptions;
                q.is_valid = true;
                q.validation_badge = "Verified (User)";
                q.tier_used = "HUMAN_OVERRIDE";
                showSubmissionApprovalModal(currentPreviewData);

                // Also update corresponding stream card if present on page
                const streamAnsEl = document.getElementById(`stream-ans-val-${q.index}`);
                if (streamAnsEl) {
                    streamAnsEl.textContent = newValue;
                }
                const streamCard = document.getElementById(`stream-q-${q.index}`);
                if (streamCard) {
                    streamCard.setAttribute("data-edited", "true");
                    const badgeEdited = document.getElementById(`badge-edited-${q.index}`);
                    if (badgeEdited) badgeEdited.classList.remove("hidden");
                }
                editedQuestionsCount++;
                updateFilterCounts();
                playPopChime();
                if (navigator.vibrate) navigator.vibrate([20, 40]);

                window.closeQuestionEditModal();
            } catch (err) {
                alert(`Failed to update answer: ${err.message}`);
            } finally {
                btnSaveEdit.disabled = false;
                btnSaveEdit.innerHTML = `<i data-lucide="check-circle-2" class="w-4 h-4"></i><span>Apply & Re-Fill on Form</span>`;
                if (window.lucide) lucide.createIcons();
            }
        });
    }

    // Submit / Approve Form
    const btnApprove = document.getElementById("btn-approve-submission");
    if (btnApprove) {
        btnApprove.addEventListener("click", () => {
            btnApprove.disabled = true;
            btnApprove.innerHTML = `<span class="animate-spin inline-block w-3.5 h-3.5 border-2 border-white border-t-transparent rounded-full mr-2"></span> Submitting...`;

            if (ws && ws.readyState === WebSocket.OPEN) {
                ws.send(JSON.stringify({
                    action: "APPROVE_SUBMISSION",
                    approved: true,
                }));
            } else {
                fetch("/api/orchestrator/approve-submission", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ approved: true }),
                });
            }

            setTimeout(() => {
                btnApprove.disabled = false;
                btnApprove.innerHTML = `<i data-lucide="send" class="w-4 h-4"></i><span>Confirm & Submit Form</span>`;
                if (window.lucide) lucide.createIcons();
            }, 3000);
        });
    }

    // Keep Unsubmitted / Minimize Modal (Keeps session open for continued editing)
    const btnReject = document.getElementById("btn-reject-submission");
    if (btnReject) {
        btnReject.addEventListener("click", () => {
            hideSubmissionApprovalModal();
            if (currentPreviewData) {
                showSubmissionApprovalBanner(currentPreviewData);
            }
        });
    }

    // =========================================================================
    // 4. Tab 1: Automation Launchpad Controls
    // =========================================================================

    document.getElementById("btn-launch-bot").addEventListener("click", async () => {
        const formUrl = document.getElementById("input-form-url").value.trim();
        const autoSubmit = document.getElementById("toggle-auto-submit").checked;
        const headless = document.getElementById("toggle-headless").checked;

        if (!formUrl) {
            alert("Please paste a valid Google Form URL (e.g. https://docs.google.com/forms/...)");
            return;
        }

        setBotRunningUI(true);
        saveRecentForm(formUrl);
        updateLiveProgressBar(1, 10);
        playPopChime();
        clearExecutionStream();
        addStreamEventCard("info", "Starting Automation", `Target: ${formUrl}`);

        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({
                action: "START_RUN",
                form_url: formUrl,
                auto_submit: autoSubmit,
                headless: headless,
            }));
        } else {
            try {
                await fetch("/api/automation/start", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ form_url: formUrl, auto_submit: autoSubmit, headless: headless }),
                });
            } catch (err) {
                alert(`Error launching bot: ${err.message}`);
                setBotRunningUI(false);
            }
        }
    });

    document.getElementById("btn-abort-bot").addEventListener("click", async () => {
        if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send(JSON.stringify({ action: "ABORT_RUN" }));
        } else {
            await fetch("/api/orchestrator/abort", { method: "POST" });
        }
    });

    document.getElementById("btn-clear-stream").addEventListener("click", clearExecutionStream);

    document.getElementById("btn-top-login").addEventListener("click", async () => {
        try {
            await fetch("/api/automation/login-session", { method: "POST" });
            alert("Persistent Chromium session opened. Please sign into your Google account and close when done.");
        } catch (e) {
            alert("Failed to launch login session: " + e.message);
        }
    });

    // =========================================================================
    // 5. Tab 2: Profile Database Manager
    // =========================================================================

    async function loadProfiles() {
        try {
            const resp = await fetch("/api/profile");
            const data = await resp.json();
            profilesList = data.items || [];
            document.getElementById("tab-badge-profiles").innerText = profilesList.length;
            renderProfilesTable();
        } catch (e) {
            console.error("Failed to load profiles:", e);
        }
    }

    function renderProfilesTable() {
        const tbody = document.getElementById("profile-table-body");
        const query = document.getElementById("input-profile-search").value.toLowerCase().trim();
        const categoryFilter = document.getElementById("select-profile-category").value;

        const filtered = profilesList.filter((p) => {
            const matchesCat = !categoryFilter || p.category === categoryFilter;
            const matchesQ =
                !query ||
                p.field_key.toLowerCase().includes(query) ||
                p.display_name.toLowerCase().includes(query) ||
                p.field_value.toLowerCase().includes(query) ||
                (p.aliases && p.aliases.some((a) => a.toLowerCase().includes(query)));
            return matchesCat && matchesQ;
        });

        if (filtered.length === 0) {
            tbody.innerHTML = `<tr><td colspan="5" class="text-center py-8 text-slate-500">No matching profile entries found.</td></tr>`;
            return;
        }

        const catColors = {
            personal: "bg-purple-500/15 text-purple-400 border-purple-500/30",
            academic: "bg-sky-500/15 text-sky-400 border-sky-500/30",
            contact: "bg-emerald-500/15 text-emerald-400 border-emerald-500/30",
            custom: "bg-amber-500/15 text-amber-400 border-amber-500/30",
        };

        tbody.innerHTML = filtered
            .map(
                (p) => `
            <tr class="hover:bg-slate-900/40 transition-colors">
                <td class="py-3 px-4">
                    <div class="font-semibold text-white">${p.display_name}</div>
                    <div class="text-xs text-slate-500 font-mono">${p.field_key}</div>
                </td>
                <td class="py-3 px-4">
                    <span class="text-[11px] font-semibold px-2 py-0.5 rounded-full border ${catColors[p.category] || catColors.custom}">
                        ${p.category}
                    </span>
                </td>
                <td class="py-3 px-4 font-mono font-medium text-slate-200 select-all">${p.field_value}</td>
                <td class="py-3 px-4">
                    <div class="flex flex-wrap gap-1 max-w-xs">
                        ${(p.aliases || []).slice(0, 4).map((a) => `<span class="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 font-mono">${a}</span>`).join("")}
                        ${(p.aliases || []).length > 4 ? `<span class="text-[10px] text-slate-500">+${p.aliases.length - 4}</span>` : ""}
                    </div>
                </td>
                <td class="py-3 px-4 text-right">
                    <button class="btn-edit-profile p-1.5 text-slate-400 hover:text-indigo-400 transition-colors" data-key="${p.field_key}" title="Edit Field">
                        <i data-lucide="edit-3" class="w-4 h-4"></i>
                    </button>
                    <button class="btn-del-profile p-1.5 text-slate-400 hover:text-rose-400 transition-colors" data-key="${p.field_key}" title="Delete Field">
                        <i data-lucide="trash-2" class="w-4 h-4"></i>
                    </button>
                </td>
            </tr>
        `
            )
            .join("");

        lucide.createIcons();
        attachProfileTableListeners();
    }

    function attachProfileTableListeners() {
        document.querySelectorAll(".btn-edit-profile").forEach((btn) => {
            btn.onclick = () => {
                const key = btn.dataset.key;
                const item = profilesList.find((p) => p.field_key === key);
                if (item) openProfileModal(item);
            };
        });

        document.querySelectorAll(".btn-del-profile").forEach((btn) => {
            btn.onclick = async () => {
                const key = btn.dataset.key;
                if (confirm(`Delete profile field '${key}'?`)) {
                    await fetch(`/api/profile/${key}`, { method: "DELETE" });
                    await loadProfiles();
                }
            };
        });
    }

    function openProfileModal(existing = null) {
        const modal = document.getElementById("modal-profile-edit");
        const title = document.getElementById("modal-profile-title");
        const keyInput = document.getElementById("input-prof-key");
        const dispInput = document.getElementById("input-prof-display");
        const valInput = document.getElementById("input-prof-value");
        const catSelect = document.getElementById("select-prof-category");
        const aliasInput = document.getElementById("input-prof-aliases");

        if (existing) {
            title.innerText = `Edit: ${existing.display_name}`;
            keyInput.value = existing.field_key;
            keyInput.disabled = true;
            dispInput.value = existing.display_name;
            valInput.value = existing.field_value;
            catSelect.value = existing.category;
            aliasInput.value = (existing.aliases || []).join(", ");
        } else {
            title.innerText = "Add Pre-Defined Profile Field";
            keyInput.value = "";
            keyInput.disabled = false;
            dispInput.value = "";
            valInput.value = "";
            catSelect.value = "custom";
            aliasInput.value = "";
        }

        modal.classList.remove("hidden");
    }

    document.getElementById("btn-add-profile").addEventListener("click", () => openProfileModal(null));
    document.getElementById("btn-close-profile-modal").addEventListener("click", () => {
        document.getElementById("modal-profile-edit").classList.add("hidden");
    });

    document.getElementById("btn-save-profile-item").addEventListener("click", async () => {
        const key = document.getElementById("input-prof-key").value.trim();
        const display = document.getElementById("input-prof-display").value.trim();
        const value = document.getElementById("input-prof-value").value.trim();
        const category = document.getElementById("select-prof-category").value;
        const aliasesRaw = document.getElementById("input-prof-aliases").value;

        const aliases = aliasesRaw
            .split(",")
            .map((s) => s.trim())
            .filter((s) => s.length > 0);

        if (!key || !display || !value) {
            alert("Field key, display name, and value are required.");
            return;
        }

        await fetch("/api/profile", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ field_key: key, display_name: display, field_value: value, category: category, aliases: aliases }),
        });

        document.getElementById("modal-profile-edit").classList.add("hidden");
        await loadProfiles();
    });

    // Reset Profiles to Default Seed
    document.getElementById("btn-reset-profile").addEventListener("click", async () => {
        if (confirm("Reset profile database to original 18 seed entries?")) {
            await fetch("/api/profile/seed/reset", { method: "POST" });
            await loadProfiles();
        }
    });

    // Export Profile JSON
    document.getElementById("btn-export-profile").addEventListener("click", () => {
        const dataStr = "data:text/json;charset=utf-8," + encodeURIComponent(JSON.stringify(profilesList, null, 2));
        const dlAnchor = document.createElement("a");
        dlAnchor.setAttribute("href", dataStr);
        dlAnchor.setAttribute("download", "omniform_profile_backup.json");
        dlAnchor.click();
    });

    // Import Profile JSON
    document.getElementById("file-import-profile").addEventListener("change", async (e) => {
        const file = e.target.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = async (ev) => {
            try {
                const parsed = JSON.parse(ev.target.result);
                if (Array.isArray(parsed)) {
                    await fetch("/api/profile/import", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify(parsed),
                    });
                    alert(`Successfully imported ${parsed.length} profile fields.`);
                    await loadProfiles();
                } else {
                    alert("Invalid JSON format. Expected an array of profile objects.");
                }
            } catch (err) {
                alert("JSON parsing error: " + err.message);
            }
        };
        reader.readAsText(file);
    });

    document.getElementById("input-profile-search").addEventListener("input", renderProfilesTable);
    document.getElementById("select-profile-category").addEventListener("change", renderProfilesTable);

    // =========================================================================
    // 6. Tab 3: MCQ Memory Bank (Cache)
    // =========================================================================

    async function loadMCQCache() {
        try {
            const resp = await fetch("/api/cache?limit=100");
            const data = await resp.json();
            cacheList = data.items || [];
            document.getElementById("tab-badge-cache").innerText = data.total || 0;
            renderCacheCards();
        } catch (e) {
            console.error("Failed to load cache:", e);
        }
    }

    function renderCacheCards() {
        const container = document.getElementById("cache-cards-container");
        const query = document.getElementById("input-cache-search").value.toLowerCase().trim();

        const filtered = cacheList.filter((c) => {
            return (
                !query ||
                c.question_text.toLowerCase().includes(query) ||
                JSON.stringify(c.correct_answer).toLowerCase().includes(query)
            );
        });

        if (filtered.length === 0) {
            container.innerHTML = `<div class="text-center py-8 text-slate-500 text-sm">No solved MCQ questions stored in memory cache.</div>`;
            return;
        }

        container.innerHTML = filtered
            .map(
                (c) => `
            <div class="bg-slate-900 border border-slate-800 rounded-xl p-4 shadow-sm hover:border-slate-700 transition-colors">
                <div class="flex items-center justify-between text-xs mb-2">
                    <span class="font-mono text-slate-500">${c.question_hash.substring(0, 16)}...</span>
                    <div class="flex items-center gap-2">
                        <span class="px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-400 font-semibold border border-emerald-500/30 text-[11px]">
                            ${Math.round(c.confidence * 100)}% Conf
                        </span>
                        <span class="text-slate-400 font-mono text-[11px]">${c.source_model}</span>
                        <button class="btn-del-cache text-slate-500 hover:text-rose-400 ml-2" data-hash="${c.question_hash}" title="Delete entry">
                            <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
                        </button>
                    </div>
                </div>
                <div class="font-semibold text-slate-100 text-sm mb-3">${c.question_text}</div>
                <div class="bg-slate-950 p-2.5 rounded-lg border border-slate-800 text-xs flex items-center justify-between">
                    <span class="text-slate-400 font-medium">Verified Answer:</span>
                    <span class="font-bold text-emerald-400 font-mono">${Array.isArray(c.correct_answer) ? c.correct_answer.join(", ") : c.correct_answer}</span>
                </div>
                ${c.reasoning ? `<p class="text-xs text-slate-400 italic mt-2 border-l-2 border-indigo-500/40 pl-2">${c.reasoning}</p>` : ""}
            </div>
        `
            )
            .join("");

        lucide.createIcons();

        document.querySelectorAll(".btn-del-cache").forEach((btn) => {
            btn.onclick = async () => {
                const hash = btn.dataset.hash;
                await fetch(`/api/cache/${hash}`, { method: "DELETE" });
                await loadMCQCache();
            };
        });
    }

    document.getElementById("btn-clear-cache").addEventListener("click", async () => {
        if (confirm("Flush entire QA memory cache?")) {
            await fetch("/api/cache", { method: "DELETE" });
            await loadMCQCache();
        }
    });

    document.getElementById("input-cache-search").addEventListener("input", renderCacheCards);

    // =========================================================================
    // 7. Tab 4: AI Settings & Diagnostics
    // =========================================================================

    async function loadSettings() {
        try {
            const resp = await fetch("/api/settings");
            const data = await resp.json();

            document.getElementById("setting-ollama-url").value = data.OLLAMA_BASE_URL || "";
            document.getElementById("setting-primary-model").value = data.PRIMARY_LOCAL_MODEL || "";
            document.getElementById("setting-fallback-model").value = data.FALLBACK_LOCAL_MODEL || "";
            document.getElementById("setting-conf-threshold").value = data.CONFIDENCE_THRESHOLD || 0.75;
            document.getElementById("label-conf-val").innerText = data.CONFIDENCE_THRESHOLD || 0.75;

            document.getElementById("setting-gemini-key").placeholder = data.GEMINI_API_KEY_MASKED || "AIzaSy...";
            document.getElementById("setting-groq-key").placeholder = data.GROQ_API_KEY_MASKED || "gsk_...";

            // Cloud status pill in top bar
            const cloudBadge = document.getElementById("label-cloud-status");
            if (data.GEMINI_API_KEY_CONFIGURED || data.GROQ_API_KEY_CONFIGURED) {
                cloudBadge.innerText = "Cloud Fallback Active";
            } else {
                cloudBadge.innerText = "Local 3B Pure";
            }
        } catch (e) {
            console.error("Failed to load settings:", e);
        }
    }

    document.getElementById("setting-conf-threshold").addEventListener("input", (e) => {
        document.getElementById("label-conf-val").innerText = e.target.value;
    });

    document.getElementById("btn-save-settings").addEventListener("click", async () => {
        const payload = {
            OLLAMA_BASE_URL: document.getElementById("setting-ollama-url").value.trim(),
            PRIMARY_LOCAL_MODEL: document.getElementById("setting-primary-model").value.trim(),
            FALLBACK_LOCAL_MODEL: document.getElementById("setting-fallback-model").value.trim(),
            CONFIDENCE_THRESHOLD: parseFloat(document.getElementById("setting-conf-threshold").value),
        };

        const gemini = document.getElementById("setting-gemini-key").value.trim();
        if (gemini) payload.GEMINI_API_KEY = gemini;

        const groq = document.getElementById("setting-groq-key").value.trim();
        if (groq) payload.GROQ_API_KEY = groq;

        await fetch("/api/settings", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });

        alert("Runtime AI settings updated successfully!");
        await loadSettings();
        await checkSystemHealth();
    });

    // =========================================================================
    // 8. System Diagnostics & Model Selector
    // =========================================================================

    async function checkSystemHealth() {
        const pulse = document.getElementById("ollama-pulse");
        const selectModel = document.getElementById("select-active-model");
        const aiEngineLabel = document.getElementById("ai-engine-label");
        const cloudLabel = document.getElementById("label-cloud-status");

        try {
            const resp = await fetch("/api/health");
            const data = await resp.json();
            const cloudReady = Array.isArray(data.cloud_providers) && data.cloud_providers.some((p) => p.configured);

            if (data.ollama && data.ollama.status === "online") {
                pulse.className = "w-2.5 h-2.5 rounded-full bg-emerald-500 animate-pulse shadow-sm shadow-emerald-500";
                if (aiEngineLabel) aiEngineLabel.textContent = "Ollama:";
                if (cloudLabel) cloudLabel.textContent = cloudReady ? "Cloud Fallback Active" : "Cloud Fallback Unconfigured";
                const models = data.ollama.available_models || [];

                selectModel.innerHTML = "";
                models.forEach((m) => {
                    const opt = document.createElement("option");
                    opt.value = m;
                    opt.innerText = m;
                    selectModel.appendChild(opt);
                });

                // Pick primary model if matches
                if (models.includes("llama3.2:latest")) selectModel.value = "llama3.2:latest";
                else if (models.includes("qwen2.5:3b")) selectModel.value = "qwen2.5:3b";
                else if (models.length > 0) selectModel.value = models[0];
            } else if (cloudReady) {
                pulse.className = "w-2.5 h-2.5 rounded-full bg-cyan-400 animate-pulse shadow-sm shadow-cyan-400";
                if (aiEngineLabel) aiEngineLabel.textContent = "AI Mode:";
                if (cloudLabel) cloudLabel.textContent = "Cloud Primary Active";
                selectModel.innerHTML = `<option value="cloud">Cloud AI (Groq / Gemini)</option>`;
            } else {
                pulse.className = "w-2.5 h-2.5 rounded-full bg-amber-500 shadow-sm shadow-amber-500";
                if (aiEngineLabel) aiEngineLabel.textContent = "AI Mode:";
                if (cloudLabel) cloudLabel.textContent = "Add API Key in Settings";
                selectModel.innerHTML = `<option value="offline">No AI Engine Ready</option>`;
            }
        } catch (e) {
            pulse.className = "w-2.5 h-2.5 rounded-full bg-rose-500 shadow-sm shadow-rose-500";
            if (aiEngineLabel) aiEngineLabel.textContent = "AI Mode:";
            selectModel.innerHTML = `<option value="offline">Server Offline</option>`;
        }
    }

    document.getElementById("select-active-model").addEventListener("change", async (e) => {
        const chosen = e.target.value;
        if (chosen && chosen !== "offline" && chosen !== "detecting" && chosen !== "cloud") {
            await fetch("/api/settings", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ PRIMARY_LOCAL_MODEL: chosen }),
            });
            console.log("Primary model updated to:", chosen);
        }
    });

    // =========================================================================
    // 9. Tab Switching Manager
    // =========================================================================

    document.querySelectorAll(".tab-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
            const targetTab = btn.dataset.tab;
            switchTab(targetTab);
        });
    });

    document.querySelectorAll(".mobile-nav-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
            if (navigator.vibrate) navigator.vibrate(20);
            const targetTab = btn.dataset.tab;
            switchTab(targetTab);
        });
    });

    function switchTab(tabName) {
        activeTab = tabName;

        // Desktop button styling
        document.querySelectorAll(".tab-btn").forEach((b) => {
            if (b.dataset.tab === tabName) b.classList.add("active");
            else b.classList.remove("active");
        });

        // Mobile bottom navigation styling
        document.querySelectorAll(".mobile-nav-btn").forEach((b) => {
            if (b.dataset.tab === tabName) {
                b.classList.add("active", "bg-indigo-500/20", "text-indigo-300", "font-semibold");
                b.classList.remove("text-slate-400", "font-medium");
            } else {
                b.classList.remove("active", "bg-indigo-500/20", "text-indigo-300", "font-semibold");
                b.classList.add("text-slate-400", "font-medium");
            }
        });

        // Content toggles
        document.getElementById("tab-content-console").classList.toggle("hidden", tabName !== "console");
        document.getElementById("tab-content-profiles").classList.toggle("hidden", tabName !== "profiles");
        document.getElementById("tab-content-cache").classList.toggle("hidden", tabName !== "cache");
        document.getElementById("tab-content-settings").classList.toggle("hidden", tabName !== "settings");

        // Lazy loaders
        if (tabName === "profiles") loadProfiles();
        else if (tabName === "cache") loadMCQCache();
        else if (tabName === "settings") loadSettings();
    }

    // =========================================================================
    // 10. Mobile App Connect, QR Code & PWA Install Manager
    // =========================================================================

    const btnTopMobile = document.getElementById("btn-top-mobile-connect");
    const modalMobile = document.getElementById("modal-mobile-connect");
    const btnCloseMobile = document.getElementById("btn-close-mobile-modal");
    const btnCopyMobileUrl = document.getElementById("btn-copy-mobile-url");
    const mobileUrlDisplay = document.getElementById("mobile-lan-url-display");
    const mobileQrCanvas = document.getElementById("mobile-qr-canvas");

    let detectedMobileUrl = window.location.origin;

    async function loadNetworkInfo() {
        try {
            const resp = await fetch("/api/network/info");
            const data = await resp.json();
            if (data && data.mobile_url) {
                detectedMobileUrl = data.mobile_url;
            }
        } catch (e) {
            console.debug("Network info fetch error:", e);
        }
        if (mobileUrlDisplay) {
            mobileUrlDisplay.textContent = detectedMobileUrl;
        }
        // Generate QR code on canvas
        if (mobileQrCanvas && window.QRCode) {
            window.QRCode.toCanvas(mobileQrCanvas, detectedMobileUrl, {
                width: 192,
                margin: 1,
                color: {
                    dark: "#0f172a",
                    light: "#ffffff"
                }
            }, function (error) {
                if (error) console.error("QR Code generation error:", error);
            });
        }
    }

    if (btnTopMobile && modalMobile) {
        btnTopMobile.addEventListener("click", () => {
            modalMobile.classList.remove("hidden");
            loadNetworkInfo();
            if (window.lucide) lucide.createIcons();
        });
    }

    if (btnCloseMobile && modalMobile) {
        btnCloseMobile.addEventListener("click", () => {
            modalMobile.classList.add("hidden");
        });
    }

    if (btnCopyMobileUrl) {
        btnCopyMobileUrl.addEventListener("click", () => {
            navigator.clipboard.writeText(detectedMobileUrl).then(() => {
                btnCopyMobileUrl.textContent = "Copied!";
                setTimeout(() => { btnCopyMobileUrl.textContent = "Copy"; }, 2000);
            });
        });
    }

    // Mobile Modal Segmented Switcher (Answers Audit vs Screenshot)
    const btnModalAudit = document.getElementById("btn-modal-tab-audit");
    const btnModalPreview = document.getElementById("btn-modal-tab-preview");
    const colModalAudit = document.getElementById("submission-modal-audit-col");
    const colModalPreview = document.getElementById("submission-modal-preview-col");

    if (btnModalAudit && btnModalPreview && colModalAudit && colModalPreview) {
        btnModalAudit.addEventListener("click", () => {
            colModalAudit.classList.remove("hidden");
            colModalPreview.classList.add("hidden");
            btnModalAudit.className = "flex-1 py-1.5 rounded-lg bg-indigo-600 text-white font-semibold text-center transition-all";
            btnModalPreview.className = "flex-1 py-1.5 rounded-lg text-slate-400 font-medium text-center transition-all";
        });
        btnModalPreview.addEventListener("click", () => {
            colModalAudit.classList.add("hidden");
            colModalPreview.classList.remove("hidden");
            btnModalPreview.className = "flex-1 py-1.5 rounded-lg bg-indigo-600 text-white font-semibold text-center transition-all";
            btnModalAudit.className = "flex-1 py-1.5 rounded-lg text-slate-400 font-medium text-center transition-all";
        });
    }

    // PWA Service Worker Registration & Install Prompt
    let deferredInstallPrompt = null;
    const bannerPwaInstall = document.getElementById("banner-pwa-install");
    const btnPwaAction = document.getElementById("btn-pwa-install-action");
    const btnPwaDismiss = document.getElementById("btn-pwa-install-dismiss");

    window.addEventListener("beforeinstallprompt", (e) => {
        e.preventDefault();
        deferredInstallPrompt = e;
        if (bannerPwaInstall) {
            bannerPwaInstall.classList.remove("hidden");
            if (window.lucide) lucide.createIcons();
        }
    });

    if (btnPwaAction) {
        btnPwaAction.addEventListener("click", async () => {
            if (deferredInstallPrompt) {
                deferredInstallPrompt.prompt();
                const choice = await deferredInstallPrompt.userChoice;
                if (choice.outcome === "accepted") {
                    console.log("User accepted PWA installation");
                }
                deferredInstallPrompt = null;
                if (bannerPwaInstall) bannerPwaInstall.classList.add("hidden");
            }
        });
    }

    if (btnPwaDismiss && bannerPwaInstall) {
        btnPwaDismiss.addEventListener("click", () => {
            bannerPwaInstall.classList.add("hidden");
        });
    }

    // Register Service Worker
    if ("serviceWorker" in navigator) {
        navigator.serviceWorker.register("/sw.js").catch((err) => {
            console.debug("Service Worker registration skipped:", err);
        });
    }

    // =========================================================================
    // 10. UI/UX Enhancements Suite (Audio, Filters, Lightbox, Progress & Recents)
    // =========================================================================

    function setupAudioToggle() {
        const btnAudio = document.getElementById("btn-top-audio-toggle");
        const iconAudio = document.getElementById("icon-top-audio");
        const labelAudio = document.getElementById("label-top-audio");

        function updateAudioUI() {
            if (!btnAudio) return;
            if (soundEnabled) {
                if (labelAudio) labelAudio.textContent = "Sound: ON";
                if (iconAudio) iconAudio.setAttribute("data-lucide", "volume-2");
                btnAudio.className = "flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600/20 text-indigo-300 border border-indigo-500/30 font-medium transition-colors shadow-sm cursor-pointer";
            } else {
                if (labelAudio) labelAudio.textContent = "Sound: OFF";
                if (iconAudio) iconAudio.setAttribute("data-lucide", "volume-x");
                btnAudio.className = "flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-900 text-slate-500 border border-slate-800 font-medium transition-colors shadow-sm cursor-pointer";
            }
            if (window.lucide) lucide.createIcons();
        }

        if (btnAudio) {
            btnAudio.addEventListener("click", () => {
                soundEnabled = !soundEnabled;
                localStorage.setItem("gm_sound_enabled", soundEnabled ? "true" : "false");
                updateAudioUI();
                if (soundEnabled) playPopChime();
            });
            updateAudioUI();
        }
    }

    function updateLiveProgressBar(current, total) {
        const container = document.getElementById("live-progress-container");
        const bar = document.getElementById("live-progress-bar");
        const percentText = document.getElementById("live-progress-percent");
        const labelText = document.getElementById("live-progress-label");

        if (!container || !bar || !percentText) return;
        if (total <= 0) {
            container.classList.add("hidden");
            return;
        }

        container.classList.remove("hidden");
        const pct = Math.min(100, Math.round((current / total) * 100));
        bar.style.width = `${pct}%`;
        percentText.textContent = `${pct}%`;
        if (labelText) {
            labelText.textContent = `Processed ${current} of ${total} fields (${pct}%)`;
        }
    }

    function setupUrlHelpers() {
        const inputUrl = document.getElementById("input-form-url");
        const btnPasteUrl = document.getElementById("btn-paste-url");
        const btnClearUrl = document.getElementById("btn-clear-url");

        if (inputUrl && btnClearUrl) {
            inputUrl.addEventListener("input", () => {
                if (inputUrl.value.trim()) {
                    btnClearUrl.classList.remove("hidden");
                } else {
                    btnClearUrl.classList.add("hidden");
                }
            });

            btnClearUrl.addEventListener("click", () => {
                inputUrl.value = "";
                btnClearUrl.classList.add("hidden");
                inputUrl.focus();
                playPopChime();
            });
        }

        if (btnPasteUrl && inputUrl) {
            btnPasteUrl.addEventListener("click", async () => {
                try {
                    const text = await navigator.clipboard.readText();
                    if (text && text.trim().startsWith("http")) {
                        inputUrl.value = text.trim();
                        if (btnClearUrl) btnClearUrl.classList.remove("hidden");
                        playPopChime();
                    } else if (text) {
                        inputUrl.value = text.trim();
                        if (btnClearUrl) btnClearUrl.classList.remove("hidden");
                    }
                } catch (err) {
                    inputUrl.focus();
                }
            });
        }
    }

    function loadRecentForms() {
        const recentFormsList = document.getElementById("recent-forms-list");
        const recentFormsWrapper = document.getElementById("recent-forms-wrapper");
        if (!recentFormsList || !recentFormsWrapper) return;

        let recent = [];
        try {
            recent = JSON.parse(localStorage.getItem("gm_recent_forms") || "[]");
        } catch (e) { recent = []; }

        if (!recent || recent.length === 0) {
            recent = [
                { title: "Ethical Hacking Assignment 1", url: "https://docs.google.com/forms/d/e/1FAIpQLSfFyOELNvVCCEpa1Mt-eNy8Coj4WW8domJL8MD5xx09L77MHA/viewform" }
            ];
        }

        recentFormsList.innerHTML = "";
        recent.forEach((item) => {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "px-2.5 py-1 rounded-lg bg-slate-900 hover:bg-indigo-600/30 text-slate-300 hover:text-indigo-300 border border-slate-800 hover:border-indigo-500/40 text-[11px] font-medium transition-all shrink-0 cursor-pointer flex items-center gap-1.5";
            btn.innerHTML = `<i data-lucide="file-text" class="w-3 h-3 text-indigo-400"></i><span>${escapeHtml(item.title || "Assignment")}</span>`;
            btn.addEventListener("click", () => {
                const urlInput = document.getElementById("input-form-url");
                if (urlInput) {
                    urlInput.value = item.url;
                    const clearBtn = document.getElementById("btn-clear-url");
                    if (clearBtn) clearBtn.classList.remove("hidden");
                    playPopChime();
                }
            });
            recentFormsList.appendChild(btn);
        });

        if (window.lucide) lucide.createIcons();
    }

    function saveRecentForm(url, title) {
        if (!url || !url.startsWith("http")) return;
        try {
            let recent = JSON.parse(localStorage.getItem("gm_recent_forms") || "[]");
            recent = recent.filter(r => r.url !== url);
            recent.unshift({
                url: url,
                title: title || "Form " + new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
            });
            if (recent.length > 5) recent = recent.slice(0, 5);
            localStorage.setItem("gm_recent_forms", JSON.stringify(recent));
            loadRecentForms();
        } catch (e) { }
    }

    function setupStreamFilters() {
        const filterBtns = document.querySelectorAll(".stream-filter-btn");
        const searchInput = document.getElementById("input-search-stream");

        filterBtns.forEach(btn => {
            btn.addEventListener("click", () => {
                filterBtns.forEach(b => {
                    b.classList.remove("active", "bg-indigo-600", "text-white");
                    b.classList.add("bg-slate-800/80", "text-slate-400");
                });
                btn.classList.add("active", "bg-indigo-600", "text-white");
                btn.classList.remove("bg-slate-800/80", "text-slate-400");

                if (btn.id === "filter-stream-all") activeStreamFilter = "all";
                else if (btn.id === "filter-stream-ai") activeStreamFilter = "ai";
                else if (btn.id === "filter-stream-profile") activeStreamFilter = "profile";
                else if (btn.id === "filter-stream-edited") activeStreamFilter = "edited";

                applyStreamFilters();
            });
        });

        if (searchInput) {
            searchInput.addEventListener("input", applyStreamFilters);
        }
    }

    function applyStreamFilters() {
        const searchInput = document.getElementById("input-search-stream");
        const query = (searchInput ? searchInput.value : "").trim().toLowerCase();
        const container = document.getElementById("stream-container");
        if (!container) return;

        const cards = container.querySelectorAll('[id^="stream-q-"]');
        cards.forEach(card => {
            const tier = card.getAttribute("data-tier") || "";
            const isEdited = card.getAttribute("data-edited") === "true";
            const textContent = (card.textContent || "").toLowerCase();

            let matchesCategory = true;
            if (activeStreamFilter === "ai") {
                matchesCategory = (tier !== "TIER_0_FUZZY" && tier !== "HUMAN_INPUT");
            } else if (activeStreamFilter === "profile") {
                matchesCategory = (tier === "TIER_0_FUZZY" || tier === "HUMAN_INPUT");
            } else if (activeStreamFilter === "edited") {
                matchesCategory = isEdited;
            }

            let matchesSearch = true;
            if (query) {
                matchesSearch = textContent.includes(query);
            }

            if (matchesCategory && matchesSearch) {
                card.style.display = "";
            } else {
                card.style.display = "none";
            }
        });
    }

    function updateFilterCounts() {
        const container = document.getElementById("stream-container");
        if (!container) return;
        const cards = container.querySelectorAll('[id^="stream-q-"]');
        let total = cards.length;
        let ai = 0;
        let profile = 0;
        let edited = 0;

        cards.forEach(c => {
            const tier = c.getAttribute("data-tier") || "";
            if (c.getAttribute("data-edited") === "true") edited++;
            if (tier === "TIER_0_FUZZY" || tier === "HUMAN_INPUT") profile++;
            else ai++;
        });

        const elAll = document.getElementById("count-filter-all");
        const elAi = document.getElementById("count-filter-ai");
        const elProf = document.getElementById("count-filter-profile");
        const elEdit = document.getElementById("count-filter-edited");

        if (elAll) elAll.textContent = total;
        if (elAi) elAi.textContent = ai;
        if (elProf) elProf.textContent = profile;
        if (elEdit) elEdit.textContent = edited;
    }

    function setupScreenshotLightbox() {
        const lightboxModal = document.getElementById("modal-preview-lightbox");
        const btnClose = document.getElementById("btn-close-lightbox");

        if (btnClose && lightboxModal) {
            btnClose.addEventListener("click", () => {
                lightboxModal.classList.add("hidden");
            });
            lightboxModal.addEventListener("click", (e) => {
                if (e.target === lightboxModal) {
                    lightboxModal.classList.add("hidden");
                }
            });
        }
    }

    // =========================================================================
    // 11. Application Bootstrap
    // =========================================================================

    window.addEventListener("DOMContentLoaded", async () => {
        initWebSocket();
        setupAudioToggle();
        setupStreamFilters();
        setupUrlHelpers();
        loadRecentForms();
        setupScreenshotLightbox();
        await checkSystemHealth();
        await loadSettings();
        await loadProfiles();
        await loadMCQCache();
    });
})();

