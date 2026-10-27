// The hosted form (PRD API §21.1, B78, B79). Shows a question's contacts or files only on Yes (data-reveal-of) or
// hides them behind a "none" checkbox (data-none-of); a hidden part is not sent, which clears it (a hosted form set is
// the airport's whole answer, B36). Adds and removes rows, checks the inputs, uploads the files one by one (§21.3),
// then posts the answers as JSON (§21.4) and shows the reference. Errors are shown next to their input. Served from
// 'self' only (Content-Security-Policy); no value is logged.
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
    document.body.classList.toggle("has-status", message !== ""); // the footer stays shown with a message (form.css)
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
    // An added account's bin only once it has something in it; a contact input's bin only while it has a value
    form.querySelectorAll("[data-remove]").forEach(function (button) {
      button.classList.toggle("invisible", !hasData(button.closest(".account")));
    });
    form.querySelectorAll("[data-clear]").forEach(function (button) {
      button.classList.toggle("hidden", button.previousElementSibling.value === "");
    });
    progress();
  }

  // --- Answered count (B79): a question counts once anything in it is answered (shown parts only); a saved account
  // counts, whatever is chosen for it

  function some(nodes, test) {
    return Array.prototype.some.call(nodes, test);
  }

  var CHOSEN = ".yes-no input:checked, input[data-type=flag]:checked, .account[data-existing]";

  function answered(question) {
    return (
      question.querySelector(CHOSEN) !== null ||
      some(question.querySelectorAll("textarea"), function (box) {
        return text(box) !== null;
      }) ||
      some(question.querySelectorAll("input[data-field]"), function (input) {
        return input.type !== "hidden" && !hidden(input) && text(input) !== null;
      }) ||
      some(question.querySelectorAll("input[type=file]"), function (input) {
        return !hidden(input) && input.files.length > 0;
      })
    );
  }

  function progress() {
    var questions = form.querySelectorAll("fieldset.question");
    var done = Array.prototype.filter.call(questions, answered).length;
    var line = done + " of " + questions.length + " questions answered";
    var width = (questions.length ? Math.round((done / questions.length) * 100) : 0) + "%";
    document.querySelectorAll("[data-answered]").forEach(function (node) {
      node.textContent = line;
    });
    document.querySelectorAll("[data-progress]").forEach(function (bar) {
      bar.style.width = width;
    });
  }

  // --- Characters left under a text answer (B79)

  function counter(box) {
    var left = parseInt(box.getAttribute("maxlength"), 10) - box.value.length;
    var note = box.parentElement.querySelector(".counter");
    note.textContent = left + (left === 1 ? " character left" : " characters left");
    note.classList.toggle("low", left <= 50);
  }

  // Takes a row out of its list; the list's last row is replaced by an empty one.
  function dropRow(row) {
    var rows = row.parentElement;
    var owner = rows.closest(".list");
    row.remove();
    if (rows.children.length === 0) {
      rows.appendChild(owner.querySelector("template").content.cloneNode(true));
    }
  }

  function hasData(row) {
    return Array.prototype.some.call(row.querySelectorAll("input[data-field], input[type=file]"), function (input) {
      return input.type === "file" ? input.files.length > 0 : text(input) !== null;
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

  // Yes / No is a toggle: an unanswered pill takes the side clicked, an answered one flips on any click. Whether the
  // radio was already checked is read before the click checks it.
  form.addEventListener("pointerdown", function (event) {
    var label = event.target.closest(".yes-no label");
    if (label) {
      var radio = label.querySelector("input");
      radio.setAttribute("data-was", radio.checked ? "on" : "off");
    }
  });

  form.addEventListener("click", function (event) {
    if (event.target.matches(".yes-no input")) {
      var flip = event.target.getAttribute("data-was") === "on";
      event.target.removeAttribute("data-was");
      if (flip) {
        var other = event.target.closest(".yes-no").querySelector("input:not(:checked)");
        other.checked = true;
        other.focus();
        refresh();
      }
      return;
    }
    var add = event.target.closest("[data-add]");
    if (add) {
      var list = add.closest(".list");
      list.querySelector(".rows").appendChild(list.querySelector("template").content.cloneNode(true));
      refresh();
      return;
    }
    var remove = event.target.closest("[data-remove]");
    if (remove) {
      dropRow(remove.closest(".account"));
      refresh();
      return;
    }
    // A contact input's bin clears that input only. A contact left with no shown value goes (with any saved value of
    // an input not shown, which would otherwise still be sent); the list keeps one empty row.
    var clear = event.target.closest("[data-clear]");
    if (clear) {
      var input = clear.previousElementSibling;
      var row = clear.closest(".contact");
      input.value = "";
      var empty = Array.prototype.every.call(row.querySelectorAll("input[data-field]"), function (field) {
        return field.type === "hidden" || text(field) === null;
      });
      if (empty) {
        dropRow(row);
      } else {
        input.focus();
      }
      refresh();
    }
  });

  // A phone number takes digits, spaces, ( ) - and one leading + only (§3.1), an account number digits only (B79; the
  // server's rule, DB §10.4, still allows letters); anything else typed or pasted is dropped
  function keepOnly(input, cleaned) {
    var value = input.value;
    if (cleaned !== value) {
      var caret = input.selectionStart - (value.length - cleaned.length);
      input.value = cleaned;
      input.setSelectionRange(Math.max(caret, 0), Math.max(caret, 0));
    }
  }

  form.addEventListener("input", function (event) {
    if (event.target.hasAttribute("data-ifsc")) {
      event.target.value = event.target.value.toUpperCase();
    } else if (event.target.type === "tel") {
      keepOnly(event.target, event.target.value.replace(/[^0-9 ()+\-]/g, "").replace(/(?!^)\+/g, ""));
    } else if (event.target.getAttribute("data-field") === "accountNumber") {
      keepOnly(event.target, event.target.value.replace(/[^0-9]/g, ""));
    } else if (event.target.tagName === "TEXTAREA") {
      grow(event.target);
      counter(event.target);
    }
    refresh();
  });

  // A text answer's box grows with its text (form.css: no resize handle)
  function grow(textarea) {
    textarea.style.height = "auto";
    textarea.style.height = textarea.scrollHeight + 2 + "px"; // + the top and bottom border
  }

  form.addEventListener("change", function (event) {
    if (event.target.type === "file") {
      filesChosen(event.target, Array.prototype.slice.call(event.target.files));
      return;
    }
    refresh();
  });

  // --- Drop boxes (B79): the visually hidden input keeps the chosen files, so the checks and the upload read
  // input.files as before. A new choice or drop adds to a multi-file input's files (a cancelled picker keeps them) and
  // replaces a single file; a wrong file is refused; each file is listed with its size and a remove button.

  var picked = new WeakMap(); // input → its files, kept across choices (the browser replaces input.files each time)

  function setFiles(input, list) {
    var transfer = new DataTransfer();
    list.forEach(function (file) {
      transfer.items.add(file);
    });
    picked.set(input, list);
    input.files = transfer.files;
    listFiles(input);
  }

  // A file of the wrong type or over 5 MB is not taken; the first such file is named next to the box
  function filesChosen(input, incoming) {
    var refused = null;
    incoming = incoming.filter(function (file) {
      var problem = problemOf(file);
      refused = refused || problem;
      return problem === null;
    });
    var kept = picked.get(input) || [];
    var list = incoming.length === 0 ? kept : input.multiple ? kept.slice() : incoming.slice(0, 1);
    if (input.multiple) {
      incoming.forEach(function (file) {
        var same = list.some(function (other) {
          return other.name === file.name && other.size === file.size && other.lastModified === file.lastModified;
        });
        if (!same) {
          list.push(file);
        }
      });
    }
    // At most data-max-files files in all (§21.3, per email): the rest of a choice is not taken
    var room = parseInt(form.getAttribute("data-max-files"), 10) - otherFiles(input);
    if (list.length > room) {
      list = list.slice(0, Math.max(room, 0));
      refused = refused || "Up to " + form.getAttribute("data-max-files") + " files in all; the rest were not added.";
    }
    setFiles(input, list);
    clearErrors();
    if (refused) {
      markError(input, refused);
    }
    refresh();
  }

  function otherFiles(input) {
    var count = 0;
    form.querySelectorAll("input[type=file]").forEach(function (other) {
      if (other !== input) {
        count += other.files.length;
      }
    });
    return count;
  }

  function size(bytes) {
    if (bytes < 1024 * 1024) {
      return Math.max(1, Math.round(bytes / 1024)) + " KB";
    }
    return (bytes / 1024 / 1024).toFixed(1) + " MB";
  }

  function listFiles(input) {
    var list = input.closest(".field").querySelector(".file-list");
    list.textContent = "";
    (picked.get(input) || []).forEach(function (file, index) {
      var item = document.createElement("li");
      var icon = document.createElement("span");
      icon.className = file.type === "application/pdf" ? "file-icon pdf" : "file-icon image";
      icon.setAttribute("aria-hidden", "true");
      var name = document.createElement("span");
      name.className = "file-name";
      name.textContent = file.name;
      var bytes = document.createElement("span");
      bytes.className = "file-size";
      bytes.textContent = size(file.size);
      var remove = document.createElement("button");
      remove.type = "button";
      remove.className = "remove";
      remove.setAttribute("data-file-remove", String(index));
      remove.setAttribute("aria-label", "Remove " + file.name);
      item.append(icon, name, bytes, remove);
      list.appendChild(item);
    });
  }

  form.addEventListener("click", function (event) {
    var remove = event.target.closest("[data-file-remove]");
    if (remove) {
      var input = remove.closest(".field").querySelector("input[type=file]");
      var list = (picked.get(input) || []).slice();
      list.splice(parseInt(remove.getAttribute("data-file-remove"), 10), 1);
      setFiles(input, list);
      clearErrors();
      refresh();
    }
  });

  form.addEventListener("dragover", function (event) {
    var zone = event.target.closest(".dropzone");
    if (zone) {
      event.preventDefault();
      zone.classList.add("dragging");
    }
  });

  form.addEventListener("dragleave", function (event) {
    var zone = event.target.closest(".dropzone");
    if (zone && !zone.contains(event.relatedTarget)) {
      zone.classList.remove("dragging");
    }
  });

  form.addEventListener("drop", function (event) {
    var zone = event.target.closest(".dropzone");
    if (!zone) {
      return;
    }
    event.preventDefault();
    zone.classList.remove("dragging");
    var input = zone.querySelector("input[type=file]");
    if (!input.disabled) {
      filesChosen(input, Array.prototype.slice.call(event.dataTransfer.files));
    }
  });

  // --- Checks -------------------------------------------------------------------------------------------------------

  function problemOf(file) {
    if (UPLOAD_TYPES.indexOf(file.type) === -1) {
      return file.name + ": only PDF, PNG or JPEG files.";
    }
    if (file.size > UPLOAD_LIMIT) {
      return file.name + ": larger than 5 MB.";
    }
    return null;
  }

  function fileProblem(input) {
    for (var i = 0; i < input.files.length; i += 1) {
      var problem = problemOf(input.files[i]);
      if (problem) {
        return problem;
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

  // The logo docks in the left margin once the top bar has scrolled out of view (form.css, wide screens only); the
  // footer slides up once the title card, which has its own answered count, has scrolled out of view
  var topbar = document.querySelector(".topbar");
  var title = document.querySelector(".card.title");
  function dock() {
    document.body.classList.toggle("docked", window.scrollY > topbar.offsetHeight);
    document.body.classList.toggle("past-title", title.getBoundingClientRect().bottom < 0);
  }
  window.addEventListener("scroll", dock, { passive: true });

  dock();
  form.querySelectorAll("textarea").forEach(function (box) {
    grow(box); // a saved answer longer than two lines
    var note = document.createElement("span");
    note.className = "counter";
    box.insertAdjacentElement("afterend", note);
    counter(box);
  });
  refresh();
})();
