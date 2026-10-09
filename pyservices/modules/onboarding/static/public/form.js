// The hosted form (PRD API §21.1): uploads the chosen files one by one (§21.3), then posts the answers as JSON
// (§21.4) and shows the reference. Served from 'self' only (Content-Security-Policy); no value is logged.
(function () {
  "use strict";

  var form = document.getElementById("onboarding-form");
  if (!form) {
    return;
  }
  var base = window.location.pathname.replace(/\/+$/, "");
  var statusLine = document.getElementById("form-status");

  function text(input) {
    var value = input.value.trim();
    return value === "" ? null : value;
  }

  function show(message, isError) {
    statusLine.textContent = message;
    statusLine.className = isError ? "status error" : "status";
  }

  // "Add another": a copy of the list's <template>, up to data-max rows.
  form.addEventListener("click", function (event) {
    var button = event.target.closest("[data-add]");
    if (!button) {
      return;
    }
    var list = button.closest(".list");
    var rows = list.querySelector(".rows");
    var max = parseInt(list.getAttribute("data-max"), 10);
    if (rows.children.length >= max) {
      show("No more entries can be added here.", true);
      return;
    }
    rows.appendChild(list.querySelector("template").content.cloneNode(true));
  });

  // An existing bank account: "Replace" shows its empty fields, "Keep" hides them.
  form.addEventListener("change", function (event) {
    var account = event.target.closest(".account[data-existing]");
    if (!account || event.target.type !== "radio") {
      return;
    }
    var replace = account.querySelector("[data-replace]").checked;
    account.querySelector(".account-fields").classList.toggle("hidden", !replace);
  });

  function fields(container) {
    var values = {};
    var any = false;
    container.querySelectorAll("[data-field]").forEach(function (input) {
      var value = text(input);
      if (value !== null) {
        values[input.getAttribute("data-field")] = value;
        any = true;
      }
    });
    return any ? values : null;
  }

  function answers() {
    var result = [];
    form.querySelectorAll("[data-answer]").forEach(function (element) {
      var key = element.getAttribute("data-answer");
      var value = null;
      if (element.getAttribute("data-type") === "yes_no") {
        var checked = element.querySelector("input:checked");
        value = checked ? checked.value === "yes" : null;
      } else {
        value = text(element);
      }
      result.push({ questionKey: key, value: value });
    });
    return result;
  }

  function contacts() {
    var result = {};
    form.querySelectorAll("[data-category]").forEach(function (list) {
      var items = [];
      list.querySelectorAll(".contact").forEach(function (row) {
        var values = fields(row);
        if (values) {
          items.push(values);
        }
      });
      result[list.getAttribute("data-category")] = items;
    });
    return result;
  }

  function bankAccounts() {
    var result = [];
    form.querySelectorAll("[data-purpose]").forEach(function (list) {
      var purpose = list.getAttribute("data-purpose");
      var used = [];
      list.querySelectorAll(".account[data-position]").forEach(function (account) {
        used.push(parseInt(account.getAttribute("data-position"), 10));
      });
      list.querySelectorAll(".account").forEach(function (account) {
        var position = parseInt(account.getAttribute("data-position"), 10);
        if (account.hasAttribute("data-existing") && account.querySelector("[data-keep]").checked) {
          result.push({ purpose: purpose, position: position, keepCurrent: true });
          return;
        }
        var values = fields(account);
        if (!values) {
          return;
        }
        if (isNaN(position)) {
          position = 1;
          while (used.indexOf(position) !== -1) {
            position += 1;
          }
          used.push(position);
          account.setAttribute("data-position", String(position));
        }
        values.purpose = purpose;
        values.position = position;
        result.push(values);
      });
    });
    return result;
  }

  async function upload(file, questionKey) {
    var body = new FormData();
    body.append("file", file);
    var response = await fetch(base + "/files", { method: "POST", body: body, credentials: "omit" });
    var data = await response.json();
    if (response.status !== 201) {
      throw new Error((data && data.message) || "The file could not be uploaded.");
    }
    return { fileId: data.fileId, questionKey: questionKey };
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    var button = form.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      var files = [];
      var inputs = form.querySelectorAll("input[data-files]");
      for (var i = 0; i < inputs.length; i += 1) {
        for (var j = 0; j < inputs[i].files.length; j += 1) {
          show("Uploading files…", false);
          files.push(await upload(inputs[i].files[j], inputs[i].getAttribute("data-files")));
        }
      }
      var payload = {
        answers: answers(),
        contacts: contacts(),
        bankAccounts: bankAccounts(),
        files: files,
        submittedByEmail: text(document.getElementById("submitted-by")),
      };
      show("Sending…", false);
      var response = await fetch(base, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        credentials: "omit",
      });
      var data = await response.json();
      if (response.status === 201) {
        form.querySelectorAll("input, textarea, button").forEach(function (element) {
          element.disabled = true;
        });
        show("Thank you. Your answers were received. Reference: " + data.reference, false);
        return;
      }
      var details = (data.details || []).map(function (detail) {
        return detail.field + ": " + detail.message;
      });
      show([data.message || "The answers could not be sent."].concat(details).join(" "), true);
    } catch (error) {
      show(error.message || "The answers could not be sent.", true);
    }
    button.disabled = false;
  });
})();
