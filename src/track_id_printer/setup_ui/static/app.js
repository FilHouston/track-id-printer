// SPDX-FileCopyrightText: 2026 Fil Houston
// SPDX-License-Identifier: GPL-3.0-or-later

// Small helpers; every page works without them except setting the clock. The receipt
// preview and the status page also work without them, but update only on reload.
"use strict";

// Ask before a risky form is sent.
document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  });
});

// Put the browser's time (milliseconds since 1970) into the hidden field when the form is sent.
document.querySelectorAll("form[data-clock-form]").forEach((form) => {
  form.addEventListener("submit", () => {
    const field = form.querySelector("input[name=browser_time_ms]");
    if (field) {
      field.value = String(Date.now());
    }
  });
});

// Fill an input with the time zone of this device.
document.querySelectorAll("button[data-fill-time-zone]").forEach((button) => {
  button.addEventListener("click", () => {
    const input = document.getElementById(button.dataset.fillTimeZone);
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (input && zone) {
      input.value = zone;
    }
  });
});

// Receipt designer: redraw the preview from the form as it is now, a moment after the last change.
(() => {
  const form = document.querySelector("form[data-preview-form]");
  const images = document.querySelectorAll("img[data-preview]");
  const message = document.getElementById("preview-message");
  if (!form || images.length === 0) {
    return;
  }
  const DELAY_MS = 400;
  let timer = null;
  let counter = 0;
  let pending = null;

  const show = (text) => {
    if (message) {
      message.textContent = text;
      message.hidden = text === "";
    }
  };

  const redraw = async () => {
    const mine = ++counter;
    if (pending) {
      pending.abort();
    }
    pending = new AbortController();
    const signal = pending.signal;
    const data = new FormData(form);
    for (const image of images) {
      try {
        const response = await fetch(image.dataset.previewUrl, {
          method: "POST",
          body: data,
          signal,
          credentials: "same-origin",
        });
        if (mine !== counter) {
          return;
        }
        if (!response.ok) {
          show(await response.text());
          continue;
        }
        const blob = await response.blob();
        // The page policy allows data: images, but not blob: ones.
        const url = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = () => reject(reader.error);
          reader.readAsDataURL(blob);
        });
        if (mine === counter) {
          image.src = String(url);
          show("");
        }
      } catch (error) {
        if (error && error.name === "AbortError") {
          return;
        }
        show("The preview could not be updated.");
      }
    }
  };

  const schedule = () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(redraw, DELAY_MS);
  };
  form.addEventListener("input", schedule);
  form.addEventListener("change", schedule);
})();

// Status page: replace the page body with the one the server renders, every two seconds.
(() => {
  const body = document.getElementById("status-body");
  const note = document.getElementById("status-note");
  if (!body || !body.dataset.statusUrl) {
    return;
  }
  const interval = Number(body.dataset.refreshMs) || 2000;
  const setNote = (text) => {
    if (note) {
      note.textContent = text;
    }
  };
  const poll = async () => {
    try {
      const response = await fetch(body.dataset.statusUrl, {
        credentials: "same-origin",
        redirect: "manual",
      });
      const type = response.headers.get("Content-Type") || "";
      if (response.type === "opaqueredirect" || !type.startsWith("application/json")) {
        setNote("You are logged out. Reload the page to log in again.");
        return;
      }
      const data = await response.json();
      if (typeof data.html === "string") {
        body.innerHTML = data.html;
        setNote("Updates every " + Math.round(interval / 1000) + " seconds.");
      } else {
        setNote("The status is not available right now.");
      }
    } catch (error) {
      setNote("Connection lost. Trying again.");
    }
    window.setTimeout(poll, interval);
  };
  window.setTimeout(poll, interval);
})();
