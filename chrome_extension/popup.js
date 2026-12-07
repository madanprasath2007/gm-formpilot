/**
 * OmniForm AI: Chrome Extension Popup Controller
 * Connects popup UI with local backend orchestrator and active browser tab.
 */

const BACKEND_URL = "http://localhost:8000";

document.addEventListener("DOMContentLoaded", async () => {
  const statusBadge = document.getElementById("status-badge");
  const statusText = document.getElementById("status-text");
  const modelVal = document.getElementById("val-model");
  const dbVal = document.getElementById("val-db");
  const profilesVal = document.getElementById("val-profiles");

  // 1. Fetch Backend Diagnostics
  try {
    const healthResp = await fetch(`${BACKEND_URL}/api/health`);
    if (healthResp.ok) {
      const healthData = await healthResp.json();
      statusBadge.classList.remove("offline");
      statusText.innerText = "Online";

      const primaryModel = healthData.ollama?.available_models?.[0] || "qwen2.5:3b";
      modelVal.innerText = primaryModel;
      dbVal.innerText = healthData.database?.status === "healthy" ? "SQLite WAL" : "Unhealthy";
    } else {
      throw new Error("Health check non-200");
    }

    // 2. Fetch Profiles Count
    const profileResp = await fetch(`${BACKEND_URL}/api/profile`);
    if (profileResp.ok) {
      const profileData = await profileResp.json();
      profilesVal.innerText = `${profileData.total} Fields`;
    }
  } catch (err) {
    statusBadge.classList.add("offline");
    statusText.innerText = "Offline";
    modelVal.innerText = "Backend Disconnected";
    console.warn("Could not reach backend:", err);
  }

  // Action: Trigger Auto-Fill on Active Tab
  document.getElementById("btn-trigger-autofill").addEventListener("click", async () => {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab) return;

    if (!tab.url || !tab.url.includes("docs.google.com/forms")) {
      alert("Please open an active Google Form tab (https://docs.google.com/forms/...) to use OmniForm AI.");
      return;
    }

    // Execute autofill trigger on content script
    chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => {
        const btn = document.getElementById("omniform-btn-autofill");
        if (btn) btn.click();
        else alert("OmniForm AI HUD not found. Refresh the Google Form tab.");
      },
    });

    window.close();
  });

  // Action: Google Workspace Sign-in
  document.getElementById("btn-open-login").addEventListener("click", async () => {
    try {
      await fetch(`${BACKEND_URL}/api/automation/login-session`, { method: "POST" });
    } catch (e) {
      chrome.tabs.create({ url: "https://accounts.google.com" });
    }
    window.close();
  });

  // Action: Open Backend API Docs
  document.getElementById("btn-open-dashboard").addEventListener("click", () => {
    chrome.tabs.create({ url: `${BACKEND_URL}/docs` });
    window.close();
  });
});

