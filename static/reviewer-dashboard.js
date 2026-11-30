"use strict";

const dashboard = document.getElementById("reviewer-dashboard");
const reviewerFullName = document.getElementById("reviewer-full-name");
const reviewerUsername = document.getElementById("reviewer-username");
const logoutButton = document.getElementById("reviewer-logout");
const feedbackFilter = document.getElementById("feedback-filter");
const refreshButton = document.getElementById("refresh-feedback");
const previousButton = document.getElementById("feedback-previous");
const nextButton = document.getElementById("feedback-next");
const pageLabel = document.getElementById("feedback-page");
const feedbackList = document.getElementById("feedback-list");
const dashboardStatus = document.getElementById("dashboard-status");

const PAGE_SIZE = 20;
const state = {
    reviewer: null,
    filter: "pending",
    page: 0,
    totalCount: 0,
    records: [],
    busyIds: new Set(),
    active: false,
    redirecting: false,
    initialization: 0
};

class ApiError extends Error {
    constructor(status, message) {
        super(message);
        this.status = status;
    }
}

function showStatus(message, type = "") {
    dashboardStatus.textContent = message;
    dashboardStatus.className = `reviewer-message ${type}`;
}

function clearSensitiveDashboard() {
    state.active = false;
    state.reviewer = null;
    state.records = [];
    reviewerFullName.textContent = "";
    reviewerUsername.textContent = "";
    document.getElementById("stat-total").textContent = "—";
    document.getElementById("stat-pending").textContent = "—";
    document.getElementById("stat-approved").textContent = "—";
    document.getElementById("stat-rejected").textContent = "—";
    feedbackList.replaceChildren();
    pageLabel.textContent = "";
    dashboard.hidden = true;
}

function redirectToLogin() {
    if (state.redirecting) return;
    state.redirecting = true;
    clearSensitiveDashboard();
    window.location.replace("/reviewer/login");
}

async function requestJson(path, options = {}) {
    let response;
    try {
        response = await fetch(path, {
            credentials: "same-origin",
            cache: "no-store",
            ...options
        });
    } catch {
        throw new ApiError(0, "Unable to reach the reviewer service.");
    }

    let data = {};
    if (response.status !== 204) {
        try {
            data = await response.json();
        } catch {
            data = {};
        }
    }

    if (response.status === 401) {
        redirectToLogin();
        throw new ApiError(401, "Your reviewer session has expired.");
    }

    if (!response.ok) {
        const detail = typeof data.detail === "string" ? data.detail : "";
        throw new ApiError(
            response.status,
            detail || "The reviewer request could not be completed."
        );
    }

    return data;
}

function formatDate(value) {
    if (!value) return "Not recorded";
    const normalized = value.replace(" ", "T");
    const date = new Date(
        /(?:Z|[+-]\d{2}:?\d{2})$/i.test(normalized)
            ? normalized
            : `${normalized}Z`
    );
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

function createField(label, value, className = "") {
    const field = document.createElement("div");
    field.className = `reviewer-field ${className}`.trim();

    const heading = document.createElement("h4");
    heading.textContent = label;

    const content = document.createElement("p");
    content.textContent = value || "Not recorded";

    field.append(heading, content);
    return field;
}

function reviewerIdentity(record) {
    if (!record.reviewer_name) return "Not recorded";
    return record.reviewer_username
        ? `${record.reviewer_name} (@${record.reviewer_username})`
        : record.reviewer_name;
}

function createDecisionButton(label, decision, record) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `reviewer-decision-btn reviewer-${decision}`;
    button.textContent = label;
    button.addEventListener("click", () => submitDecision(record, decision, button));
    return button;
}

function renderFeedback(records) {
    feedbackList.replaceChildren();

    if (records.length === 0) {
        const empty = document.createElement("div");
        empty.className = "reviewer-empty";
        const heading = document.createElement("h3");
        const description = document.createElement("p");

        if (state.filter === "pending") {
            heading.textContent = "No pending feedback";
            description.textContent = "New submissions awaiting review will appear here.";
        } else if (state.filter === "all") {
            heading.textContent = "No feedback records";
            description.textContent = "There are no feedback records to display.";
        } else {
            heading.textContent = `No ${state.filter} feedback`;
            description.textContent = "Try another review status filter.";
        }

        empty.append(heading, description);
        feedbackList.appendChild(empty);
        return;
    }

    records.forEach(record => {
        const article = document.createElement("article");
        article.className = "reviewer-feedback-card";
        article.setAttribute("aria-label", `Feedback record ${record.id}`);

        const header = document.createElement("div");
        header.className = "reviewer-feedback-header";

        const title = document.createElement("h3");
        title.textContent = `Feedback #${record.id}`;

        const badges = document.createElement("div");
        badges.className = "reviewer-badges";

        const ratingBadge = document.createElement("span");
        ratingBadge.className = `reviewer-badge rating-${record.rating}`;
        ratingBadge.textContent = record.rating === "helpful"
            ? "Helpful"
            : "Needs improvement";

        const statusBadge = document.createElement("span");
        statusBadge.className = `reviewer-badge status-${record.review_status}`;
        statusBadge.textContent = record.review_status;
        badges.append(ratingBadge, statusBadge);
        header.append(title, badges);

        const content = document.createElement("div");
        content.className = "reviewer-record-content";
        content.append(
            createField("Original Southern Virac text", record.source_text),
            createField("Model-generated English translation", record.translated_text),
            createField(
                "Suggested correction",
                record.corrected_translation || "No correction suggested.",
                "reviewer-correction-field"
            )
        );

        const metadata = document.createElement("dl");
        metadata.className = "reviewer-record-metadata";
        const values = [
            ["Submitted", formatDate(record.created_at)],
            ["Review status", record.review_status],
            ["Reviewed by", reviewerIdentity(record)],
            ["Reviewed at", formatDate(record.reviewed_at)]
        ];
        values.forEach(([label, value]) => {
            const group = document.createElement("div");
            const term = document.createElement("dt");
            term.textContent = label;
            const description = document.createElement("dd");
            description.textContent = value;
            group.append(term, description);
            metadata.appendChild(group);
        });

        article.append(header, content, metadata);

        if (record.rating === "helpful" && !record.corrected_translation) {
            const note = document.createElement("p");
            note.className = "reviewer-record-note";
            note.textContent =
                "This helpful rating has no suggested correction; approving it does not create a validated translation pair.";
            article.appendChild(note);
        }

        if (record.review_status === "pending") {
            const actions = document.createElement("div");
            actions.className = "reviewer-decision-actions";
            actions.append(
                createDecisionButton("Approve", "approved", record),
                createDecisionButton("Reject", "rejected", record)
            );
            article.appendChild(actions);
        }

        feedbackList.appendChild(article);
    });
}

function updatePagination() {
    const start = state.totalCount === 0 ? 0 : state.page * PAGE_SIZE + 1;
    const end = Math.min((state.page + 1) * PAGE_SIZE, state.totalCount);
    pageLabel.textContent =
        `Showing ${start}–${end} of ${state.totalCount} feedback records`;
    previousButton.disabled = state.page === 0;
    nextButton.disabled = (state.page + 1) * PAGE_SIZE >= state.totalCount;
}

async function loadFeedback() {
    feedbackList.setAttribute("aria-busy", "true");
    refreshButton.disabled = true;
    showStatus("Loading feedback...");

    try {
        const params = new URLSearchParams({
            limit: String(PAGE_SIZE),
            offset: String(state.page * PAGE_SIZE)
        });
        if (state.filter !== "all") {
            params.set("review_status", state.filter);
        }

        const data = await requestJson(`/api/v1/feedback?${params}`);
        state.totalCount = data.total_count;
        if (state.page > 0 && state.page * PAGE_SIZE >= state.totalCount) {
            state.page = Math.max(0, Math.ceil(state.totalCount / PAGE_SIZE) - 1);
            return await loadFeedback();
        }

        state.records = data.records;
        renderFeedback(state.records);
        updatePagination();
        showStatus(
            state.totalCount === 0 ? "Feedback list is up to date." : "",
            state.totalCount === 0 ? "success" : ""
        );
    } finally {
        feedbackList.setAttribute("aria-busy", "false");
        refreshButton.disabled = false;
    }
}

async function loadStatistics() {
    const statistics = await requestJson(
        "/api/v1/feedback/review-statistics"
    );
    document.getElementById("stat-pending").textContent = statistics.pending;
    document.getElementById("stat-approved").textContent = statistics.approved;
    document.getElementById("stat-rejected").textContent = statistics.rejected;
    document.getElementById("stat-total").textContent =
        statistics.pending + statistics.approved + statistics.rejected;
}

function showRequestError(error) {
    if (error.status === 401 || state.redirecting) return;
    if (error.status === 403) {
        showStatus("The request could not be verified. Reload the page and try again.", "error");
    } else {
        showStatus(error.message || "Unable to load reviewer data.", "error");
    }
}

async function loadDashboardData() {
    try {
        await Promise.all([loadStatistics(), loadFeedback()]);
    } catch (error) {
        showRequestError(error);
    }
}

function replaceRecord(updatedRecord, previousStatus) {
    const index = state.records.findIndex(record => record.id === updatedRecord.id);
    if (index < 0) return;

    const currentStatus = updatedRecord.review_status;
    if (state.filter !== "all") {
        if (previousStatus === state.filter) {
            state.totalCount = Math.max(0, state.totalCount - 1);
        }
        if (currentStatus === state.filter) {
            state.totalCount += 1;
        }
    }
    state.records[index] = updatedRecord;
    renderFeedback(state.records);
    updatePagination();
}

async function fetchFeedbackDetail(feedbackId) {
    return await requestJson(`/api/v1/feedback/${feedbackId}`);
}

async function submitDecision(record, decision, button) {
    if (state.busyIds.has(record.id)) return;
    const correction = record.corrected_translation || "No correction suggested.";
    const confirmation = window.confirm(
        `${decision === "approved" ? "Approve" : "Reject"} feedback #${record.id}?\n\n` +
        `Original: ${record.source_text}\n\n` +
        `Generated translation: ${record.translated_text}\n\n` +
        `Suggested correction: ${correction}`
    );
    if (!confirmation) return;

    state.busyIds.add(record.id);
    button.disabled = true;
    showStatus(`Submitting ${decision} decision for feedback #${record.id}...`);

    try {
        await requestJson(`/api/v1/feedback/${record.id}/review`, {
            method: "PATCH",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({review_status: decision})
        });
        const updatedRecord = await fetchFeedbackDetail(record.id);
        replaceRecord(updatedRecord, record.review_status);
        await loadStatistics();
        showStatus(`Feedback #${record.id} was ${decision}.`, "success");
    } catch (error) {
        if (error.status === 409) {
            try {
                const currentRecord = await fetchFeedbackDetail(record.id);
                replaceRecord(currentRecord, record.review_status);
                await loadStatistics();
                showStatus(
                    `Feedback #${record.id} was already reviewed. The current decision is shown above.`,
                    "error"
                );
            } catch (refreshError) {
                showRequestError(refreshError);
            }
        } else if (error.status === 404) {
            state.records = state.records.filter(item => item.id !== record.id);
            state.totalCount = Math.max(0, state.totalCount - 1);
            renderFeedback(state.records);
            updatePagination();
            showStatus(
                `Feedback #${record.id} is no longer available. The list has been updated.`,
                "error"
            );
        } else if (error.status === 422) {
            showStatus("The review decision was not accepted. Refresh and try again.", "error");
        } else {
            showRequestError(error);
        }
    } finally {
        state.busyIds.delete(record.id);
    }
}

async function initializeDashboard() {
    const initialization = ++state.initialization;
    dashboard.hidden = true;
    dashboard.setAttribute("aria-busy", "true");
    showStatus("Verifying reviewer session...");

    try {
        const reviewer = await requestJson("/api/v1/auth/me");
        if (initialization !== state.initialization || state.redirecting) return;

        state.reviewer = reviewer;
        state.active = true;
        reviewerFullName.textContent = reviewer.full_name;
        reviewerUsername.textContent = `@${reviewer.username}`;
        dashboard.hidden = false;
        await loadDashboardData();
    } catch (error) {
        showRequestError(error);
    } finally {
        dashboard.setAttribute("aria-busy", "false");
    }
}

feedbackFilter.addEventListener("change", async () => {
    state.filter = feedbackFilter.value;
    state.page = 0;
    try {
        await loadFeedback();
    } catch (error) {
        showRequestError(error);
    }
});

refreshButton.addEventListener("click", loadDashboardData);

previousButton.addEventListener("click", async () => {
    if (state.page === 0) return;
    state.page -= 1;
    try {
        await loadFeedback();
    } catch (error) {
        showRequestError(error);
    }
});

nextButton.addEventListener("click", async () => {
    if ((state.page + 1) * PAGE_SIZE >= state.totalCount) return;
    state.page += 1;
    try {
        await loadFeedback();
    } catch (error) {
        showRequestError(error);
    }
});

logoutButton.addEventListener("click", async () => {
    if (logoutButton.disabled) return;
    logoutButton.disabled = true;
    showStatus("Signing out...");

    try {
        const response = await fetch("/api/v1/auth/logout", {
            method: "POST",
            credentials: "same-origin",
            cache: "no-store"
        });
        if (!response.ok) {
            throw new ApiError(
                response.status,
                "Unable to sign out. Please try again."
            );
        }
        clearSensitiveDashboard();
        window.location.replace("/reviewer/login");
    } catch (error) {
        showRequestError(error);
        logoutButton.disabled = false;
    }
});

window.addEventListener("pagehide", clearSensitiveDashboard);
window.addEventListener("pageshow", event => {
    if (event.persisted) {
        state.redirecting = false;
        initializeDashboard();
    }
});

initializeDashboard();
