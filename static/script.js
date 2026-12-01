
// ==========================================
// DOM ELEMENTS
// ==========================================

const sourceText = document.getElementById("source-text");
const translatedText = document.getElementById("translated-text");
const sourceLanguage = document.getElementById("source-language");
const targetLanguage = document.getElementById("target-language");

const translateBtn = document.getElementById("translate-btn");
const clearBtn = document.getElementById("clear-btn");
const copyBtn = document.getElementById("copy-btn");

const charCount = document.getElementById("char-count");
const statusMessage = document.getElementById("status-message");

const confidenceValue = document.getElementById("confidence-value");
const latencyValue = document.getElementById("latency-value");
const translationSourceIndicator = document.getElementById(
    "translation-source-indicator"
);

const positiveBtn = document.getElementById("positive-btn");
const negativeBtn = document.getElementById("negative-btn");

const correctionSection = document.getElementById("correction-section");
const correctionText = document.getElementById("correction-text");
const submitFeedbackBtn = document.getElementById("submit-feedback-btn");


// ==========================================
// APPLICATION STATE
// ==========================================

let currentTranslation = null;
let isTranslating = false;
const feedbackInFlight = new Set();
const feedbackSubmitted = new Set();

const MAX_CHARACTERS = 1000;


// ==========================================
// STATUS MESSAGE
// ==========================================

function showStatus(message, type = "") {

    statusMessage.textContent = message;
    statusMessage.className = type;

}


// ==========================================
// CHARACTER COUNTER
// ==========================================

function updateCharacterCount() {

    const length = sourceText.value.length;

    charCount.textContent = `${length} / ${MAX_CHARACTERS}`;

}

sourceText.addEventListener("input", () => {

    updateCharacterCount();
    resetTranslation();
    showStatus("");

});


// ==========================================
// RESET TRANSLATION
// ==========================================

function resetTranslation() {

    currentTranslation = null;

    translatedText.textContent =
        "Your translation will appear here.";

    translatedText.classList.remove("has-result");

    confidenceValue.textContent = "—";
    latencyValue.textContent = "—";
    translationSourceIndicator.hidden = true;
    translationSourceIndicator.textContent = "";

    copyBtn.disabled = true;

    positiveBtn.disabled = true;
    negativeBtn.disabled = true;

    correctionSection.hidden = true;
    correctionText.value = "";
    submitFeedbackBtn.disabled = true;

}


// ==========================================
// CLEAR INPUT
// ==========================================

clearBtn.addEventListener("click", () => {

    sourceText.value = "";

    updateCharacterCount();
    resetTranslation();
    showStatus("");

    sourceText.focus();

});


// ==========================================
// TRANSLATION FUNCTION
// ==========================================

async function translate() {

    if (isTranslating) {
        return;
    }

    const text = sourceText.value.trim();

    if (!text) {

        showStatus(
            "Please enter Southern Virac text.",
            "error"
        );

        sourceText.focus();
        return;

    }

    if (text.length > MAX_CHARACTERS) {

        showStatus(
            "Text exceeds the maximum character limit.",
            "error"
        );

        return;

    }

    resetTranslation();

    isTranslating = true;

    translateBtn.disabled = true;
    clearBtn.disabled = true;
    sourceText.readOnly = true;

    translateBtn.textContent = "Translating...";

    showStatus("Processing your request...");

    try {

        const response = await fetch("/api/v1/translate", {

            method: "POST",

            headers: {
                "Content-Type": "application/json"
            },

            body: JSON.stringify({

                source_text: text,
                source_lang: sourceLanguage.value,
                target_lang: targetLanguage.value

            })

        });

        const data = await response.json();

        if (!response.ok) {

            throw new Error(
                typeof data.detail === "string"
                    ? data.detail
                    : "Translation request failed."
            );

        }

        const isMemoryResult =
            data.translation_source === "translation_memory";
        const isModelResult = data.translation_source === "model";
        const validModelResult = isModelResult &&
            data.model_status === "trained" &&
            Number.isFinite(data.confidence_score) &&
            Number.isFinite(data.inference_latency_ms);
        const validMemoryResult = isMemoryResult &&
            data.model_status === "translation_memory" &&
            data.confidence_score === null &&
            data.inference_latency_ms === null;

        if (
            data.status !== "success" ||
            (!validModelResult && !validMemoryResult)
        ) {
            throw new Error("The translation service returned an invalid response.");
        }

        currentTranslation = data;

        translatedText.textContent = data.translated_text;

        translatedText.classList.add("has-result");

        copyBtn.disabled = false;

        if (isMemoryResult) {
            confidenceValue.textContent = "—";
            latencyValue.textContent = "Not run";
            translationSourceIndicator.textContent =
                "Reviewer-approved";
            translationSourceIndicator.hidden = false;
        } else {
            confidenceValue.textContent =
                `${(data.confidence_score * 100).toFixed(1)}%`;
            latencyValue.textContent =
                `${data.inference_latency_ms.toFixed(0)} ms`;
        }

        showStatus(
            "Translation completed successfully.",
            "success"
        );

        updateFeedbackControls();
        await loadHistory();

    } catch (error) {

        resetTranslation();

        showStatus(
            error.message || "Unable to connect to the server.",
            "error"
        );

    } finally {

        isTranslating = false;

        translateBtn.disabled = false;
        clearBtn.disabled = false;
        sourceText.readOnly = false;

        translateBtn.textContent = "Translate";

    }

}


// ==========================================
// TRANSLATE BUTTON
// ==========================================

translateBtn.addEventListener("click", translate);


// ==========================================
// KEYBOARD SHORTCUT
// CTRL + ENTER
// ==========================================

sourceText.addEventListener("keydown", (event) => {

    if (event.ctrlKey && event.key === "Enter") {

        event.preventDefault();

        translate();

    }

});


// ==========================================
// COPY TRANSLATION
// ==========================================

copyBtn.addEventListener("click", async () => {

    if (!currentTranslation) {
        return;
    }

    try {

        await navigator.clipboard.writeText(
            currentTranslation.translated_text
        );

        showStatus(
            "Translation copied to clipboard.",
            "success"
        );

    } catch (error) {

        showStatus(
            "Unable to copy the translation.",
            "error"
        );

    }

});


// ==========================================
// INITIALIZE APPLICATION
// ==========================================

updateCharacterCount();
resetTranslation();

// ==========================================
// TRANSLATION HISTORY ELEMENTS
// ==========================================

const historyList = document.getElementById("history-list");

const refreshHistoryBtn =
    document.getElementById("refresh-history-btn");

const clearHistoryBtn =
    document.getElementById("clear-history-btn");

const historyStatus =
    document.getElementById("history-status");

const totalTranslations =
    document.getElementById("total-translations");

const totalFeedback =
    document.getElementById("total-feedback");

let isLoadingHistory = false;
let activeHistoryLoad = null;


// ==========================================
// HISTORY STATUS MESSAGE
// ==========================================

function showHistoryStatus(message, type = "") {

    historyStatus.textContent = message;
    historyStatus.className = type;

}


// ==========================================
// FORMAT DATABASE TIMESTAMP
// ==========================================

function formatHistoryDate(timestamp) {

    if (!timestamp) {
        return "Unknown date";
    }

    const normalized = timestamp.replace(" ", "T");
    const date = new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(normalized)
        ? normalized : normalized + "Z");

    if (Number.isNaN(date.getTime())) {
        return timestamp;
    }

    return date.toLocaleString();

}


// ==========================================
// EMPTY HISTORY STATE
// ==========================================

function renderEmptyHistory() {

    historyList.replaceChildren();

    const container = document.createElement("div");

    container.className = "history-empty";

    const heading = document.createElement("h3");

    heading.textContent = "No translation history yet";

    const description = document.createElement("p");

    description.textContent =
        "Your previous translations will appear here.";

    container.append(heading, description);

    historyList.appendChild(container);

}


// ==========================================
// CREATE LANGUAGE PANEL
// ==========================================

function createHistoryLanguage(label, value) {

    const container = document.createElement("div");

    container.className = "history-language";

    const languageLabel = document.createElement("span");

    languageLabel.textContent = label;

    const text = document.createElement("p");

    text.textContent = value;

    container.append(languageLabel, text);

    return container;

}


// ==========================================
// RENDER TRANSLATION HISTORY
// ==========================================

function renderHistory(records) {

    historyList.replaceChildren();

    if (!records.length) {

        renderEmptyHistory();

        return;

    }

    records.forEach(record => {

        const item = document.createElement("article");

        item.className = "history-item";


        // Record header

        const header = document.createElement("div");

        header.className = "history-item-header";

        const date = document.createElement("span");

        date.className = "history-date";

        date.textContent =
            formatHistoryDate(record.created_at);


        // Record actions

        const actions = document.createElement("div");

        actions.className = "history-actions";


        // Copy button

        const copyButton = document.createElement("button");

        copyButton.type = "button";

        copyButton.className = "history-copy-btn";

        copyButton.textContent = "Copy";

        copyButton.addEventListener("click", async () => {

            try {

                await navigator.clipboard.writeText(
                    record.translated_text
                );

                showHistoryStatus(
                    "Translation copied to clipboard.",
                    "success"
                );

            } catch (error) {

                showHistoryStatus(
                    "Unable to copy translation.",
                    "error"
                );

            }

        });


        // Delete button

        const deleteButton = document.createElement("button");

        deleteButton.type = "button";

        deleteButton.className = "history-delete-btn";

        deleteButton.textContent = "Delete";

        deleteButton.addEventListener("click", async () => {

            deleteButton.disabled = true;

            try {

                await deleteHistoryRecord(record.id);

            } finally {

                deleteButton.disabled = false;

            }

        });

        actions.append(copyButton, deleteButton);

        if (record.model_status === "translation_memory") {
            const sourceIndicator = document.createElement("span");
            sourceIndicator.className = "translation-source-badge";
            sourceIndicator.textContent = "Reviewer-approved";
            header.append(date, sourceIndicator, actions);
        } else {
            header.append(date, actions);
        }


        // Translation content

        const content = document.createElement("div");

        content.className = "history-content";

        content.append(

            createHistoryLanguage(
                record.source_language,
                record.source_text
            ),

            createHistoryLanguage(
                record.target_language,
                record.translated_text
            )

        );

        item.append(header, content);

        historyList.appendChild(item);

    });

}


// ==========================================
// LOAD TRANSLATION HISTORY AND STATISTICS
// ==========================================

async function loadHistory() {

    if (isLoadingHistory) {
        await activeHistoryLoad;
        return loadHistory();
    }

    let finishHistoryLoad;
    activeHistoryLoad = new Promise(resolve => { finishHistoryLoad = resolve; });

    isLoadingHistory = true;

    refreshHistoryBtn.disabled = true;

    refreshHistoryBtn.textContent = "Refreshing...";

    showHistoryStatus("Loading translation history...");

    try {

        const [historyResponse, statisticsResponse] =
            await Promise.all([

                fetch("/api/v1/history?limit=50"),

                fetch("/api/v1/statistics")

            ]);

        if (!historyResponse.ok ||
            !statisticsResponse.ok) {

            throw new Error(
                "Unable to retrieve database records."
            );

        }

        const historyData =
            await historyResponse.json();

        const statisticsData =
            await statisticsResponse.json();


        // Update statistics

        totalTranslations.textContent =
            statisticsData.total_translations;

        totalFeedback.textContent =
            statisticsData.total_feedback;

        // Display records

        renderHistory(historyData.records);

        showHistoryStatus(
            "Translation history is up to date.",
            "success"
        );

        return true;

    } catch (error) {

        showHistoryStatus(
            error.message || "Unable to load history.",
            "error"
        );

        return false;

    } finally {

        isLoadingHistory = false;

        refreshHistoryBtn.disabled = false;

        refreshHistoryBtn.textContent = "Refresh";
        finishHistoryLoad();

    }

}


// ==========================================
// DELETE TRANSLATION RECORD
// ==========================================

async function deleteHistoryRecord(translationId) {

    const confirmed = window.confirm(

        "Remove this translation from this browser's history? " +
        "If feedback was submitted, it will be retained for review."

    );

    if (!confirmed) {
        return;
    }

    showHistoryStatus("Deleting translation...");

    try {

        const response = await fetch(

            `/api/v1/history/${translationId}`,

            {
                method: "DELETE"
            }

        );

        if (!response.ok) {

            throw new Error(
                "Unable to delete translation."
            );

        }

        const result = await response.json();

        if (currentTranslation?.translation_id === translationId) {

            resetTranslation();

        }

        const refreshed = await loadHistory();

        if (refreshed) {

            showHistoryStatus(
                result.retained_for_review
                    ? "Removed from history. Submitted feedback remains available for review."
                    : "Translation deleted from this browser's history.",
                "success"
            );

        } else {

            showHistoryStatus(
                result.retained_for_review
                    ? "Removed from history; submitted feedback remains for review."
                    : "Translation deleted. Please refresh history.",
                "success"
            );

        }

    } catch (error) {

        showHistoryStatus(
            error.message,
            "error"
        );

    }

}


async function clearBrowserHistory() {

    const confirmed = window.confirm(
        "Clear this browser's history? Translations with submitted feedback " +
        "will be retained for review."
    );

    if (!confirmed) {
        return;
    }

    clearHistoryBtn.disabled = true;

    try {
        const response = await fetch("/api/v1/anonymous-owner", {
            method: "DELETE"
        });

        if (!response.ok) {
            throw new Error("Unable to clear this browser's history.");
        }

        if (currentTranslation?.translation_id) {
            resetTranslation();
        }

        const refreshed = await loadHistory();
        showHistoryStatus(
            refreshed
                ? "This browser's history was cleared. Submitted feedback remains available to reviewers."
                : "History was cleared. Refresh the page to reload statistics.",
            "success"
        );
    } catch (error) {
        showHistoryStatus(
            error.message || "Unable to clear this browser's history.",
            "error"
        );
    } finally {
        clearHistoryBtn.disabled = false;
    }

}


// ==========================================
// REFRESH HISTORY BUTTON
// ==========================================

refreshHistoryBtn.addEventListener("click", loadHistory);
clearHistoryBtn.addEventListener("click", clearBrowserHistory);


// ==========================================
// LOAD HISTORY ON PAGE STARTUP
// ==========================================

loadHistory();


// ==========================================
// TRANSLATION FEEDBACK
// ==========================================

correctionText.maxLength = 2000;

function canSubmitFeedback() {
    const id = currentTranslation?.translation_id;
    return Number.isInteger(id) && id > 0 &&
        currentTranslation.model_status !== "mock" &&
        !feedbackInFlight.has(id) && !feedbackSubmitted.has(id);
}

function updateFeedbackControls() {
    const enabled = canSubmitFeedback();
    positiveBtn.disabled = !enabled;
    negativeBtn.disabled = !enabled;
    submitFeedbackBtn.disabled = !enabled || correctionSection.hidden ||
        !correctionText.value.trim() || correctionText.value.trim().length > 2000;
}

async function submitTranslationFeedback(rating) {
    if (!canSubmitFeedback()) return;

    const translation = currentTranslation;
    const id = translation.translation_id;
    const correction = rating === "needs_improvement"
        ? correctionText.value.trim() : null;

    if (rating === "needs_improvement" && (!correction || correction.length > 2000)) {
        showStatus("Please enter a correction of up to 2000 characters.", "error");
        return;
    }

    feedbackInFlight.add(id);
    updateFeedbackControls();
    showStatus("Submitting feedback...");

    try {
        const response = await fetch("/api/v1/feedback", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                translation_id: id,
                rating: rating,
                corrected_translation: correction
            })
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(typeof data.detail === "string"
                ? data.detail : "Unable to submit feedback.");
        }
        feedbackSubmitted.add(id);
        if (currentTranslation === translation) {
            correctionSection.hidden = true;
            correctionText.value = "";
            showStatus("Thank you! Your feedback was submitted for review.", "success");
        }
        await loadHistory();
    } catch (error) {
        if (currentTranslation === translation) {
            showStatus(error.message || "Unable to submit feedback.", "error");
        }
    } finally {
        feedbackInFlight.delete(id);
        updateFeedbackControls();
    }
}

positiveBtn.addEventListener("click", () => submitTranslationFeedback("helpful"));
negativeBtn.addEventListener("click", () => {
    if (!canSubmitFeedback()) return;
    correctionSection.hidden = false;
    updateFeedbackControls();
    correctionText.focus();
});
correctionText.addEventListener("input", updateFeedbackControls);
submitFeedbackBtn.addEventListener("click", () => submitTranslationFeedback("needs_improvement"));
