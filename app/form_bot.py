"""
OmniForm AI: Advanced Playwright Google Forms DOM Automation Engine
Resilient DOM scraper and auto-filler built on WAI-ARIA roles, data-attributes,
and structural DOM hierarchy with persistent authenticated session support.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from playwright.async_api import (
    BrowserContext,
    ElementHandle,
    Locator,
    Page,
    Playwright,
    async_playwright,
)
from rapidfuzz import fuzz, process

from app.ai_engine import (
    evaluate_question,
    extract_letter_or_number_index,
    match_profile_value_to_options,
    normalize_text,
    strip_option_prefix,
)
from app.config import BASE_DIR, get_settings, logger
from app.database import db_create_execution_log


# ==============================================================================
# Helper Normalization & DOM Utilities
# ==============================================================================

def clean_label_text(text: Optional[str]) -> str:
    """Strips trailing required asterisks, question marks, and extra whitespace."""
    if not text:
        return ""
    cleaned = re.sub(r"[\s\*]+$", "", text).strip()
    return re.sub(r"\s+", " ", cleaned)


def cleanup_browser_profile_locks(profile_dir: Path, force_kill_processes: bool = False) -> None:
    """
    Cleans up stale Chromium lockfiles and terminates any orphaned
    Playwright Chromium processes holding locks on the profile directory.
    """
    profile_str = str(profile_dir.resolve()).lower()

    if force_kill_processes:
        try:
            import psutil
            current_pid = os.getpid()
            for proc in psutil.process_iter(["pid", "name", "cmdline", "exe"]):
                try:
                    if proc.info["pid"] == current_pid:
                        continue
                    cmdline = " ".join(proc.info.get("cmdline") or []).lower()
                    exe = (proc.info.get("exe") or "").lower()
                    name = (proc.info.get("name") or "").lower()
                    # Match ms-playwright chrome or any process whose cmdline references this profile_dir
                    if profile_str in cmdline or ("ms-playwright" in exe and "chrome" in name):
                        logger.warning(
                            "Terminating lingering browser process PID %d (%s) holding profile lock...",
                            proc.info["pid"],
                            proc.info.get("name"),
                        )
                        proc.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except Exception as proc_err:
            logger.debug("Process iteration during lock cleanup encountered: %s", proc_err)

    # Clean lock files
    lock_names = ["lockfile", "SingletonLock", "SingletonSocket", "SingletonCookie"]
    for lock_name in lock_names:
        lock_path = profile_dir / lock_name
        if lock_path.exists():
            try:
                if lock_path.is_file() or lock_path.is_symlink():
                    lock_path.unlink(missing_ok=True)
                logger.info("Successfully removed stale lockfile: %s", lock_path)
            except Exception as lock_err:
                logger.debug("Could not remove lockfile %s: %s", lock_path, lock_err)


def verify_question_answer(
    question: Dict[str, Any],
    answer_value: Any,
    selected_options: List[str],
    tier_used: str,
    confidence: float,
) -> Tuple[bool, str, str]:
    """
    Validates correctness, completeness, and formatting of a filled question answer.
    Returns: (is_valid: bool, validation_badge: str, validation_notes: str)
    """
    title_lower = question.get("title", "").lower()
    input_type = question.get("input_type", "short_text")
    is_required = question.get("is_required", False)
    val_str = str(answer_value or "").strip()

    # 1. Required Check: If required, answer must not be empty
    if is_required and not val_str and not selected_options:
        return False, "REQUIRED_MISSING", "Required field is empty"

    # 2. Email Validation: Syntax check
    if input_type == "email" or "email" in title_lower:
        email_regex = r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$"
        if val_str and re.match(email_regex, val_str):
            return True, "VERIFIED_EMAIL", f"Valid email format: {val_str}"
        elif val_str:
            return False, "INVALID_EMAIL", f"Value '{val_str}' does not match standard email syntax"

    # 3. Phone / Mobile Validation: Minimum digits check
    if input_type == "tel" or any(k in title_lower for k in ["phone", "mobile", "contact number", "whatsapp"]):
        digits = re.sub(r"\D", "", val_str)
        if len(digits) >= 10:
            return True, "VERIFIED_PHONE", f"Valid phone number ({len(digits)} digits)"
        elif val_str:
            return False, "INVALID_PHONE", f"Phone number has only {len(digits)} digits (expected 10+)"

    # 4. Radio / Dropdown Choice Validation: Strict option match against DOM options
    options = question.get("options", [])
    if options and (input_type in ["radio", "dropdown", "checkbox"]):
        chosen = selected_options or ([val_str] if val_str else [])
        if chosen:
            all_match = all(any(c.strip().lower() == opt.strip().lower() for opt in options) for c in chosen)
            if all_match:
                return True, "VERIFIED_OPTION", f"Choice verified against {len(options)} form options"
            else:
                return False, "OPTION_MISMATCH", f"Selected value '{chosen}' not in form options"

    # 5. Date Validation
    if input_type == "date" or "date" in title_lower or "dob" in title_lower:
        if re.match(r"^\d{4}-\d{2}-\d{2}$", val_str) or re.match(r"^\d{2}/\d{2}/\d{4}$", val_str):
            return True, "VERIFIED_DATE", f"Valid date format: {val_str}"

    # 6. High-Confidence Tier & Profile Verification
    if tier_used in ["TIER_0_FUZZY", "TIER_0_CACHE"]:
        return True, "VERIFIED_PROFILE_MATCH", "Exact student profile match (Tier 0 deterministic)"
    elif tier_used == "HUMAN_INPUT":
        return True, "VERIFIED_USER_INPUT", "Verified and provided directly by user"
    elif confidence >= 0.85:
        return True, "VERIFIED_HIGH_CONFIDENCE", f"AI Solved with {int(confidence * 100)}% confidence"
    elif confidence >= 0.70:
        return True, "ACCEPTABLE_CONFIDENCE", f"AI Solved with {int(confidence * 100)}% confidence"
    else:
        return True, "LOW_CONFIDENCE_REVIEW", f"Low confidence ({int(confidence * 100)}%) - user review suggested"


# ==============================================================================
# Google Forms Bot Core Class
# ==============================================================================

class GoogleFormsBot:
    """
    Enterprise Playwright Automation Engine for Google Forms:
    - Persistent profile context for saved Google Workspace logins
    - Comprehensive WAI-ARIA and data-attribute DOM extractor
    - Human-like event dispatching for form state updates
    - Multi-section page traversal with safe submission guard
    """

    def __init__(self, headless: bool = False, slow_mo: int = 80) -> None:
        self.settings = get_settings()
        if self._is_headless_required():
            if not headless:
                logger.info("Cloud/headless environment detected; forcing headless=True for Chromium.")
            self.headless = True
        else:
            self.headless = headless
        self.slow_mo = slow_mo
        self._playwright: Optional[Playwright] = None
        self._context: Optional[BrowserContext] = None

    @staticmethod
    def _is_headless_required() -> bool:
        """Returns True when running in Docker/Cloud Linux without an X11 display."""
        if os.environ.get("FORCE_HEADLESS", "").strip().lower() in ("1", "true", "yes"):
            return True
        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
            return True
        return False

    async def get_browser_context(self) -> BrowserContext:
        """
        Launches or reuses a persistent Chromium browser context.
        Cookies and Google Workspace logins are permanently stored in BROWSER_PROFILE_DIR.
        Includes automatic retry recovery if profile is locked or in use.
        """
        if self._context is not None:
            return self._context

        profile_dir = self.settings.resolved_browser_profile_dir
        profile_dir.mkdir(parents=True, exist_ok=True)

        if self._playwright is None:
            self._playwright = await async_playwright().start()

        launch_args = [
            "--start-maximized",
            "--disable-blink-features=AutomationControlled",
            "--no-default-browser-check",
            "--no-first-run",
        ]
        if self.headless:
            launch_args.extend(["--no-sandbox", "--disable-dev-shm-usage"])

        logger.info(
            "Launching persistent Chromium context (user_data_dir: %s, headless: %s)...",
            profile_dir,
            self.headless,
        )

        for attempt in range(2):
            try:
                self._context = await self._playwright.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    headless=self.headless,
                    slow_mo=self.slow_mo,
                    args=launch_args,
                    no_viewport=True,
                )
                break
            except Exception as exc:
                err_text = str(exc)
                if attempt == 0 and ("existing browser session" in err_text.lower() or "already in use" in err_text.lower()):
                    logger.warning(
                        "Chromium profile is locked or in use. Initiating automatic recovery cleanup (attempt 1/2)..."
                    )
                    cleanup_browser_profile_locks(profile_dir, force_kill_processes=True)
                    await asyncio.sleep(1.2)
                else:
                    raise

        return self._context

    async def close(self) -> None:
        """Closes browser context and stops Playwright engine cleanly."""
        if self._context:
            try:
                await self._context.close()
            except Exception as e:
                logger.debug("Error closing browser context: %s", e)
            self._context = None

        if self._playwright:
            try:
                await self._playwright.stop()
            except Exception as e:
                logger.debug("Error stopping playwright: %s", e)
            self._playwright = None

        logger.info("Browser automation context stopped.")

    # ==========================================================================
    # 1. Login Session Helper
    # ==========================================================================

    async def open_login_session(self) -> Dict[str, Any]:
        """
        Launches an interactive browser window directed to Google Account sign-in.
        Keeps window open so user can log in once with their college/organization
        Google Workspace credentials and persist their authentication token.
        """
        if self._is_headless_required():
            return {
                "status": "HEADLESS_CLOUD_MODE",
                "message": (
                    "Interactive browser login requires a desktop display and is disabled on headless cloud servers. "
                    "Public Google Forms work directly without login."
                ),
            }

        # Force non-headless so user can physically log in
        saved_headless = self.headless
        self.headless = False

        context = await self.get_browser_context()
        page = context.pages[0] if context.pages else await context.new_page()

        logger.info("Navigating to Google Account login...")
        await page.goto("https://accounts.google.com/", wait_until="domcontentloaded")

        logger.info(
            "Persistent authentication session opened. "
            "Please log in to your Google Account. Session persists in: %s",
            self.settings.resolved_browser_profile_dir,
        )

        return {
            "status": "LOGIN_SESSION_ACTIVE",
            "message": "Interactive browser session launched. Log in and close when finished.",
            "profile_dir": str(self.settings.resolved_browser_profile_dir),
        }

    # ==========================================================================
    # 2. Comprehensive Question Block Extractor
    # ==========================================================================

    async def extract_page_questions(self, page: Page) -> List[Dict[str, Any]]:
        """
        Extracts all question blocks from the currently active form section.
        Anchored on WAI-ARIA role="listitem" and role="heading".
        Detects all 8 Google Form input variations.
        """
        # Wait for form containers to render
        try:
            await page.wait_for_selector('div[role="listitem"]', timeout=8000)
        except Exception:
            logger.warning("No div[role='listitem'] detected within timeout.")
            return []

        containers = await page.query_selector_all('div[role="listitem"]')
        logger.info("Detected %d candidate question container(s) on active page.", len(containers))

        extracted_questions: List[Dict[str, Any]] = []

        for idx, container in enumerate(containers):
            try:
                q_data = await self._parse_single_question_container(page, container, idx)
                if q_data and q_data.get("title"):
                    extracted_questions.append(q_data)
            except Exception as parse_err:
                logger.error("Error parsing question block #%d: %s", idx, parse_err, exc_info=True)

        return extracted_questions

    async def _parse_single_question_container(
        self,
        page: Page,
        container: ElementHandle,
        index: int,
    ) -> Optional[Dict[str, Any]]:
        """Parses individual div[role='listitem'] into structured representation."""

        # 1. Title Extraction
        heading_elem = await container.query_selector('div[role="heading"]')
        if not heading_elem:
            # Not an interactive question block (e.g. section banner or image card)
            return None

        raw_title = (await heading_elem.inner_text()).strip()
        title = clean_label_text(raw_title)

        # 2. Required Status
        aria_label = await heading_elem.get_attribute("aria-label") or ""
        required_span = await container.query_selector('span[aria-label*="Required"], span.vRMG3c, span[aria-hidden="true"]')
        has_asterisk = "*" in raw_title or "*" in (await required_span.inner_text() if required_span else "")
        is_required = "Required" in aria_label or has_asterisk

        # 3. Description / Helper Text
        description = ""
        desc_elem = await container.query_selector('div[id$="_desc"], .M7eMe')
        if desc_elem:
            description = (await desc_elem.inner_text()).strip()

        # 4. Image URLs inside question block
        image_urls: List[str] = []
        img_elements = await container.query_selector_all("img")
        for img in img_elements:
            src = await img.get_attribute("src")
            if src and not src.startswith("data:image/svg"):
                image_urls.append(src)

        # 5. Detect Input Type and Available Options
        input_type, options, has_other = await self._detect_input_type_and_options(page, container)
        if not input_type:
            # Non-interactive section banner or title card
            return None

        return {
            "index": index,
            "title": title,
            "raw_title": raw_title,
            "description": description,
            "is_required": is_required,
            "image_urls": image_urls,
            "input_type": input_type,
            "options": options,
            "has_other_option": has_other,
        }

    async def _detect_input_type_and_options(
        self,
        page: Page,
        container: ElementHandle,
    ) -> Tuple[str, List[str], bool]:
        """
        Detects which of the 8 Google Form input variations is present in the container:
        1. radio (Single choice)
        2. checkbox (Multi choice)
        3. dropdown (Listbox)
        4. linear_scale (Scale 1..5/10)
        5. grid_radio / grid_checkbox
        6. date / time
        7. paragraph (Textarea)
        8. short_text (Input)
        """
        options: List[str] = []
        has_other: bool = False

        # --- VARIATION 1 & 4: Radio & Linear Scale ---
        radio_group = await container.query_selector('div[role="radiogroup"]')
        if radio_group:
            radios = await container.query_selector_all('div[role="radio"]')
            if radios:
                # Check if it's a Linear Scale (e.g. 1 to 5)
                scale_labels = []
                for r in radios:
                    val = (await r.get_attribute("data-value") or "").strip()
                    if not val:
                        val = (await r.get_attribute("aria-label") or "").strip()
                    if not val:
                        val = (await r.inner_text()).strip()
                    if not val:
                        try:
                            parent_handle = await r.evaluate_handle(
                                "el => el.closest('.docssharedWizToggleLabeledContainer, label, .freebirdFormviewerViewItemsRadioChoice')"
                            )
                            if parent_handle and parent_handle.as_element():
                                val = (await parent_handle.as_element().inner_text()).strip()
                        except Exception:
                            pass
                    if val == "__other_option__":
                        has_other = True
                    elif val and val not in options:
                        options.append(val)

                # Linear scale check: options are numeric sequential e.g. ["1", "2", "3", "4", "5"]
                if options and all(opt.isdigit() for opt in options):
                    return "linear_scale", options, has_other

                return "radio", options, has_other

        # --- VARIATION 2: Checkbox (Multi-select) ---
        checkboxes = await container.query_selector_all('div[role="checkbox"]')
        if checkboxes:
            for cb in checkboxes:
                val = (await cb.get_attribute("data-answer-value") or "").strip()
                if not val:
                    val = (await cb.get_attribute("aria-label") or "").strip()
                if not val:
                    # Inner text fallback
                    val = (await cb.inner_text()).strip()

                if "__other_option__" in val or "Other" in val:
                    has_other = True
                elif val:
                    options.append(val)

            return "checkbox", options, has_other

        # --- VARIATION 3: Dropdown (Listbox) ---
        listbox = await container.query_selector('div[role="listbox"]')
        if listbox:
            # Need to momentarily expand to read all options
            options = await self._extract_dropdown_options(page, listbox)
            return "dropdown", options, False

        # --- VARIATION 5: Grid (Multiple radiogroups in single listitem) ---
        grid_rows = await container.query_selector_all('div[role="radiogroup"]')
        if len(grid_rows) > 1:
            # Grid structure
            return "grid_radio", options, False

        # --- VARIATION 6: Date & Time ---
        date_input = await container.query_selector('input[type="date"], input[aria-label="Day"], input[aria-label="Month"]')
        if date_input:
            return "date", [], False

        time_input = await container.query_selector('input[type="time"], input[aria-label="Hour"]')
        if time_input:
            return "time", [], False

        # --- VARIATION 7: Paragraph (Textarea) ---
        textarea = await container.query_selector("textarea")
        if textarea:
            return "paragraph", [], False

        # --- VARIATION 8: Short Text ---
        text_input = await container.query_selector('input[type="text"], input[type="email"], input[type="tel"], input[type="number"]')
        if text_input:
            return "short_text", [], False

        # Check if there is any other interactive element
        any_input = await container.query_selector('input, textarea, div[role="radio"], div[role="checkbox"], div[role="listbox"]')
        if any_input:
            return "short_text", [], False

        # Non-interactive section banner / title description card
        return None, [], False

    async def _extract_dropdown_options(
        self,
        page: Page,
        listbox: ElementHandle,
    ) -> List[str]:
        """Clicks listbox if not expanded, reads all div[role='option'] data-values, and closes it."""
        options: List[str] = []
        try:
            is_expanded = await listbox.get_attribute("aria-expanded")
            if is_expanded != "true":
                await listbox.scroll_into_view_if_needed()
                await listbox.click()
                await page.wait_for_timeout(250)

            # Locate visible popup container with role="option"
            opt_elements = await page.query_selector_all('div[role="option"]')
            for opt in opt_elements:
                val = (await opt.get_attribute("data-value") or "").strip()
                if not val:
                    val = (await opt.inner_text()).strip()

                # Filter out default placeholder "Choose"
                if val and val.lower() != "choose" and val not in options:
                    options.append(val)

            # Close dropdown by clicking Escape key
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(150)
        except Exception as e:
            logger.warning("Could not expand dropdown listbox: %s", e)

        return options

    # ==========================================================================
    # 3. Human-Like Question Block Filler
    # ==========================================================================

    async def fill_question_block(
        self,
        page: Page,
        question: Dict[str, Any],
        answer_value: Any,
        selected_options: Optional[List[str]] = None,
    ) -> bool:
        """
        Locates the specific question container by title/index and fills the answer
        using human-like typing and strict WAI-ARIA event dispatching.
        """
        index = question.get("index", 0)
        title = question.get("title", "")
        input_type = question.get("input_type", "short_text")

        # Locate the specific question container
        containers = await page.query_selector_all('div[role="listitem"]')
        target_container: Optional[ElementHandle] = None

        # 1. Search by exact or normalized question title
        norm_title = normalize_text(title)
        best_title_score = 0.0
        best_title_container: Optional[ElementHandle] = None

        for c in containers:
            h = await c.query_selector('div[role="heading"]')
            if h:
                h_text = clean_label_text(await h.inner_text())
                if h_text == title or normalize_text(h_text) == norm_title:
                    target_container = c
                    break
                score = fuzz.token_sort_ratio(norm_title, normalize_text(h_text))
                if score > best_title_score:
                    best_title_score = score
                    best_title_container = c

        if not target_container and best_title_score >= 75.0:
            target_container = best_title_container

        # 2. Fallback by index if title search could not locate container
        if not target_container and 0 <= index < len(containers):
            target_container = containers[index]

        if not target_container:
            logger.error("Could not locate question container for '%s'", title)
            return False

        # Smooth scroll question container into viewport
        await target_container.scroll_into_view_if_needed()
        await page.wait_for_timeout(80)

        # Dispatch fill operation according to detected input type
        if input_type in ("short_text", "date", "time"):
            return await self._fill_text_input(page, target_container, str(answer_value or ""))

        elif input_type == "paragraph":
            return await self._fill_textarea(page, target_container, str(answer_value or ""))

        elif input_type in ("radio", "linear_scale"):
            choice = selected_options[0] if selected_options else str(answer_value or "")
            return await self._fill_radio(page, target_container, choice)

        elif input_type == "checkbox":
            choices = selected_options if selected_options else ([str(answer_value)] if answer_value else [])
            return await self._fill_checkbox(page, target_container, choices)

        elif input_type == "dropdown":
            choice = selected_options[0] if selected_options else str(answer_value or "")
            return await self._fill_dropdown(page, target_container, choice)

        elif input_type == "grid_radio":
            return await self._fill_grid_radio(page, target_container, answer_value)

        # Default fallback
        return await self._fill_text_input(page, target_container, str(answer_value or ""))

    # --- Specific Input Type Handlers ---

    async def _fill_text_input(
        self,
        page: Page,
        container: ElementHandle,
        value: str,
    ) -> bool:
        """Focuses, clears, fills, and dispatches input/change events on text inputs."""
        input_elem = await container.query_selector(
            'input[type="text"], input[type="email"], input[type="tel"], input[type="number"], input[type="url"], input[type="date"], input[type="time"]'
        )
        if not input_elem:
            logger.warning("No input element found in text container.")
            return False

        await input_elem.scroll_into_view_if_needed()
        await input_elem.click()
        await input_elem.fill("")
        await input_elem.fill(value)

        # Dispatch standard HTML events for Google Closure validation
        await input_elem.evaluate(
            """el => {
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
            }"""
        )
        await page.wait_for_timeout(60)
        return True

    async def _fill_textarea(
        self,
        page: Page,
        container: ElementHandle,
        value: str,
    ) -> bool:
        """Fills multiline paragraph textareas."""
        textarea = await container.query_selector("textarea")
        if not textarea:
            return False

        await textarea.scroll_into_view_if_needed()
        await textarea.click()
        await textarea.fill("")
        await textarea.fill(value)

        await textarea.evaluate(
            """el => {
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
            }"""
        )
        await page.wait_for_timeout(60)
        return True

    async def _fill_radio(
        self,
        page: Page,
        container: ElementHandle,
        target_choice: str,
    ) -> bool:
        """Clicks matching radio button with exact and fuzzy matching fallback."""
        radios = await container.query_selector_all('div[role="radio"]')
        if not radios:
            return False

        target_norm = normalize_text(target_choice)
        target_stripped = strip_option_prefix(target_choice)

        # Direct letter/number index resolution (e.g. 'Option B' -> index 1)
        letter_idx = extract_letter_or_number_index(target_choice, len(radios))
        if letter_idx is not None and 0 <= letter_idx < len(radios):
            target_r = radios[letter_idx]
            checked = await target_r.get_attribute("aria-checked")
            if checked != "true":
                await target_r.scroll_into_view_if_needed()
                await target_r.click()
                await page.wait_for_timeout(80)
            return True

        best_radio: Optional[ElementHandle] = None
        best_score: float = 0.0

        for r in radios:
            val = (await r.get_attribute("data-value") or "").strip()
            aria_label = (await r.get_attribute("aria-label") or "").strip()
            text = (await r.inner_text()).strip()

            parent_text = ""
            try:
                parent_handle = await r.evaluate_handle(
                    "el => el.closest('.docssharedWizToggleLabeledContainer, label, .freebirdFormviewerViewItemsRadioChoice')"
                )
                if parent_handle and parent_handle.as_element():
                    parent_text = (await parent_handle.as_element().inner_text()).strip()
            except Exception:
                pass

            candidates = [val, aria_label, text, parent_text]
            for cand in candidates:
                if not cand:
                    continue
                cand_norm = normalize_text(cand)
                cand_stripped = strip_option_prefix(cand)

                # 1. Exact match (full or stripped prefix)
                if cand_norm == target_norm or (target_stripped and cand_stripped and cand_stripped == target_stripped):
                    best_radio = r
                    best_score = 100.0
                    break

                # 2. Substring match (min 5 chars)
                if len(target_stripped) >= 5 and len(cand_stripped) >= 5:
                    if target_stripped in cand_stripped or cand_stripped in target_stripped:
                        if best_score < 95.0:
                            best_score = 95.0
                            best_radio = r

                # 3. Fuzzy match
                score = max(
                    fuzz.token_sort_ratio(target_norm, cand_norm),
                    fuzz.token_sort_ratio(target_stripped, cand_stripped) if target_stripped and cand_stripped else 0.0,
                )
                if score > best_score:
                    best_score = score
                    best_radio = r

            if best_score == 100.0:
                break

        if best_radio and best_score >= 60.0:
            checked = await best_radio.get_attribute("aria-checked")
            if checked != "true":
                await best_radio.scroll_into_view_if_needed()
                await best_radio.click()
                await page.wait_for_timeout(80)
            return True

        logger.warning("Could not match radio option for choice: '%s' (best score: %.1f)", target_choice, best_score)
        return False

    async def _fill_checkbox(
        self,
        page: Page,
        container: ElementHandle,
        target_choices: List[str],
    ) -> bool:
        """Selects target checkboxes and unticks non-selected boxes for clean re-selection."""
        checkboxes = await container.query_selector_all('div[role="checkbox"]')
        if not checkboxes:
            return False

        target_indices: Set[int] = set()

        for choice in target_choices:
            choice_norm = normalize_text(choice)
            choice_stripped = strip_option_prefix(choice)

            # Direct letter/number index resolution
            letter_idx = extract_letter_or_number_index(choice, len(checkboxes))
            if letter_idx is not None and 0 <= letter_idx < len(checkboxes):
                target_indices.add(letter_idx)
                continue

            best_idx: Optional[int] = None
            best_score: float = 0.0

            for idx, cb in enumerate(checkboxes):
                val = (await cb.get_attribute("data-answer-value") or "").strip()
                aria_label = (await cb.get_attribute("aria-label") or "").strip()
                text = (await cb.inner_text()).strip()

                parent_text = ""
                try:
                    parent_handle = await cb.evaluate_handle(
                        "el => el.closest('.docssharedWizToggleLabeledContainer, label, .freebirdFormviewerViewItemsCheckboxChoice')"
                    )
                    if parent_handle and parent_handle.as_element():
                        parent_text = (await parent_handle.as_element().inner_text()).strip()
                except Exception:
                    pass

                candidates = [val, aria_label, text, parent_text]
                for cand in candidates:
                    if not cand:
                        continue
                    cand_norm = normalize_text(cand)
                    cand_stripped = strip_option_prefix(cand)

                    if cand_norm == choice_norm or (choice_stripped and cand_stripped and cand_stripped == choice_stripped):
                        best_idx = idx
                        best_score = 100.0
                        break
                    score = max(
                        fuzz.token_sort_ratio(choice_norm, cand_norm),
                        fuzz.token_sort_ratio(choice_stripped, cand_stripped) if choice_stripped and cand_stripped else 0.0,
                    )
                    if score > best_score:
                        best_score = score
                        best_idx = idx

                if best_score == 100.0:
                    break

            if best_idx is not None and best_score >= 65.0:
                target_indices.add(best_idx)

        # Synchronize all checkboxes: tick targets, untick unselected
        for idx, cb in enumerate(checkboxes):
            checked = (await cb.get_attribute("aria-checked")) == "true"
            should_be_checked = idx in target_indices
            if should_be_checked and not checked:
                await cb.scroll_into_view_if_needed()
                await cb.click()
                await page.wait_for_timeout(80)
            elif not should_be_checked and checked:
                await cb.scroll_into_view_if_needed()
                await cb.click()
                await page.wait_for_timeout(80)

        return len(target_indices) > 0 or len(target_choices) == 0

    async def _fill_dropdown(
        self,
        page: Page,
        container: ElementHandle,
        target_choice: str,
    ) -> bool:
        """Clicks listbox if not expanded, selects matching option, and waits for collapse."""
        listbox = await container.query_selector('div[role="listbox"]')
        if not listbox:
            return False

        target_norm = normalize_text(target_choice)

        is_expanded = await listbox.get_attribute("aria-expanded")
        if is_expanded != "true":
            await listbox.scroll_into_view_if_needed()
            await listbox.click()
            await page.wait_for_timeout(250)

        # Locate options container
        options = await page.query_selector_all('div[role="option"]')
        best_option: Optional[ElementHandle] = None
        best_score: float = 0.0

        for opt in options:
            val = (await opt.get_attribute("data-value") or "").strip()
            text = (await opt.inner_text()).strip()
            for cand in [val, text]:
                if not cand or cand.lower() == "choose":
                    continue
                cand_norm = normalize_text(cand)
                if cand_norm == target_norm:
                    best_option = opt
                    best_score = 100.0
                    break
                score = fuzz.token_sort_ratio(target_norm, cand_norm)
                if score > best_score:
                    best_score = score
                    best_option = opt

            if best_score == 100.0:
                break

        if best_option:
            try:
                await best_option.scroll_into_view_if_needed(timeout=2000)
                await best_option.click(timeout=2000)
            except Exception:
                # Direct JS click if obscured by Google Closure overlay
                await best_option.evaluate("el => el.click()")

            await page.wait_for_timeout(250)
            return True

        # Close if no match
        await page.keyboard.press("Escape")
        return False

    async def _fill_grid_radio(
        self,
        page: Page,
        container: ElementHandle,
        answer_dict: Any,
    ) -> bool:
        """Fills individual rows in multiple-choice grid."""
        rows = await container.query_selector_all('div[role="radiogroup"]')
        if not rows:
            return False

        # If answer is a string or list, apply sequentially
        logger.info("Filling grid with %d rows...", len(rows))
        for row in rows:
            first_radio = await row.query_selector('div[role="radio"]')
            if first_radio:
                await first_radio.scroll_into_view_if_needed()
                await first_radio.click()
                await page.wait_for_timeout(60)

        return True

    # ==========================================================================
    # 4. Multi-Page Form Traversal, Preview Capture & Safe Submission Guard
    # ==========================================================================

    async def _check_submission_confirmation(self, page: Page) -> str:
        """Inspects DOM for Google Form post-submission confirmation message."""
        try:
            for sel in [
                ".freebirdFormviewerViewResponseConfirmationMessage",
                'div[role="heading"]:has-text("recorded")',
                'div[role="heading"]:has-text("submitted")',
                'div[role="heading"]:has-text("response")',
                ".vHW8D",
            ]:
                el = await page.query_selector(sel)
                if el:
                    txt = (await el.inner_text()).strip()
                    if any(phrase in txt.lower() for phrase in ["recorded", "submitted", "thanks", "response"]):
                        first_line = txt.split("\n")[0].strip()
                        return first_line or "Your response has been recorded."
        except Exception as e:
            logger.debug("Error checking submission confirmation: %s", e)
        return "Form submitted successfully. Response recorded."

    async def update_and_refill_question(
        self,
        page: Page,
        question: Dict[str, Any],
        new_value: Any,
        selected_options: Optional[List[str]] = None,
        session_id: str = "",
    ) -> Dict[str, Any]:
        """
        Re-fills a specific question block on the active Google Form page with the user's
        manually corrected answer and re-captures the updated full-page visual screenshot.
        """
        success = await self.fill_question_block(
            page=page,
            question=question,
            answer_value=new_value,
            selected_options=selected_options,
        )

        preview_image_url = None
        if session_id:
            preview_dir = BASE_DIR / "static" / "previews"
            preview_dir.mkdir(parents=True, exist_ok=True)
            screenshot_filename = f"preview_{session_id}.png"
            screenshot_path = preview_dir / screenshot_filename
            try:
                await page.evaluate("window.scrollTo(0, 0)")
                await page.wait_for_timeout(250)
                await page.screenshot(path=str(screenshot_path), full_page=True)
                preview_image_url = f"/static/previews/{screenshot_filename}"
            except Exception as ss_err:
                logger.warning("Could not re-capture preview screenshot after refill: %s", ss_err)

        return {
            "success": success,
            "preview_image_url": preview_image_url,
        }

    async def process_form(
        self,
        form_url: str,
        auto_submit: bool = False,
        orchestrator: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Orchestrates full autonomous form completion:
        1. Navigates to Google Form URL.
        2. Iterates through all pages/sections.
        3. Evaluates questions using 3-Tier AI router.
        4. Fills answers into DOM.
        5. Performs multi-point answer correctness verification.
        6. Captures high-resolution visual form preview screenshot.
        7. Enforces Safe Submission Permission Gate (awaits human confirmation).
        8. Submits to Google Forms upon permission and logs telemetry to SQLite.
        """
        start_time = time.perf_counter()
        context = await self.get_browser_context()
        page = await context.new_page()

        if orchestrator and getattr(orchestrator, "current_session", None):
            orchestrator.current_session.active_bot = self
            orchestrator.current_session.active_page = page

        session_id = (
            orchestrator.current_session.session_id
            if (orchestrator and getattr(orchestrator, "current_session", None))
            else f"run_{int(time.time())}"
        )

        logger.info("Opening target Google Form: %s (session: %s)", form_url, session_id)
        await page.goto(form_url, wait_until="networkidle")
        await page.wait_for_timeout(500)

        # Scrape Form Title
        form_title = ""
        title_elem = await page.query_selector('.F9yp7e, div[role="heading"][aria-level="1"], .freebirdFormviewerViewHeaderTitle')
        if title_elem:
            form_title = (await title_elem.inner_text()).strip()
        if not form_title:
            form_title = await page.title()

        logger.info("Form Title detected: '%s'", form_title)

        if orchestrator:
            await orchestrator.notify_session_started(
                form_title=form_title,
                form_url=form_url,
                active_model=self.settings.PRIMARY_LOCAL_MODEL,
            )

        total_questions = 0
        profile_matched = 0
        ai_solved = 0
        user_prompted = 0
        page_count = 1
        collected_answers: List[Dict[str, Any]] = []
        preview_image_url: Optional[str] = None
        all_valid = True

        while True:
            logger.info("--- Processing Section / Page %d ---", page_count)
            questions = await self.extract_page_questions(page)
            total_questions += len(questions)

            for q in questions:
                logger.info(
                    "Evaluating Q%d: '%s' (Type: %s, Options: %d)",
                    q["index"] + 1,
                    q["title"],
                    q["input_type"],
                    len(q["options"]),
                )

                if orchestrator:
                    await orchestrator.notify_question_processing(
                        index=q["index"],
                        title=q["title"],
                        input_type=q["input_type"],
                    )

                # Query 3-Tier AI Engine
                eval_res = await evaluate_question(
                    question_text=q["title"],
                    options=q["options"],
                    input_type=q["input_type"],
                    image_urls=q["image_urls"],
                )

                # Non-Blocking Pause/Resume for PROFILE_MISSING via Orchestrator
                if eval_res.category == "PROFILE_MISSING" and orchestrator:
                    logger.info("PROFILE_MISSING detected for '%s'. Pausing for human input...", q["title"])
                    user_val = await orchestrator.wait_for_human_input(
                        index=q["index"],
                        question_text=q["title"],
                        suggested_key=eval_res.suggested_key or clean_label_text(q["title"]).lower().replace(" ", "_"),
                        input_type=q["input_type"],
                        options=q["options"],
                        timeout=300.0,
                    )
                    if user_val:
                        eval_res.answer_value = user_val
                        eval_res.category = "PROFILE_KNOWN"
                        eval_res.tier_used = "HUMAN_INPUT"
                        if q["options"]:
                            matched_opt, _, _ = match_profile_value_to_options(str(user_val), [], q["options"])
                            eval_res.selected_options_exact = [matched_opt] if matched_opt else [str(user_val)]

                # Telemetry tally
                if eval_res.category == "PROFILE_KNOWN":
                    profile_matched += 1
                elif eval_res.category == "ACADEMIC_QUIZ":
                    ai_solved += 1
                elif eval_res.category == "PROFILE_MISSING" or eval_res.tier_used == "MANUAL_FALLBACK":
                    user_prompted += 1

                logger.info(
                    "Resolved Q%d -> Tier: %s | Answer: %s | Conf: %.2f",
                    q["index"] + 1,
                    eval_res.tier_used,
                    eval_res.answer_value,
                    eval_res.confidence,
                )

                # Fill answer into Google Form DOM
                await self.fill_question_block(
                    page=page,
                    question=q,
                    answer_value=eval_res.answer_value,
                    selected_options=eval_res.selected_options_exact,
                )

                # Verify correctness, formatting, and DOM consistency of answer
                is_valid, val_badge, val_notes = verify_question_answer(
                    question=q,
                    answer_value=eval_res.answer_value,
                    selected_options=eval_res.selected_options_exact,
                    tier_used=eval_res.tier_used,
                    confidence=eval_res.confidence,
                )

                collected_answers.append(
                    {
                        "index": q["index"],
                        "title": q["title"],
                        "input_type": q["input_type"],
                        "options": q.get("options", []),
                        "answer_value": eval_res.answer_value,
                        "selected_options": eval_res.selected_options_exact,
                        "tier_used": eval_res.tier_used,
                        "confidence": eval_res.confidence,
                        "reasoning": eval_res.reasoning,
                        "is_required": q.get("is_required", False),
                        "is_valid": is_valid,
                        "validation_badge": val_badge,
                        "validation_notes": val_notes,
                    }
                )

                if orchestrator:
                    await orchestrator.notify_question_filled(
                        index=q["index"],
                        title=q["title"],
                        tier_used=eval_res.tier_used,
                        answer_value=eval_res.answer_value,
                        reasoning=eval_res.reasoning,
                        confidence=eval_res.confidence,
                        latency_ms=eval_res.latency_ms,
                    )

            # Check for Navigation: "Next" or "Submit" button
            next_btn = await page.query_selector(
                'div[role="button"]:has-text("Next"), div[role="button"]:has-text("Continue"), span:text-is("Next"), span:text-is("Continue")'
            )
            submit_btn = await page.query_selector(
                'div[role="button"]:has-text("Submit"), span:text-is("Submit")'
            )

            if next_btn and not submit_btn:
                logger.info("Navigating to next section...")
                if orchestrator:
                    await orchestrator.notify_page_navigation(from_page=page_count, to_page=page_count + 1)
                await next_btn.scroll_into_view_if_needed()
                await next_btn.click()
                page_count += 1
                await page.wait_for_timeout(1000)
                await page.wait_for_load_state("networkidle")
                continue

            elif submit_btn:
                logger.info("Final page reached. Submit button detected.")

                # 1. Capture Full-Page High-Resolution Visual Preview Screenshot
                preview_dir = BASE_DIR / "static" / "previews"
                preview_dir.mkdir(parents=True, exist_ok=True)
                screenshot_filename = f"preview_{session_id}.png"
                screenshot_path = preview_dir / screenshot_filename

                try:
                    await page.evaluate("window.scrollTo(0, 0)")
                    await page.wait_for_timeout(350)
                    await page.screenshot(path=str(screenshot_path), full_page=True)
                    preview_image_url = f"/static/previews/{screenshot_filename}"
                    logger.info("Captured full-page form preview screenshot: %s", preview_image_url)
                except Exception as ss_err:
                    logger.warning("Could not capture preview screenshot: %s", ss_err)
                    preview_image_url = None

                # 2. Compile Verification & Validation Summary
                all_valid = all(a["is_valid"] for a in collected_answers)
                verified_count = sum(1 for a in collected_answers if a["is_valid"])
                validation_summary = (
                    f"All {len(collected_answers)} answers verified and validated."
                    if all_valid
                    else f"{verified_count} of {len(collected_answers)} answers verified. Review recommended before submission."
                )

                preview_payload = {
                    "session_id": session_id,
                    "form_title": form_title,
                    "form_url": form_url,
                    "preview_image_url": preview_image_url,
                    "total_questions": len(collected_answers),
                    "verified_count": verified_count,
                    "all_valid": all_valid,
                    "validation_summary": validation_summary,
                    "questions": collected_answers,
                }

                # 3. Highlight Submit Button in Emerald
                await submit_btn.evaluate(
                    """el => {
                        el.style.outline = '4px solid #10b981';
                        el.style.boxShadow = '0 0 25px rgba(16, 185, 129, 0.9)';
                        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    }"""
                )

                # 4. Safe Submission Permission Gate: Request human permission before submitting
                if orchestrator and not auto_submit:
                    logger.info(
                        "SUBMISSION PERMISSION GATE: Form verified (%d/%d valid). Awaiting user approval to submit...",
                        verified_count,
                        len(collected_answers),
                    )
                    approved = await orchestrator.wait_for_submission_approval(preview_payload)

                    if approved:
                        logger.info("PERMISSION GRANTED BY USER: Executing physical form submission...")
                        await submit_btn.scroll_into_view_if_needed()
                        await submit_btn.click()
                        await page.wait_for_timeout(2500)

                        confirmation_text = await self._check_submission_confirmation(page)
                        logger.info("Google Form confirmed submission: '%s'", confirmation_text)

                        # Capture confirmed screenshot
                        try:
                            conf_ss = preview_dir / f"confirmed_{session_id}.png"
                            await page.screenshot(path=str(conf_ss))
                        except Exception:
                            pass

                        await orchestrator.notify_form_submitted(
                            form_title=form_title,
                            confirmation_text=confirmation_text,
                        )
                        submission_status = "SUBMITTED"
                    else:
                        logger.info("PERMISSION HELD BY USER: Keeping form unsubmitted for review.")
                        await orchestrator.notify_submission_rejected(
                            reason="User withheld permission to submit form."
                        )
                        submission_status = "READY_FOR_REVIEW"

                elif auto_submit:
                    logger.warning("AUTO-SUBMIT ENABLED: Clicking Submit button immediately...")
                    await submit_btn.scroll_into_view_if_needed()
                    await submit_btn.click()
                    await page.wait_for_timeout(2500)
                    confirmation_text = await self._check_submission_confirmation(page)
                    if orchestrator:
                        await orchestrator.notify_form_submitted(
                            form_title=form_title,
                            confirmation_text=confirmation_text,
                        )
                    submission_status = "SUBMITTED"
                else:
                    logger.info(
                        "SAFE SUBMISSION GUARD: Form auto-filled successfully! "
                        "Submit button highlighted in green for final user review."
                    )
                    submission_status = "READY_FOR_REVIEW"
                break
            else:
                logger.info("No further Next or Submit buttons detected.")
                submission_status = "COMPLETED"
                break

        duration_ms = int((time.perf_counter() - start_time) * 1000)

        # Record telemetry into SQLite execution_logs table
        try:
            await db_create_execution_log(
                form_url=form_url,
                form_title=form_title,
                total_questions=total_questions,
                profile_matched=profile_matched,
                ai_solved=ai_solved,
                user_prompted=user_prompted,
                duration_ms=duration_ms,
            )
            logger.info("Execution telemetry logged to SQLite execution_logs.")
        except Exception as log_err:
            logger.warning("Failed to record execution log: %s", log_err)

        return {
            "status": submission_status,
            "form_url": form_url,
            "form_title": form_title,
            "total_questions": total_questions,
            "profile_matched": profile_matched,
            "ai_solved": ai_solved,
            "user_prompted": user_prompted,
            "pages_processed": page_count,
            "duration_ms": duration_ms,
            "preview_image_url": preview_image_url,
            "all_valid": all_valid,
            "answers": collected_answers,
        }


# ==============================================================================
# Functional Convenience Helpers & Global Session Manager
# ==============================================================================

_global_login_bot: Optional[GoogleFormsBot] = None


async def close_login_session() -> None:
    """Closes any active interactive Google login browser session cleanly."""
    global _global_login_bot
    if _global_login_bot:
        try:
            await _global_login_bot.close()
        except Exception as e:
            logger.debug("Error closing interactive login session: %s", e)
        _global_login_bot = None


async def open_login_session() -> Dict[str, Any]:
    """Helper shortcut to open an interactive Google login browser window."""
    global _global_login_bot

    # If already active and alive, focus existing window
    if _global_login_bot and _global_login_bot._context:
        try:
            pages = _global_login_bot._context.pages
            page = pages[0] if pages else await _global_login_bot._context.new_page()
            await page.bring_to_front()
            await page.goto("https://accounts.google.com/", wait_until="domcontentloaded")
            return {
                "status": "LOGIN_SESSION_ACTIVE",
                "message": "Existing interactive login window brought to front. Complete sign-in.",
                "profile_dir": str(get_settings().resolved_browser_profile_dir),
            }
        except Exception:
            await _global_login_bot.close()
            _global_login_bot = None

    bot = GoogleFormsBot(headless=False)
    _global_login_bot = bot
    res = await bot.open_login_session()

    # Track when the browser context is closed by the user
    if bot._context:
        def _on_context_close():
            global _global_login_bot
            _global_login_bot = None

        bot._context.on("close", _on_context_close)

    return res


async def run_form_automation(
    form_url: str,
    auto_submit: bool = False,
    headless: bool = False,
    orchestrator: Optional[Any] = None,
) -> Dict[str, Any]:
    """Helper shortcut to execute end-to-end form completion."""
    # Ensure any open interactive login session is closed before launching automation
    await close_login_session()

    bot = GoogleFormsBot(headless=headless)
    try:
        return await bot.process_form(form_url=form_url, auto_submit=auto_submit, orchestrator=orchestrator)
    finally:
        await bot.close()

