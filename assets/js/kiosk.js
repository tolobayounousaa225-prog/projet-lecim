// Mode "ecran d'affichage" — page autonome pensee pour un ecran TV au siege
// ou dans une ecole membre : defilement automatique plein ecran des flash
// infos, dernieres actualites et evenements a venir, sans navigation ni
// interaction attendue. Volontairement independante de script.js (qui
// charge des dizaines d'autres widgets/boutons flottants inutiles ici).
var KIOSK_API_BASE = window.LECIM_API_BASE || "http://localhost:8000";
var KIOSK_LANG = document.documentElement.getAttribute("lang") === "ar" ? "ar" : "fr";
var KIOSK_SLIDE_MS = 9000;

function kioskEscapeHtml(str) {
  var div = document.createElement("div");
  div.textContent = str == null ? "" : String(str);
  return div.innerHTML;
}

function kioskClock() {
  var el = document.getElementById("kiosk-clock");
  if (!el) return;
  function tick() {
    var now = new Date();
    el.textContent = now.toLocaleTimeString(KIOSK_LANG === "ar" ? "ar-TN" : "fr-FR", { hour: "2-digit", minute: "2-digit" });
  }
  tick();
  setInterval(tick, 10000);
}

function kioskBuildSlides(flashItems, newsItems, activityItems) {
  var slides = [];

  (flashItems || []).forEach(function (item) {
    slides.push(
      '<div class="kiosk-slide kiosk-slide-flash">' +
      '<span class="kiosk-slide-tag">Flash Info</span>' +
      "<h2>" + kioskEscapeHtml(item.message) + "</h2>" +
      "</div>"
    );
  });

  (newsItems || []).slice(0, 5).forEach(function (item) {
    var media = item.image_url ? '<img src="' + KIOSK_API_BASE + item.image_url + '" alt="">' : "";
    slides.push(
      '<div class="kiosk-slide kiosk-slide-news">' +
      (media ? '<div class="kiosk-slide-media">' + media + "</div>" : "") +
      '<div class="kiosk-slide-body">' +
      '<span class="kiosk-slide-tag">Actualité</span>' +
      "<h2>" + kioskEscapeHtml(item.title) + "</h2>" +
      "<p>" + kioskEscapeHtml(item.excerpt) + "</p>" +
      "</div></div>"
    );
  });

  (activityItems || [])
    .filter(function (a) { return a.status === "upcoming"; })
    .slice(0, 5)
    .forEach(function (item) {
      var d = new Date(item.event_date + "T00:00:00");
      var dateLabel = d.toLocaleDateString(KIOSK_LANG === "ar" ? "ar-TN" : "fr-FR", { day: "numeric", month: "long", year: "numeric" });
      slides.push(
        '<div class="kiosk-slide kiosk-slide-activity">' +
        '<span class="kiosk-slide-tag">Événement à venir</span>' +
        "<h2>" + kioskEscapeHtml(item.title) + "</h2>" +
        '<p class="kiosk-slide-date">' + kioskEscapeHtml(dateLabel) + "</p>" +
        "<p>" + kioskEscapeHtml(item.description) + "</p>" +
        "</div>"
      );
    });

  return slides;
}

function kioskStart(slides) {
  var stage = document.getElementById("kiosk-stage");
  if (!stage) return;
  if (!slides.length) {
    stage.innerHTML = '<div class="kiosk-empty">LECIM — Ligue des Établissements Confessionnels et Madrassas en Côte d\'Ivoire</div>';
    return;
  }
  var index = 0;
  function show(i) {
    stage.innerHTML = slides[i];
    var el = stage.firstChild;
    requestAnimationFrame(function () { el.classList.add("visible"); });
  }
  show(index);
  if (slides.length > 1) {
    setInterval(function () {
      index = (index + 1) % slides.length;
      show(index);
    }, KIOSK_SLIDE_MS);
  }
}

function kioskLoad() {
  kioskClock();
  Promise.all([
    fetch(KIOSK_API_BASE + "/api/flash-info").then(function (r) { return r.ok ? r.json() : []; }).catch(function () { return []; }),
    fetch(KIOSK_API_BASE + "/api/news?limit=5").then(function (r) { return r.ok ? r.json() : []; }).catch(function () { return []; }),
    fetch(KIOSK_API_BASE + "/api/activities").then(function (r) { return r.ok ? r.json() : []; }).catch(function () { return []; }),
  ]).then(function (results) {
    kioskStart(kioskBuildSlides(results[0], results[1], results[2]));
  });
}

document.addEventListener("DOMContentLoaded", kioskLoad);
