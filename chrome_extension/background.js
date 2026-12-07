/**
 * OmniForm AI: Chrome Extension Service Worker (Manifest V3)
 * Manages extension lifecycles, health state checks, and cross-tab telemetry.
 */

const BACKEND_BASE_URL = "http://localhost:8000";

chrome.runtime.onInstalled.addListener(() => {
  console.log("[OmniForm AI] Extension installed and background service worker active.");
  // Initialize default local settings
  chrome.storage.local.set({
    backendUrl: BACKEND_BASE_URL,
    autoScroll: true,
    showBadges: true,
    highlightSubmit: true,
  });
});

// Message hub between popup, content scripts, and backend
chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
  if (request.type === "CHECK_BACKEND_HEALTH") {
    fetch(`${BACKEND_BASE_URL}/api/health`)
      .then((res) => res.json())
      .then((data) => sendResponse({ success: true, data }))
      .catch((err) => sendResponse({ success: false, error: err.message }));
    return true; // Keep channel open for async response
  }

  if (request.type === "OPEN_DASHBOARD") {
    chrome.tabs.create({ url: "http://localhost:8000/docs" });
    sendResponse({ success: true });
    return false;
  }
});

