// SPDX-FileCopyrightText: 2026 Fil Houston
// SPDX-License-Identifier: GPL-3.0-or-later

// Small helpers; every page works without them except setting the clock.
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
