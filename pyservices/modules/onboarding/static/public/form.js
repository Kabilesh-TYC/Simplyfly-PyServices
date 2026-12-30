// The hosted form (PRD API §21.1, B78, B79). Shows a question's contacts or files only on Yes (data-reveal-of) or
// hides them behind a "none" checkbox (data-none-of); a hidden part is not sent, which clears it (a hosted form set is
// the airport's whole answer, B36). Adds and removes rows, checks the inputs, uploads the files one by one (§21.3),
// then posts the answers as JSON (§21.4) and shows the reference. Errors are shown next to their input. Served from
// 'self' only (Content-Security-Policy); no value is logged. B89 (data-manual: a person's entry, framed by the airport
// page): files can be previewed (an upload is sent first), the reply's files get a question each, an account whose
// holder name does not match takes a reason, and the saved answer set is passed to the airport page (postMessage to
// data-parent-origin only). B91: on Submit (Save and confirm), once the inputs pass their checks, a dialog asks for
// the affirmation; the answers are sent only after it is ticked and confirmed.
(function () {
  "use strict";

  var form = document.getElementById("onboarding-form");
  if (!form) {
    return;
  }
  var base = window.location.pathname.replace(/\/+$/, "");
  var manual = form.hasAttribute("data-manual");
  var dialog = document.getElementById("affirm-dialog");
  var affirm = document.getElementById("affirm");
  var confirmButton = dialog.querySelector("[data-affirm-confirm]");
  var statusLine = document.getElementById("form-status");
  // By name: a computer without Office gives a Word or Excel file no type. The server checks the content (B129).
  var UPLOAD_NAMES = /\.(pdf|png|jpe?g|docx?|xlsx?)$/i;
  var CHEQUE_NAMES = /\.(pdf|png|jpe?g)$/i;
  var PREVIEW_NAMES = CHEQUE_NAMES;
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
    form.querySelectorAll("input[type=tel]").forEach(dialFor); // new rows too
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
    form.querySelectorAll("[data-max]").forEach(function (list) {
      var rows = list.querySelector(":scope > .rows").children;
      list.querySelector(":scope > [data-add]").disabled = rows.length >= parseInt(list.getAttribute("data-max"), 10);
    });
    // The bin of an account, person or organisation: once it has something in it, or beside others. A contact input's bin:
    // while it has a value; an empty contact beside others shows its last input's, which takes the row away (B129).
    form.querySelectorAll("[data-remove]").forEach(function (button) {
      var row = button.closest(".account, .person, .organization");
      button.classList.toggle("invisible", !hasData(row) && row.parentElement.children.length === 1);
    });
    form.querySelectorAll(".contact").forEach(function (row) {
      var buttons = row.querySelectorAll("[data-clear]");
      var spare = row.parentElement.children.length > 1 && fields(row) === null;
      buttons.forEach(function (button, index) {
        var empty = button.previousElementSibling.value === "";
        button.classList.toggle("hidden", empty && !(spare && index === buttons.length - 1));
      });
    });
    progress();
  }

  // --- Phone country codes (B79, amends B78): a dial-code dropdown before each phone input, India by default (the
  // common ones first). The input holds the local number; "+<code> <number>" is sent (a number typed with its own +
  // code is sent as typed). A saved number's code selects its country. No library: the list is here, once.

  var COUNTRIES = (
    "Afghanistan:93;Albania:355;Algeria:213;American Samoa:1 684;Andorra:376;Angola:244;Anguilla:1 264;" +
    "Antigua and Barbuda:1 268;Argentina:54;Armenia:374;Aruba:297;Australia:61;Austria:43;Azerbaijan:994;Bahamas:1 242;" +
    "Bahrain:973;Bangladesh:880;Barbados:1 246;Belarus:375;Belgium:32;Belize:501;Benin:229;Bermuda:1 441;Bhutan:975;" +
    "Bolivia:591;Bosnia and Herzegovina:387;Botswana:267;Brazil:55;British Virgin Islands:1 284;Brunei:673;Bulgaria:359;" +
    "Burkina Faso:226;Burundi:257;Cambodia:855;Cameroon:237;Canada:1;Cape Verde:238;Cayman Islands:1 345;" +
    "Central African Republic:236;Chad:235;Chile:56;China:86;Colombia:57;Comoros:269;Congo:242;Congo (DRC):243;" +
    "Cook Islands:682;Costa Rica:506;Côte d’Ivoire:225;Croatia:385;Cuba:53;Curaçao:599;Cyprus:357;Czechia:420;" +
    "Denmark:45;Djibouti:253;Dominica:1 767;Dominican Republic:1 809;Ecuador:593;Egypt:20;El Salvador:503;" +
    "Equatorial Guinea:240;Eritrea:291;Estonia:372;Eswatini:268;Ethiopia:251;Falkland Islands:500;Faroe Islands:298;" +
    "Fiji:679;Finland:358;France:33;French Guiana:594;French Polynesia:689;Gabon:241;Gambia:220;Georgia:995;Germany:49;" +
    "Ghana:233;Gibraltar:350;Greece:30;Greenland:299;Grenada:1 473;Guadeloupe:590;Guam:1 671;Guatemala:502;Guinea:224;" +
    "Guinea-Bissau:245;Guyana:592;Haiti:509;Honduras:504;Hong Kong:852;Hungary:36;Iceland:354;India:91;Indonesia:62;" +
    "Iran:98;Iraq:964;Ireland:353;Israel:972;Italy:39;Jamaica:1 876;Japan:81;Jordan:962;Kazakhstan:7;Kenya:254;" +
    "Kiribati:686;Kosovo:383;Kuwait:965;Kyrgyzstan:996;Laos:856;Latvia:371;Lebanon:961;Lesotho:266;Liberia:231;" +
    "Libya:218;Liechtenstein:423;Lithuania:370;Luxembourg:352;Macao:853;Madagascar:261;Malawi:265;Malaysia:60;" +
    "Maldives:960;Mali:223;Malta:356;Marshall Islands:692;Martinique:596;Mauritania:222;Mauritius:230;Mexico:52;" +
    "Micronesia:691;Moldova:373;Monaco:377;Mongolia:976;Montenegro:382;Montserrat:1 664;Morocco:212;Mozambique:258;" +
    "Myanmar:95;Namibia:264;Nauru:674;Nepal:977;Netherlands:31;New Caledonia:687;New Zealand:64;Nicaragua:505;Niger:227;" +
    "Nigeria:234;Niue:683;North Korea:850;North Macedonia:389;Northern Mariana Islands:1 670;Norway:47;Oman:968;" +
    "Pakistan:92;Palau:680;Palestine:970;Panama:507;Papua New Guinea:675;Paraguay:595;Peru:51;Philippines:63;Poland:48;" +
    "Portugal:351;Puerto Rico:1 787;Qatar:974;Réunion:262;Romania:40;Russia:7;Rwanda:250;Saint Kitts and Nevis:1 869;" +
    "Saint Lucia:1 758;Saint Pierre and Miquelon:508;Saint Vincent and the Grenadines:1 784;Samoa:685;San Marino:378;" +
    "São Tomé and Príncipe:239;Saudi Arabia:966;Senegal:221;Serbia:381;Seychelles:248;Sierra Leone:232;Singapore:65;" +
    "Sint Maarten:1 721;Slovakia:421;Slovenia:386;Solomon Islands:677;Somalia:252;South Africa:27;South Korea:82;" +
    "South Sudan:211;Spain:34;Sri Lanka:94;Sudan:249;Suriname:597;Sweden:46;Switzerland:41;Syria:963;Taiwan:886;" +
    "Tajikistan:992;Tanzania:255;Thailand:66;Timor-Leste:670;Togo:228;Tonga:676;Trinidad and Tobago:1 868;Tunisia:216;" +
    "Türkiye:90;Turkmenistan:993;Turks and Caicos Islands:1 649;Tuvalu:688;Uganda:256;Ukraine:380;" +
    "United Arab Emirates:971;United Kingdom:44;United States:1;Uruguay:598;US Virgin Islands:1 340;Uzbekistan:998;" +
    "Vanuatu:678;Venezuela:58;Vietnam:84;Wallis and Futuna:681;Yemen:967;Zambia:260;Zimbabwe:263"
  )
    .split(";")
    .map(function (entry) {
      var parts = entry.split(":");
      return { name: parts[0], code: parts[1] };
    });
  var COMMON = ["India", "United Arab Emirates", "Singapore", "United Kingdom", "United States", "Saudi Arabia", "Qatar"];

  function country(name) {
    return COUNTRIES.find(function (entry) {
      return entry.name === name;
    });
  }

  function dialOptions(select) {
    function add(entry) {
      var option = document.createElement("option");
      option.value = entry.name;
      option.textContent = entry.name + " (+" + entry.code + ")";
      select.appendChild(option);
    }
    COMMON.map(country).forEach(add);
    var rule = document.createElement("option");
    rule.disabled = true;
    rule.textContent = "──────────";
    select.appendChild(rule);
    COUNTRIES.forEach(function (entry) {
      if (COMMON.indexOf(entry.name) === -1) {
        add(entry);
      }
    });
  }

  // The country whose code starts a saved "+..." number: the longest code; a common country first on a shared code
  function savedCountry(value) {
    var digits = value.replace(/[^0-9]/g, "");
    var best = null;
    COMMON.map(country)
      .concat(COUNTRIES)
      .forEach(function (entry) {
        var code = entry.code.replace(" ", "");
        if (digits.indexOf(code) === 0 && (best === null || code.length > best.code.replace(" ", "").length)) {
          best = entry;
        }
      });
    return best;
  }

  // What follows the code in a saved number
  function afterCode(value, entry) {
    var wanted = entry.code.replace(" ", "").length;
    var seen = 0;
    var cut = 1; // after the +
    while (cut < value.length && seen < wanted) {
      if (/[0-9]/.test(value.charAt(cut))) {
        seen += 1;
      }
      cut += 1;
    }
    return value.slice(cut).replace(/^[\s\-]+/, "");
  }

  function dialFor(input) {
    if (input.hasAttribute("data-dial")) {
      return;
    }
    input.setAttribute("data-dial", "");
    input.placeholder = "98765 43210";
    var dial = document.createElement("span");
    dial.className = "dial";
    var shown = document.createElement("span");
    shown.className = "dial-code";
    var select = document.createElement("select");
    select.setAttribute("aria-label", "Country code");
    dialOptions(select);
    var value = input.value.trim();
    var chosen = (value.charAt(0) === "+" && savedCountry(value)) || country("India");
    if (value.charAt(0) === "+" && savedCountry(value)) {
      input.value = afterCode(value, chosen);
    }
    select.value = chosen.name;
    dial.append(shown, select);
    input.parentElement.insertBefore(dial, input);
    showCode(select);
  }

  // The chosen code at the box's left end; the number starts after it, however long the code (sized from its length,
  // as an input in a hidden part has no width to measure)
  function showCode(select) {
    var dial = select.parentElement;
    var code = "+" + country(select.value).code;
    dial.querySelector(".dial-code").textContent = code;
    dial.nextElementSibling.style.paddingLeft = "max(74px, calc(" + code.length + "ch + 42px))";
  }

  // The number as sent: the dropdown's code before it, unless it was typed with its own + code
  function fullPhone(input, value) {
    var select = input.parentElement.querySelector(".dial select");
    return value.charAt(0) === "+" || !select ? value : "+" + country(select.value).code + " " + value;
  }

  // --- Answered count (B79): a question counts once anything in it is answered (shown parts only); a saved account
  // counts unless it is to be removed (B128)

  function some(nodes, test) {
    return Array.prototype.some.call(nodes, test);
  }

  var CHOSEN = ".yes-no input:checked, input[data-type=flag]:checked, .choices input:checked:not([data-drop])";

  function answered(question) {
    return (
      question.querySelector(CHOSEN) !== null ||
      some(form.querySelectorAll("[data-reply-file]"), function (select) {
        return select.value.split(":")[0] === question.getAttribute("data-question");
      }) ||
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

  function unanswered() {
    return Array.prototype.filter.call(form.querySelectorAll("fieldset.question"), function (question) {
      return !answered(question);
    });
  }

  function progress() {
    var questions = form.querySelectorAll("fieldset.question");
    var done = questions.length - unanswered().length;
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
    var template = rows.parentElement.querySelector(":scope > template");
    row.remove();
    if (rows.children.length === 0) {
      rows.appendChild(template.content.cloneNode(true));
    }
  }

  function hasData(row) {
    return Array.prototype.some.call(row.querySelectorAll("input[data-field], input[type=file]"), function (input) {
      return input.type === "file" ? input.files.length > 0 : text(input) !== null;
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
      var list = add.parentElement;
      var added = list.querySelector(":scope > template").content.cloneNode(true).firstElementChild;
      list.querySelector(":scope > .rows").appendChild(added);
      added.querySelector("input").focus();
      refresh();
      return;
    }
    var remove = event.target.closest("[data-remove]");
    if (remove) {
      dropRow(remove.closest(".account, .person, .organization"));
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

  // With India chosen the box holds the 10 digits after +91 (B119): a pasted +91, 91 or leading 0 is taken off first, so
  // the cut never keeps the wrong ten. A number typed with another country's + code is left as it is.
  var INDIA_DIGITS = 10;

  function cleanPhone(input) {
    var value = input.value.replace(/[^0-9 ()+\-]/g, "").replace(/(?!^)\+/g, "");
    var select = input.parentElement.querySelector(".dial select");
    if (!select || select.value !== "India") {
      return value;
    }
    value = value.replace(/^\+91[\s\-]*/, "");
    if (value.charAt(0) === "+") {
      return value;
    }
    if (/^91/.test(value) && value.replace(/[^0-9]/g, "").length === INDIA_DIGITS + 2) {
      value = value.replace(/^91[\s\-]*/, "");
    }
    value = value.replace(/^(\(?)0/, "$1");
    var seen = 0;
    for (var i = 0; i < value.length; i += 1) {
      if (/[0-9]/.test(value.charAt(i))) {
        seen += 1;
        if (seen > INDIA_DIGITS) {
          return value.slice(0, i).trimEnd();
        }
      }
    }
    return value;
  }

  form.addEventListener("input", function (event) {
    if (event.target.hasAttribute("data-ifsc")) {
      event.target.value = event.target.value.toUpperCase();
    } else if (event.target.type === "tel") {
      keepOnly(event.target, cleanPhone(event.target));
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
    if (event.target.matches(".dial select")) {
      showCode(event.target);
      var phone = event.target.closest(".input-wrap").querySelector("input[type=tel]");
      keepOnly(phone, cleanPhone(phone));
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
      var problem = problemOf(file, input);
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
      icon.className = /^image\//.test(file.type) ? "file-icon image" : "file-icon other";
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
      item.append(icon, name, bytes);
      if (manual && PREVIEW_NAMES.test(file.name)) {
        var look = document.createElement("button");
        look.type = "button";
        look.className = "preview";
        look.setAttribute("data-file-preview", String(index));
        look.textContent = "Preview";
        item.appendChild(look);
      }
      item.appendChild(remove);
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

  // B89: a preview opens in a new tab: a chosen file is uploaded first (the upload is reused on Save), a reply's
  // file is served as it is. The tab is opened at the click, so the browser does not block it.
  form.addEventListener("click", async function (event) {
    var reply = event.target.closest("[data-reply-preview]");
    if (reply) {
      window.open(base + "/reply-files/" + reply.getAttribute("data-reply-preview"), "_blank", "noopener");
      return;
    }
    var look = event.target.closest("[data-file-preview]");
    if (!look) {
      return;
    }
    var input = look.closest(".field").querySelector("input[type=file]");
    var file = (picked.get(input) || [])[parseInt(look.getAttribute("data-file-preview"), 10)];
    var tab = window.open("", "_blank");
    try {
      var reference = await upload(file, {});
      if (tab) {
        tab.opener = null;
        tab.location.href = base + "/files/" + reference.fileId;
      }
    } catch (error) {
      if (tab) {
        tab.close();
      }
      show(error.message, true);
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

  function problemOf(file, input) {
    var cheque = input.hasAttribute("data-account-file");
    if (!(cheque ? CHEQUE_NAMES : UPLOAD_NAMES).test(file.name)) {
      return file.name + ": only " + (cheque ? "" : "Word, Excel, ") + "PDF, PNG or JPEG files.";
    }
    if (file.size > UPLOAD_LIMIT) {
      return file.name + ": larger than 5 MB.";
    }
    return null;
  }

  function fileProblem(input) {
    for (var i = 0; i < input.files.length; i += 1) {
      var problem = problemOf(input.files[i], input);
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
      } else if (input.type === "tel" && !PHONE_RE.test(fullPhone(input, value))) {
        fail(input, "Enter a phone number: digits, spaces, ( ) - and an optional leading +.");
      } else if (input.hasAttribute("data-ifsc") && !IFSC_RE.test(value)) {
        fail(input, "An IFSC has 11 characters: 4 letters, 0, then 6 letters or digits (e.g. ABCD0123456).");
      }
    });
    form.querySelectorAll(".list[data-category]").forEach(function (list) {
      if (hidden(list)) {
        return;
      }
      // B129: a named person or organisation needs an email or a phone (§11.1), and an organisation with several needs
      // the name that keeps them together
      list.querySelectorAll(".person, .organization").forEach(function (card) {
        var name = card.querySelector("[data-field]");
        var lines = Array.prototype.filter.call(card.querySelectorAll(".contact"), fields).length;
        var first = card.querySelector('[data-field="email"]');
        if (text(name) !== null && lines === 0 && first.closest(".invalid") === null) {
          fail(first, "Add an email ID or a phone number.");
        } else if (text(name) === null && lines > 1 && card.classList.contains("organization")) {
          fail(name, "Enter the organization's name.");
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
    // B89: a shown reason box needs a reason, unless its account is being replaced (the server checks the new one)
    form.querySelectorAll("[data-ack]").forEach(function (box) {
      var replace = box.closest(".account").querySelector("[data-replace]");
      if (!hidden(box) && text(box) === null && !(replace && replace.checked)) {
        fail(box, "Give the reason the account holder's name is accepted.");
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
        values[input.getAttribute("data-field")] = input.type === "tel" ? fullPhone(input, value) : value;
        any = any || input.type !== "hidden"; // a saved value of an input not shown is no contact on its own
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
            [".person", ".organization"].forEach(function (card) {
              var name = row.closest(card) && row.closest(card).querySelector("[data-field]");
              if (name && text(name) !== null) {
                values[name.getAttribute("data-field")] = text(name);
              }
            });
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

  // B89: the reply's files, each with the question chosen for it ("key", "key:position" or none)
  function replyFiles() {
    var result = [];
    form.querySelectorAll("[data-reply-file]").forEach(function (select) {
      var parts = select.value.split(":");
      targets["replyFiles." + result.length] = select;
      result.push({
        attachmentId: select.getAttribute("data-reply-file"),
        questionKey: parts[0] || null,
        position: parts.length > 1 ? parseInt(parts[1], 10) : null,
      });
    });
    return result;
  }

  // B89: the reasons given for accounts whose holder name does not match (accounts sent only)
  function acknowledgements() {
    var result = [];
    form.querySelectorAll("[data-ack]").forEach(function (box) {
      var account = box.closest(".account");
      if (!hidden(box) && text(box) !== null && account.hasAttribute("data-sent")) {
        result.push({
          purpose: account.closest("[data-purpose]").getAttribute("data-purpose"),
          position: parseInt(account.getAttribute("data-position"), 10),
          reason: text(box),
        });
      }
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

  // B128: the confirmation names the questions without an answer; the answers can still be sent
  function showUnanswered(open) {
    var box = dialog.querySelector("[data-unanswered]");
    var list = box.querySelector("ul");
    box.classList.toggle("hidden", open.length === 0);
    box.querySelector("p").textContent =
      open.length === 1 ? "1 question is not answered:" : open.length + " questions are not answered:";
    list.textContent = "";
    open.forEach(function (question) {
      var item = document.createElement("li");
      item.textContent = question.querySelector("legend").textContent;
      list.appendChild(item);
    });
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
    var open = unanswered();
    if (open.length === form.querySelectorAll("fieldset.question").length) {
      show("Please answer at least one question.", true);
      return;
    }
    show("", false);
    showUnanswered(open);
    affirm.checked = false;
    confirmButton.disabled = true;
    dialog.showModal();
  });

  affirm.addEventListener("change", function () {
    confirmButton.disabled = !affirm.checked;
  });
  dialog.querySelector("[data-affirm-cancel]").addEventListener("click", function () {
    dialog.close();
  });
  confirmButton.addEventListener("click", function () {
    if (affirm.checked) {
      dialog.close();
      send();
    }
  });

  async function send() {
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
      if (manual) {
        payload.replyFiles = replyFiles();
        payload.bankMismatchAcks = acknowledgements();
      } else {
        payload.submittedByEmail = text(document.getElementById("submitted-by"));
        payload.prefilledFrom = form.getAttribute("data-prefilled-from"); // B126: whose accounts "Keep" keeps
      }
      payload.affirmed = affirm.checked;
      show("Sending…", false);
      var response = await fetch(base, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        credentials: "omit",
      });
      var data = await response.json();
      if (response.status === 201) {
        form.querySelectorAll("input, textarea, button, select").forEach(function (element) {
          element.disabled = true;
        });
        if (manual) {
          show("Saved and confirmed. Reference: " + data.reference + ". Opening the answers…", false);
          var origin = form.getAttribute("data-parent-origin");
          if (origin && window.parent !== window) {
            window.parent.postMessage({ type: "onboarding-manual-entry-saved", answerSetId: data.answerSetId }, origin);
          }
          return;
        }
        // B92: the thank-you note replaces the form and its title card
        var thanks = document.getElementById("thanks");
        thanks.querySelector("[data-reference]").textContent = data.reference;
        thanks.querySelector("[data-received]").textContent = new Date(data.receivedAt).toLocaleString("en-IN", {
          dateStyle: "medium",
          timeStyle: "short",
          timeZone: "Asia/Kolkata",
        }) + " IST";
        form.classList.add("hidden");
        title.classList.add("hidden");
        thanks.classList.remove("hidden");
        document.body.classList.remove("past-title");
        window.scrollTo(0, 0);
        return;
      }
      var details = data.details || [];
      if (data.code === "mismatch_ack_required") {
        details.forEach(function (detail) {
          var account = targets[detail.field];
          var box = account && account.querySelector(".ack");
          if (box) {
            box.classList.remove("hidden");
          }
        });
      }
      var placed = showServerErrors(details);
      var message = data.message || "The answers could not be sent.";
      show(placed > 0 ? message + " See the fields marked in red." : message, true);
    } catch (error) {
      show(error.message || "The answers could not be sent.", true);
    }
    button.disabled = false;
    refresh();
  }

  // The logo docks in the left margin once the top bar has scrolled out of view (form.css, wide screens only); the
  // footer slides up once the title card, which has its own answered count, has scrolled out of view
  var topbar = document.querySelector(".topbar"); // none in a person's entry (B89)
  var title = document.querySelector(".card.title");
  function dock() {
    document.body.classList.toggle("docked", topbar !== null && window.scrollY > topbar.offsetHeight);
    document.body.classList.toggle("past-title", title.getBoundingClientRect().bottom < 0);
  }
  window.addEventListener("scroll", dock, { passive: true });

  // B90: in the airport page's frame, the scrollbars show only while anything scrolls (0.9 s after each scroll) or
  // while the mouse is over the page, as in the admin app (form.css; marks on <html>, which Chrome repaints)
  if (manual) {
    var root = document.documentElement;
    var idle;
    window.addEventListener(
      "scroll",
      function () {
        root.setAttribute("data-scrolling", "");
        window.clearTimeout(idle);
        idle = window.setTimeout(function () {
          root.removeAttribute("data-scrolling");
        }, 900);
      },
      { capture: true, passive: true },
    );
    root.addEventListener("pointerenter", function () {
      root.setAttribute("data-pointer", "");
    });
    root.addEventListener("pointerleave", function () {
      root.removeAttribute("data-pointer");
    });
  }

  dock();
  form.querySelectorAll("textarea").forEach(function (box) {
    grow(box); // a saved answer longer than two lines
    var note = document.createElement("span");
    note.className = "counter";
    box.insertAdjacentElement("afterend", note);
    counter(box);
  });
  form.querySelectorAll("[data-bytes]").forEach(function (node) {
    node.textContent = size(parseInt(node.getAttribute("data-bytes"), 10));
  });
  refresh();
})();
