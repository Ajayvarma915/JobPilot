const API_BASE = "http://127.0.0.1:8000";

const elements = {
  select: document.getElementById("applicationSelect"),
  jobMeta: document.getElementById("jobMeta"),
  blockerSummary: document.getElementById("blockerSummary"),
  refreshBtn: document.getElementById("refreshBtn"),
  openPostingBtn: document.getElementById("openPostingBtn"),
  overwriteExisting: document.getElementById("overwriteExisting"),
  fillBtn: document.getElementById("fillBtn"),
  markAppliedBtn: document.getElementById("markAppliedBtn"),
  actionStatus: document.getElementById("actionStatus"),
  questionCount: document.getElementById("questionCount"),
  questionsList: document.getElementById("questionsList"),
  saveJobBtn: document.getElementById("saveJobBtn"),
  trackSavedJobBtn: document.getElementById("trackSavedJobBtn"),
  saveJobStatus: document.getElementById("saveJobStatus"),
};

let savedJobId = null;

let applications = [];
let selectedPreparation = null;
let selectedApplication = null;

function setStatus(message, type = "") {
  elements.actionStatus.textContent = message;
  elements.actionStatus.className = `status ${type}`.trim();
}

function safeHttpUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:"
      ? url.href
      : null;
  } catch {
    return null;
  }
}

async function apiRequest(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    method: options.method || "GET",
    headers: {
      Accept: "application/json",
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {}),
    },
    body: options.body,
    cache: "no-store",
  });

  const body = await response.json().catch(() => ({}));

  if (!response.ok) {
    const detail =
      typeof body.detail === "string"
        ? body.detail
        : JSON.stringify(
            body.detail || body || `HTTP ${response.status}`
          );

    throw new Error(detail);
  }

  return body;
}

function createOption(value, text) {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = text;
  return option;
}

function renderQuestions(questions) {
  elements.questionsList.replaceChildren();

  const validQuestions = Array.isArray(questions) ? questions : [];
  elements.questionCount.textContent = String(validQuestions.length);

  if (validQuestions.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent =
      "No custom questions saved for this application.";

    elements.questionsList.append(empty);
    return;
  }

  validQuestions.forEach((item, index) => {
    const card = document.createElement("div");
    card.className = "question";

    const title = document.createElement("div");
    title.className = "question-title";
    title.textContent = `${index + 1}. ${
      item.question || "Question not specified"
    }`;

    const answer = document.createElement("div");
    answer.className = "question-answer";
    answer.textContent = item.answer || "No answer saved yet.";

    const copyButton = document.createElement("button");
    copyButton.className = "copy-answer";
    copyButton.textContent = "Copy answer";
    copyButton.disabled = !(item.answer || "").trim();

    copyButton.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(item.answer);

        setStatus(
          "Answer copied. Review it before pasting into the employer form.",
          "success"
        );
      } catch {
        setStatus(
          "Could not copy the answer. Select and copy it manually.",
          "error"
        );
      }
    });

    card.append(title, answer, copyButton);
    elements.questionsList.append(card);
  });
}

function renderPreparation(prep) {
  selectedPreparation = prep;

  const job = prep?.job || {};

  const title = `${
    job.title || selectedApplication?.job?.title || "Role"
  } — ${
    job.company || selectedApplication?.job?.company || "Company"
  }`;

  elements.jobMeta.textContent =
    `${title}\n` +
    `${
      job.location ||
      selectedApplication?.job?.location ||
      "Location not specified"
    }\n` +
    `Status: ${
      prep.application_status ||
      selectedApplication?.status ||
      "unknown"
    }` +
    (
      prep.resume_filename
        ? `\nResume selected: ${prep.resume_filename}`
        : "\nNo resume selected yet"
    );

  const blockers = Array.isArray(prep.blockers)
    ? prep.blockers
    : [];

  elements.blockerSummary.classList.toggle(
    "hidden",
    blockers.length === 0
  );

  elements.blockerSummary.textContent = blockers.length
    ? `${blockers.length} preparation item(s) to resolve:\n• ${blockers.join("\n• ")}`
    : "Preparation packet checks passed. Review the values on the employer page before continuing.";

  const postingUrl = safeHttpUrl(
    job.url || selectedApplication?.job?.url
  );

  elements.openPostingBtn.disabled = !postingUrl;
  elements.fillBtn.disabled = !prep || !selectedApplication;

  const applicationStatus =
    prep?.application_status || selectedApplication?.status || "";
  const alreadySubmitted = [
    "applied", "assessment", "interview", "offer", "rejected", "withdrawn",
  ].includes(applicationStatus);
  const canConfirmSubmission = applicationStatus === "ready_to_apply";

  elements.markAppliedBtn.disabled = !canConfirmSubmission;
  elements.markAppliedBtn.textContent = alreadySubmitted
    ? "Submission already recorded"
    : canConfirmSubmission
      ? "Confirm I submitted this application"
      : "Complete readiness before confirming submission";

  renderQuestions(prep.custom_questions);
}

async function loadPreparation(applicationId) {
  selectedPreparation = null;

  selectedApplication =
    applications.find(
      (item) => String(item.id) === String(applicationId)
    ) || null;

  elements.fillBtn.disabled = true;
  elements.openPostingBtn.disabled = true;
  elements.markAppliedBtn.disabled = true;
  elements.markAppliedBtn.textContent = "Loading application status…";
  elements.blockerSummary.classList.add("hidden");
  elements.jobMeta.textContent = "Loading preparation packet…";

  renderQuestions([]);

  if (!selectedApplication) return;

  try {
    const prep = await apiRequest(
      `/api/applications/${Number(applicationId)}/preparation`
    );

    renderPreparation(prep);

    setStatus(
      "Preparation packet loaded from your local JobPilot API.",
      "success"
    );
  } catch (error) {
    elements.jobMeta.textContent =
      "Could not load this preparation packet.";
    elements.markAppliedBtn.disabled = true;
    elements.markAppliedBtn.textContent = "Preparation unavailable";

    setStatus(`API error: ${error.message}`, "error");
  }
}

async function loadApplications(preferredId = "") {
  elements.refreshBtn.disabled = true;
  elements.select.disabled = true;

  setStatus("Connecting to local JobPilot API…");

  try {
    const result = await apiRequest(
      "/api/applications?limit=100&offset=0"
    );

    applications = Array.isArray(result.items)
      ? result.items
      : [];

    elements.select.replaceChildren();

    if (applications.length === 0) {
      elements.select.append(
        createOption("", "No tracked applications found")
      );

      selectedPreparation = null;
      selectedApplication = null;

      elements.jobMeta.textContent =
        "Track a job in JobPilot before preparing an employer application.";

      elements.fillBtn.disabled = true;
      elements.openPostingBtn.disabled = true;
      elements.markAppliedBtn.disabled = true;
      elements.markAppliedBtn.textContent = "Select an application first";

      renderQuestions([]);
      setStatus("No tracked applications found.");

      return;
    }

    applications.forEach((application) => {
      const job = application.job || {};

      const label = `${
        job.company || "Company"
      } — ${
        job.title || "Untitled role"
      } (${application.status || "saved"})`;

      elements.select.append(
        createOption(String(application.id), label)
      );
    });

    const chosen =
      applications.find(
        (item) => String(item.id) === String(preferredId)
      ) || applications[0];

    elements.select.value = String(chosen.id);

    await loadPreparation(chosen.id);
  } catch (error) {
    elements.select.replaceChildren(
      createOption("", "JobPilot API unavailable")
    );

    elements.jobMeta.textContent =
      "Start the local FastAPI server and refresh this extension.";

    elements.fillBtn.disabled = true;
    elements.openPostingBtn.disabled = true;
    elements.markAppliedBtn.disabled = true;
    elements.markAppliedBtn.textContent = "JobPilot API unavailable";

    setStatus(
      `Can't reach ${API_BASE}: ${error.message}`,
      "error"
    );
  } finally {
    elements.refreshBtn.disabled = false;
    elements.select.disabled = false;
  }
}

function fillSupportedFields(
  profile,
  coverLetterDraft,
  overwriteExisting
) {
  // This function runs on the employer page.
  // It only fills clearly identified, supported fields.
  // It never clicks buttons, submits forms, uploads files,
  // or answers employer-specific questions automatically.

  // The pure matching rules live in field_matcher.js, injected just before this function runs.
  const matcher = globalThis.JobPilotMatcher;

  if (!matcher) {
    return { error: "The JobPilot field matcher could not be loaded on this page." };
  }

  const normalize = matcher.normalize;

  const isVisible = (element) => {
    if (!(element instanceof HTMLElement)) return false;

    const style = window.getComputedStyle(element);

    return (
      style.display !== "none" &&
      style.visibility !== "hidden" &&
      Number(style.opacity || 1) !== 0 &&
      element.getClientRects().length > 0
    );
  };

  const labelFor = (element) => {
    const values = [
      element.getAttribute("aria-label"),
      element.getAttribute("placeholder"),
      element.getAttribute("name"),
      element.id,
      element.getAttribute("autocomplete"),
      element.getAttribute("data-testid"),
    ].filter(Boolean);

    if (element.id) {
      const safeId =
        window.CSS && CSS.escape
          ? CSS.escape(element.id)
          : element.id.replace(/[^a-zA-Z0-9_-]/g, "");

      const label = document.querySelector(
        `label[for="${safeId}"]`
      );

      if (label) values.push(label.textContent || "");
    }

    const parentLabel = element.closest("label");

    if (parentLabel) {
      values.push(parentLabel.textContent || "");
    }

    return normalize(values.join(" "));
  };

  const profileValue = (key) =>
    String(profile?.[key] || "").trim();

  const {
    full: fullName,
    first: firstName,
    last: lastName,
  } = matcher.splitName(profileValue("contact_name"));

  const answers = {
    first_name: firstName,
    last_name: lastName,
    full_name: fullName,
    email: profileValue("email"),
    phone: profileValue("phone"),
    current_location: profileValue("current_location"),
    linkedin_url: profileValue("linkedin_url"),
    github_url: profileValue("github_url"),
    portfolio_url: profileValue("portfolio_url"),
    current_employer: profileValue("current_employer"),
    current_title: profileValue("current_title"),
    years_experience: profileValue("years_experience"),
    notice_period: profileValue("notice_period"),
    work_authorization: profileValue("work_authorization"),
    requires_sponsorship: profileValue("requires_sponsorship"),
    salary_expectation: profileValue("salary_expectation"),
    cover_letter: String(coverLetterDraft || "").trim(),
  };

  const controls = Array.from(
    document.querySelectorAll("input, textarea, select")
  );

  const ignoredTypes = matcher.IGNORED_TYPES;

  const visibleControls = controls.filter((element) => {
    const type = normalize(element.getAttribute("type"));

    return (
      isVisible(element) &&
      !element.disabled &&
      !element.readOnly &&
      !ignoredTypes.includes(type)
    );
  });

  const formCount = Array.from(document.forms).filter(isVisible).length;

  const filled = [];
  const skippedExisting = [];
  const skippedUnsupported = [];
  const missingProfileValues = [];

  let recognizedFieldCount = 0;

  const classify = (element) =>
    matcher.classifyField(
      labelFor(element),
      normalize(element.getAttribute("type")),
      element.tagName
    );

  const setControlValue = (element, value, kind) => {
    if (element.tagName === "SELECT") {
      const chosen = matcher.pickSelectOption(
        Array.from(element.options).map((option) => ({
          value: option.value,
          text: option.textContent,
        })),
        value,
        kind
      );

      if (chosen === null) return false;

      element.value = chosen;
    } else {
      const prototype =
        element.tagName === "TEXTAREA"
          ? HTMLTextAreaElement.prototype
          : HTMLInputElement.prototype;

      const descriptor = Object.getOwnPropertyDescriptor(
        prototype,
        "value"
      );

      if (descriptor?.set) {
        descriptor.set.call(element, value);
      } else {
        element.value = value;
      }
    }

    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));

    return true;
  };

  for (const element of controls) {
    if (
      !isVisible(element) ||
      element.disabled ||
      element.readOnly
    ) {
      continue;
    }

    const kind = classify(element);

    if (!kind) continue;

    recognizedFieldCount += 1;

    const value = answers[kind];

    if (!value) {
      missingProfileValues.push(kind);
      continue;
    }

    if (
      element.value &&
      String(element.value).trim() &&
      !overwriteExisting
    ) {
      skippedExisting.push(labelFor(element) || kind);
      continue;
    }

    // A drop-down drawn as a text box cannot be filled by typing; say so instead of claiming it was filled.
    if (matcher.isCustomDropdown({ role: element.getAttribute("role"), ariaHasPopup: element.getAttribute("aria-haspopup") })) {
      skippedUnsupported.push(labelFor(element) || kind);
      continue;
    }

    const didFill = setControlValue(element, value, kind);

    if (didFill) {
      filled.push(labelFor(element) || kind);
    } else {
      skippedUnsupported.push(labelFor(element) || kind);
    }
  }

  return {
    filledCount: filled.length,
    filled,
    skippedExistingCount: skippedExisting.length,
    skippedExisting,
    unsupportedCount: skippedUnsupported.length,
    skippedUnsupported,
    recognizedFieldCount,
    visibleControlCount: visibleControls.length,
    formCount,
    pageTitle: document.title || "Untitled page",
    pageUrl: location.href,
    portal: matcher.detectPortal(location.href),
    missingProfileValues: [...new Set(missingProfileValues)],
    customQuestionsLeftForManualReview: true,
    resumeUploadLeftForManualReview: true,
    submitted: false,
    note:
      "No form was submitted. Review every populated field and attach the resume manually.",
  };
}


async function confirmSuccessfulSubmission() {
  if (!selectedApplication || !selectedPreparation) {
    setStatus("Select a tracked application first.", "error");
    return;
  }

  if (selectedApplication.status !== "ready_to_apply") {
    setStatus(
      "The application must pass JobPilot's readiness checks before submission can be recorded here.",
      "error"
    );
    return;
  }

  const company = selectedApplication.job?.company || "this company";
  const title = selectedApplication.job?.title || "this role";
  const confirmed = window.confirm(
    `Confirm successful submission?\n\n` +
    `Company: ${company}\nRole: ${title}\n\n` +
    "Only confirm if you personally completed the employer's form and saw its submission confirmation. " +
    "JobPilot will record the application as Applied and set its applied timestamp. " +
    "This does not submit anything on the employer website."
  );

  if (!confirmed) return;

  elements.markAppliedBtn.disabled = true;
  setStatus("Recording your confirmed submission in JobPilot…");

  try {
    const updated = await apiRequest(
      `/api/applications/${Number(selectedApplication.id)}`,
      {
        method: "PATCH",
        body: JSON.stringify({ status: "applied" }),
      }
    );

    selectedApplication = { ...selectedApplication, ...updated };
    applications = applications.map((item) =>
      String(item.id) === String(selectedApplication.id)
        ? { ...item, ...updated }
        : item
    );

    const appliedAt = updated.applied_at
      ? new Date(updated.applied_at).toLocaleString()
      : "now";

    // The PATCH is the authoritative status update. A later preparation
    // refresh failure must not make a successful submission record look failed.
    elements.markAppliedBtn.disabled = true;
    elements.markAppliedBtn.textContent = "Submission already recorded";

    try {
      const prep = await apiRequest(
        `/api/applications/${Number(selectedApplication.id)}/preparation`
      );
      renderPreparation(prep);
    } catch {
      // Keep the confirmed tracker status visible even if the prep refresh fails.
    }

    setStatus(
      `Submission recorded as Applied (${appliedAt}). JobPilot has saved the confirmed application timestamp for subsequent lifecycle tracking.`,
      "success"
    );
  } catch (error) {
    elements.markAppliedBtn.disabled = false;
    setStatus(`Could not record submission: ${error.message}`, "error");
  }
}

async function fillCurrentTab() {
  if (!selectedPreparation || !selectedApplication) {
    setStatus("Select a tracked application first.", "error");
    return;
  }

  const [tab] = await chrome.tabs.query({
    active: true,
    lastFocusedWindow: true,
  });

  if (!tab?.id || !safeHttpUrl(tab.url)) {
    setStatus(
      "Open the employer's HTTP(S) application page in the active tab first.",
      "error"
    );
    return;
  }

  const currentUrl = new URL(tab.url);

  if (
    ["127.0.0.1", "localhost"].includes(currentUrl.hostname)
  ) {
    setStatus(
      "You're on the local JobPilot page. Open the employer application page in this tab, then click the extension again.",
      "error"
    );
    return;
  }

  elements.fillBtn.disabled = true;
  setStatus("Looking for clearly labelled fields…");

  try {
    // Many companies show a job system's form inside their own page (Stripe does with Greenhouse). That form is a
    // separate frame, which Chrome only lets this extension read after you allow those job-system sites, once.
    let frameNote = "";
    try {
      const wanted = { origins: JobPilotMatcher.EMBEDDED_FORM_ORIGINS };
      if (!(await chrome.permissions.contains(wanted)) && !(await chrome.permissions.request(wanted))) {
        frameNote = "\nForms embedded from job-system sites were not read because that permission was declined.";
      }
    } catch {
      frameNote = "\nForms embedded from job-system sites could not be checked for permission.";
    }

    // Load the pure matching rules into the page first; they cannot touch the page by themselves.
    const run = async (details) => {
      try {
        return await chrome.scripting.executeScript({ ...details, target: { tabId: tab.id, allFrames: true } });
      } catch {
        // A frame that may not be read makes Chrome refuse the whole request; fall back to the main page only.
        frameNote ||= "\nSome frames of this page could not be read, so only the main page was checked.";
        return chrome.scripting.executeScript({ ...details, target: { tabId: tab.id } });
      }
    };
    await run({ files: ["field_matcher.js"] });

    const execution = await run({
      func: fillSupportedFields,
      args: [
        selectedPreparation.profile || {},
        selectedPreparation.cover_letter_draft || "",
        elements.overwriteExisting.checked,
      ],
    });

    const result = JobPilotMatcher.mergeFrameResults((execution || []).map((entry) => entry?.result));

    if (!result) {
      throw new Error("The page did not return a fill result.");
    }

    if (result.error) {
      throw new Error(result.error);
    }

    let message;
    let messageType = "success";

    if (result.filledCount > 0) {
      message =
        `${result.filledCount} field(s) filled. ` +
        `${result.skippedExistingCount} existing field(s) left unchanged. ` +
        `${result.unsupportedCount} field(s) could not be safely matched.\n` +
        result.note;
    } else if (
      result.recognizedFieldCount === 0 &&
      result.visibleControlCount === 0
    ) {
      message =
        "No editable form fields were found on this page. You're likely still on the job-description page. Click the employer's Apply button on the webpage, complete any sign-in step, and continue until the application form is visible. Then reopen this extension on that form page and try again. This extension will not submit the application.";

      messageType = "error";
    } else if (result.recognizedFieldCount === 0) {
      message =
        `Found ${result.visibleControlCount} visible form control(s), ` +
        "but none had labels the assistant can safely match. No fields were changed. " +
        "This employer may use custom controls or different labels; fill these fields manually for now.\n" +
        result.note;

      messageType = "error";
    } else if (
      result.skippedExistingCount > 0 &&
      result.skippedExistingCount === result.recognizedFieldCount
    ) {
      message =
        `The ${result.skippedExistingCount} supported field(s) found already contain values, so they were left unchanged. ` +
        "Enable “Overwrite fields that already contain text” only if you have checked that replacing them is appropriate.\n" +
        result.note;
    } else if (result.missingProfileValues?.length) {
      message =
        `Recognized ${result.recognizedFieldCount} supported field(s), but none could be filled. ` +
        "Add the missing value(s) to JobPilot Application prep and click Save preparation, then refresh this extension: " +
        `${result.missingProfileValues.join(", ")}.\n` +
        result.note;

      messageType = "error";
    } else {
      message =
        `Found ${result.recognizedFieldCount} potentially supported field(s), but couldn't safely fill them. ` +
        "No values were changed. Complete the remaining fields manually.\n" +
        result.note;

      messageType = "error";
    }

    if (result.framesScanned > 1) {
      message += `\nChecked ${result.framesScanned} parts of this page (the form may be inside the company's page).`;
    }
    message += frameNote;

    if (result.portal) {
      message +=
        `\nPortal: ${result.portal.name}` +
        (result.portal.recognised ? "" : " (no dedicated adapter)") +
        (result.portal.note ? `\n${result.portal.note}` : "");
    }

    setStatus(message, messageType);
  } catch (error) {
    setStatus(
      `Could not inspect this page: ${error.message}. Some portals block scripted field access; use the copy packet instead.`,
      "error"
    );
  } finally {
    elements.fillBtn.disabled = false;
  }
}

elements.select.addEventListener("change", () =>
  loadPreparation(elements.select.value)
);

elements.refreshBtn.addEventListener("click", () =>
  loadApplications(elements.select.value)
);

elements.openPostingBtn.addEventListener("click", async () => {
  const url = safeHttpUrl(
    selectedPreparation?.job?.url ||
    selectedApplication?.job?.url
  );

  if (!url) return;

  await chrome.tabs.create({ url });

  setStatus(
    "Employer posting opened. Navigate to its application form, then click the JobPilot extension icon in that tab.",
    "success"
  );
});

elements.fillBtn.addEventListener("click", fillCurrentTab);

function setSaveStatus(message, type = "") {
  elements.saveJobStatus.textContent = message;
  elements.saveJobStatus.className = `status ${type}`.trim();
}

// Reads the job posting the active tab is showing (its own structured data, heading and text) and saves
// it in JobPilot. Nothing on the page is clicked, typed into or submitted.
async function saveCurrentJob() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab?.id || !safeHttpUrl(tab.url) || new URL(tab.url).protocol !== "https:") {
    setSaveStatus("Open the job posting (an https page) in the active tab first.", "error");
    return;
  }
  if (["127.0.0.1", "localhost"].includes(new URL(tab.url).hostname)) {
    setSaveStatus("You are on the local JobPilot page. Open the job posting in this tab first.", "error");
    return;
  }
  elements.saveJobBtn.disabled = true;
  elements.trackSavedJobBtn.classList.add("hidden");
  setSaveStatus("Reading the job posting…");
  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["job_capture.js"] });
    const execution = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => globalThis.JobPilotJobCapture.captureFromDocument(),
    });
    const captured = execution?.[0]?.result;
    if (!captured?.ok) {
      throw new Error(captured?.reason || "The page did not return a job.");
    }
    const saved = await apiRequest("/api/jobs/import-page", {
      method: "POST",
      body: JSON.stringify({ ...captured.job, confidence: captured.confidence }),
    });
    savedJobId = saved.job_id;
    const careful = captured.confidence === "page_text" ? " (read from the page text, so check the title and company)" : "";
    setSaveStatus(`${saved.created ? "Saved" : "Already saved"}: ${saved.title} at ${saved.company}${careful}.`, "success");
    elements.trackSavedJobBtn.classList.remove("hidden");
  } catch (error) {
    setSaveStatus(error.message || String(error), "error");
  } finally {
    elements.saveJobBtn.disabled = false;
  }
}

async function trackSavedJob() {
  if (!savedJobId) return;
  elements.trackSavedJobBtn.disabled = true;
  try {
    await apiRequest("/api/applications", { method: "POST", body: JSON.stringify({ job_id: savedJobId }) });
    setSaveStatus("Tracked. It is now in your Applications list.", "success");
    elements.trackSavedJobBtn.classList.add("hidden");
    await loadApplications();
  } catch (error) {
    setSaveStatus(error.message || String(error), "error");
  } finally {
    elements.trackSavedJobBtn.disabled = false;
  }
}

elements.saveJobBtn.addEventListener("click", saveCurrentJob);
elements.trackSavedJobBtn.addEventListener("click", trackSavedJob);
elements.markAppliedBtn.addEventListener("click", confirmSuccessfulSubmission);

loadApplications();