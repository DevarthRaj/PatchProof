const urlField = document.getElementById("url");
for (const button of document.querySelectorAll("[data-sample]")) {
    button.hidden = false;
    button.addEventListener("click", () => {
        urlField.value = button.dataset.sample;
        urlField.focus();
    });
}

const status = document.querySelector("[data-poll]");
if (status) {
    async function poll() {
        try {
            const response = await fetch(status.dataset.poll, { cache: "no-store" });
            if (!response.ok) throw new Error("Status request failed");
            const result = await response.json();
            if (status.textContent !== result.message) status.textContent = result.message;
            if (result.done) {
                window.location.reload();
                return;
            }
        } catch {
            const message = "Waiting for the server to respond.";
            if (status.textContent !== message) status.textContent = message;
        }
        window.setTimeout(poll, 1000);
    }
    window.setTimeout(poll, 1000);
}
