"use strict";

const loginForm = document.getElementById("reviewer-login-form");
const usernameInput = document.getElementById("reviewer-username");
const passwordInput = document.getElementById("reviewer-password");
const togglePasswordButton = document.getElementById("toggle-password");
const loginButton = document.getElementById("reviewer-login-button");
const loginButtonLabel = document.getElementById("login-button-label");
const loginSpinner = document.getElementById("login-spinner");
const loginStatus = document.getElementById("login-status");

let loginInProgress = false;

function showLoginMessage(message, type = "error") {
    loginStatus.textContent = message;
    loginStatus.className = `reviewer-message ${type}`;
}

togglePasswordButton.addEventListener("click", () => {
    const showing = passwordInput.type === "password";
    passwordInput.type = showing ? "text" : "password";
    togglePasswordButton.textContent = showing ? "Hide" : "Show";
    togglePasswordButton.setAttribute("aria-pressed", String(showing));
    togglePasswordButton.setAttribute(
        "aria-label",
        showing ? "Hide password" : "Show password"
    );
    passwordInput.focus();
});

loginForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (loginInProgress) return;

    loginInProgress = true;
    loginButton.disabled = true;
    usernameInput.disabled = true;
    passwordInput.disabled = true;
    togglePasswordButton.disabled = true;
    loginSpinner.hidden = false;
    loginButtonLabel.textContent = "Signing in...";
    loginStatus.textContent = "";
    loginStatus.className = "reviewer-message";

    try {
        const response = await fetch("/api/v1/auth/login", {
            method: "POST",
            credentials: "same-origin",
            cache: "no-store",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
                username: usernameInput.value,
                password: passwordInput.value
            })
        });

        if (response.ok) {
            passwordInput.value = "";
            window.location.replace("/reviewer/dashboard");
            return;
        }

        if (response.status === 401) {
            showLoginMessage("Invalid username or password.");
        } else if (response.status === 403) {
            showLoginMessage(
                "This login request could not be verified. Reload the page and try again."
            );
        } else if (response.status === 422) {
            showLoginMessage(
                "Enter a valid username and password, then try again."
            );
        } else if (response.status === 429) {
            const retryAfter = Number(response.headers.get("Retry-After"));
            const waitMessage = Number.isFinite(retryAfter) && retryAfter > 0
                ? ` Try again in ${retryAfter} seconds.`
                : " Please wait before trying again.";
            showLoginMessage(
                `Too many login attempts.${waitMessage}`
            );
        } else {
            showLoginMessage("Unable to sign in right now. Please try again.");
        }
    } catch {
        showLoginMessage(
            "Unable to reach the sign-in service. Check your connection and try again."
        );
    } finally {
        loginInProgress = false;
        loginButton.disabled = false;
        usernameInput.disabled = false;
        passwordInput.disabled = false;
        togglePasswordButton.disabled = false;
        loginSpinner.hidden = true;
        loginButtonLabel.textContent = "Sign in";
    }
});
