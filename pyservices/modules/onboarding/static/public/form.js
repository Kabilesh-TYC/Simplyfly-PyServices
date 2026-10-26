// The hosted form (PRD API §21.1, B78). Shows a question's contacts or files only on Yes (data-reveal-of) or hides
// them behind a "none" checkbox (data-none-of); a hidden part is not sent, which clears it (a hosted form set is the
// airport's whole answer, B36). Adds and removes rows, checks the inputs, uploads the files one by one (§21.3), then
// posts the answers as JSON (§21.4) and shows the reference. Errors are shown next to their input. Served from 'self'
// only (Content-Security-Policy); no value is logged.
(function () {
  "use strict";

  var form = document.getElementById("onboarding-form");
  if (!form) {
    return;
  }
  var base = window.location.pathname.replace(/\/+$/, "");
  var statusLine = document.getElementById("form-status");
  var UPLOAD_TYPES = ["application/pdf", "image/png", "image/jpeg"];
  var UPLOAD_LIMIT = 5 * 1024 * 1024;
  var EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  var PHONE_RE = /^\+?[0-9 ()\-]{6,19}$/; // §3.1
  var IFSC_RE = /^[A-Z]{4}0[A-Z0-9]{6}$/;

  function text(input) {
    var value = input.value.trim();
    return value === "" ? null : value;
  }

  function show(message, isError) {
    statusLine.textContent = message;
    statusLine.className = isError ? "status error" : "status";
  }

  function hidden(element) {
    return element.closest(".hidden") !== null;
  }

  // --- Errors next to the input -----------------------------------------------------------------------------------

  function clearErrors() {
    form.querySelectorAll(".field-error").forEach(function (node) {
      node.remove();
    });
    form.querySelectorAll(".invalid").forEach(function (node) {
      node.classList.remove("invalid");
    });
  }

  function markError(element, message) {
    var target = element.closest(".field") || element;
    target.classList.add("invalid");
    var note = document.createElement("p");
    note.className = "field-error";
    note.textContent = message;
    target.insertAdjacentElement("afterend", note);
  }

  // --- Show and hide ------------------------------------------------------------------------------------------------

  function chosen(key) {
    var checked = form.querySelector('[data-reveal="' + key + '"] input:checked');
    return checked ? checked.value : null;
  }

  function refresh() {
    form.querySelectorAll(".part").forEach(function (part) {
      var visible = true;
      var reveal = part.getAttribute("data-reveal-of");
      if (reveal) {
        var answer = chosen(reveal);
        visible = answer === "yes" || (answer === null && part.hasAttribute("data-saved"));
      }
      var none = part.getAttribute("data-none-of");
      if (none && form.querySelector('[data-answer="' + none + '"]').checked) {
        visible = false;
      }
      part.classList.toggle("hidden", !visible);
    });
    form.querySelectorAll(".account[data-existing]").forEach(function (account) {
      var choice = account.querySelector("input[type=radio]:checked").value;
      account.querySelector(".replace-only").classList.toggle("hidden", choice !== "replace");
      account.querySelector(".account-body").classList.toggle("hidden", choice === "remove");
    });
    form.querySelectorAll(".list[data-max]").forEach(function (list) {
      var rows = list.querySelector(".rows").children;
      var last = rows[rows.length - 1];
      var full = rows.length >= parseInt(list.getAttribute("data-max"), 10);
      list.querySelector("[data-add]").disabled = full || (last !== undefined && !filled(last));
    });
  }

  // A row may be followed by another once it has something in it: a contact its email or phone (§11.1), an account
  // any value (an existing account always).
  function filled(row) {
    if (row.hasAttribute("data-existing")) {
      return true;
    }
    var names = row.classList.contains("contact") ? ["email", "phone"] : null;
    return Array.prototype.some.call(row.querySelectorAll("input[data-field]"), function (input) {
      var name = input.getAttribute("data-field");
      return input.type !== "hidden" && (names === null || names.indexOf(name) !== -1) && text(input) !== null;
    });
  }

  form.addEventListener("click", function (event) {
    var add = event.target.closest("[data-add]");
    if (add) {
      var list = add.closest(".list");
      list.querySelector(".rows").appendChild(list.querySelector("template").content.cloneNode(true));
      refresh();
      return;
    }
    var remove = event.target.closest("[data-remove]");
    if (remove) {
      var row = remove.closest(".contact, .account");
      var rows = row.parentElement;
      var owner = rows.closest(".list");
      row.remove();
      if (rows.children.length === 0) {
        rows.appendChild(owner.querySelector("template").content.cloneNode(true));
      }
      refresh();
    }
  });

  form.addEventListener("input", function (event) {
    if (event.target.hasAttribute("data-ifsc")) {
      event.target.value = event.target.value.toUpperCase();
    }
    refresh();
  });

  form.addEventListener("change", function (event) {
    if (event.target.type === "file") {
      var problem = fileProblem(event.target);
      clearErrors();
      if (problem) {
        markError(event.target, problem);
      }
    }
    refresh();
  });

  // --- Checks -------------------------------------------------------------------------------------------------------

  function fileProblem(input) {
    for (var i = 0; i < input.files.length; i += 1) {
      var file = input.files[i];
      if (UPLOAD_TYPES.indexOf(file.type) === -1) {
        return file.name + ": only PDF, PNG or JPEG files.";
      }
      if (file.size > UPLOAD_LIMIT) {
        return file.name + ": larger than 5 MB.";
      }
    }
    return null;
  }

  function check() {
    var problems = 0;
    function fail(element, message) {
      markError(element, message);
      problems += 1;
    }
    form.querySelectorAll("input[data-field], #submitted-by").forEach(function (input) {
      var value = text(input);
      if (value === null || input.type === "hidden" || hidden(input)) {
        return;
      }
      if (input.type === "email" && !EMAIL_RE.test(value)) {
        fail(input, "Enter one email ID, e.g. name@example.com.");
      } else if (input.type === "tel" && !PHONE_RE.test(value)) {
        fail(input, "Enter a phone number: digits, spaces, ( ) - and an optional leading +.");
      } else if (input.hasAttribute("data-ifsc") && !IFSC_RE.test(value)) {
        fail(input, "An IFSC has 11 characters: 4 letters, 0, then 6 letters or digits (e.g. ABCD0123456).");
      }
    });
    form.querySelectorAll(".list[data-category]").forEach(function (list) {
      if (hidden(list)) {
        return;
      }
      var needs = list.getAttribute("data-fields").split(" ");
      list.querySelectorAll(".contact").forEach(function (row) {
        if (fields(row) !== null && !filled(row)) {
          var first = row.querySelector('input[data-field="email"], input[data-field="phone"]');
          fail(first, needs.length === 1 ? "Required for this contact." : "Add an email ID or a phone number.");
        }
      });
    });
    form.querySelectorAll(".account").forEach(function (account) {
      if (hidden(account) || account.querySelector(".account-body.hidden")) {
        return;
      }
      var replace = account.querySelector("[data-replace]");
      var file = account.querySelector("input[data-account-file]");
      var values = fields(account);
      if (replace && replace.checked && values === null) {
        fail(replace.closest(".choices"), "Enter the new account's details, or choose Keep.");
      } else if (!account.hasAttribute("data-existing") && values === null && file && file.files.length > 0) {
        fail(file, "Enter the account's details for this attachment.");
      }
    });
    form.querySelectorAll("input[type=file]").forEach(function (input) {
      var problem = hidden(input) ? null : fileProblem(input);
      if (problem) {
        fail(input, problem);
      }
    });
    return problems;
  }

  // --- The payload; ``targets`` maps each sent item's path to its element, for the server's errors ---------------

  var targets = {};

  function fields(container) {
    var values = {};
    var any = false;
    container.querySelectorAll("[data-field]").forEach(function (input) {
      if (input.type !== "hidden" && hidden(input)) {
        return;
      }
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
      var type = element.getAttribute("data-type");
      var value = null;
      if (type === "yes_no") {
        var checked = element.querySelector("input:checked");
        value = checked ? checked.value === "yes" : null;
      } else if (type === "flag") {
        value = element.checked ? true : null;
      } else {
        value = text(element);
      }
      targets["answers." + result.length] = element;
      result.push({ questionKey: element.getAttribute("data-answer"), value: value });
    });
    return result;
  }

  function contacts() {
    var result = {};
    form.querySelectorAll("[data-category]").forEach(function (list) {
      var category = list.getAttribute("data-category");
      var items = [];
      if (!hidden(list)) {
        list.querySelectorAll(".contact").forEach(function (row) {
          var values = fields(row);
          if (values) {
            targets["contacts." + category + "." + items.length] = row;
            items.push(values);
          }
        });
      }
      result[category] = items;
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
        account.removeAttribute("data-sent");
        var position = parseInt(account.getAttribute("data-position"), 10);
        if (account.hasAttribute("data-existing")) {
          var choice = account.querySelector("input[type=radio]:checked").value;
          if (choice === "remove") {
            return; // left out: removed (B36)
          }
          if (choice === "keep") {
            targets["bankAccounts." + result.length] = account;
            account.setAttribute("data-sent", "");
            result.push({ purpose: purpose, position: position, keepCurrent: true });
            return;
          }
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
        targets["bankAccounts." + result.length] = account;
        account.setAttribute("data-sent", "");
        result.push(values);
      });
    });
    return result;
  }

  var uploaded = new Map(); // File → fileId: a second attempt after an error does not upload the same file again

  async function upload(file, reference) {
    if (uploaded.has(file)) {
      reference.fileId = uploaded.get(file);
      return reference;
    }
    var body = new FormData();
    body.append("file", file);
    var response = await fetch(base + "/files", { method: "POST", body: body, credentials: "omit" });
    var data = await response.json();
    if (response.status !== 201) {
      throw new Error(file.name + ": " + ((data && data.message) || "the file could not be uploaded."));
    }
    uploaded.set(file, data.fileId);
    reference.fileId = data.fileId;
    return reference;
  }

  async function files() {
    var result = [];
    var inputs = form.querySelectorAll("input[data-files]");
    for (var i = 0; i < inputs.length; i += 1) {
      var input = inputs[i];
      var account = input.closest(".account");
      if (hidden(input) || (account && !account.hasAttribute("data-sent"))) {
        continue;
      }
      for (var j = 0; j < input.files.length; j += 1) {
        var reference = { questionKey: input.getAttribute("data-files") };
        if (account) {
          reference.position = parseInt(account.getAttribute("data-position"), 10);
        }
        show("Uploading files… (" + (result.length + 1) + ")", false);
        targets["files." + result.length] = input;
        result.push(await upload(input.files[j], reference));
      }
    }
    return result;
  }

  function showServerErrors(details) {
    var shown = 0;
    details.forEach(function (detail) {
      var parts = String(detail.field || "").split(".");
      for (var n = parts.length; n > 0; n -= 1) {
        var element = targets[parts.slice(0, n).join(".")];
        if (element) {
          var name = parts[n];
          var input = name ? element.querySelector('[data-field="' + CSS.escape(name) + '"]') : null;
          markError(input || element, detail.message);
          shown += 1;
          return;
        }
      }
    });
    return shown;
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    clearErrors();
    var problems = check();
    if (problems > 0) {
      show("Please correct the " + (problems === 1 ? "field" : problems + " fields") + " marked in red.", true);
      var first = form.querySelector(".invalid");
      if (first) {
        first.scrollIntoView({ block: "center" });
      }
      return;
    }
    var button = form.querySelector("button[type=submit]");
    button.disabled = true;
    targets = {};
    try {
      var payload = {
        answers: answers(),
        contacts: contacts(),
        bankAccounts: bankAccounts(),
      };
      payload.files = await files();
      payload.submittedByEmail = text(document.getElementById("submitted-by"));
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
      var details = data.details || [];
      var placed = showServerErrors(details);
      var message = data.message || "The answers could not be sent.";
      show(placed > 0 ? message + " See the fields marked in red." : message, true);
    } catch (error) {
      show(error.message || "The answers could not be sent.", true);
    }
    button.disabled = false;
  });

  refresh();
})();
