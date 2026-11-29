/* Escalyn support widget loader. Install:
 *   <script src="https://YOUR-ESCALYN-HOST/embed.js" data-widget-key="wk_..." async></script>
 *
 * The chat runs in an iframe on the Escalyn origin, so this page can't read its messages or
 * session, and the widget can't touch this page. The only data accepted from the frame is
 * "open or closed" and "left or right".
 *
 * Voice (optional): add data-allow-microphone="true" to let the WIDGET (not this page) ask the
 * customer for the microphone. Without it the iframe gets no microphone permission at all.
 */
(function () {
  "use strict";
  var script = document.currentScript;
  if (!script) return;
  var key = script.getAttribute("data-widget-key") || "";
  if (!/^[A-Za-z0-9_-]{4,100}$/.test(key)) return;
  if (document.getElementById("escalyn-widget-frame")) return;
  var origin = new URL(script.src, window.location.href).origin;

  var frame = document.createElement("iframe");
  frame.id = "escalyn-widget-frame";
  frame.title = "Customer support chat";
  frame.src = origin + "/widget/" + key + "?parent=" + encodeURIComponent(window.location.origin);
  frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms");
  frame.setAttribute("referrerpolicy", "strict-origin");
  if (script.getAttribute("data-allow-microphone") === "true") {
    frame.setAttribute("allow", "microphone"); // delegated to the widget's origin only
  }

  var open = false;
  var position = "right";
  var narrow = window.matchMedia("(max-width: 480px)");

  function layout() {
    var s = frame.style;
    s.position = "fixed";
    s.border = "0";
    s.zIndex = "2147483000";
    s.background = "transparent";
    s.colorScheme = "normal";
    var full = open && narrow.matches;
    s.width = full ? "100%" : open ? "400px" : "200px";
    s.height = full ? "100%" : open ? "min(700px, calc(100vh - 24px))" : "76px";
    s.bottom = full ? "0" : "12px";
    s.left = full ? "0" : position === "left" ? "12px" : "auto";
    s.right = full ? "0" : position === "right" ? "12px" : "auto";
  }

  window.addEventListener("message", function (event) {
    if (event.origin !== origin || event.source !== frame.contentWindow) return;
    var data = event.data;
    if (!data || data.type !== "escalyn:widget") return;
    open = data.open === true;
    position = data.position === "left" ? "left" : "right";
    layout();
    // Whether this business has voice turned on (a boolean only), so the host page can describe it truthfully.
    var voice = data.voice === true;
    if (window.EscalynWidget) window.EscalynWidget.voice = voice;
    if (typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
      window.dispatchEvent(new CustomEvent("escalyn:state", { detail: { voice: voice } }));
    }
  });
  if (narrow.addEventListener) narrow.addEventListener("change", layout);

  // Optional: lets the host page open the widget at a starting point ("track", "refund", "policies",
  // "voice", "human"). It only PREPARES the customer's message box: it cannot send a message, verify
  // anyone, record audio or run an action, and the widget re-checks this page's origin itself.
  var loaded = false, queued = [];
  if (frame.addEventListener) frame.addEventListener("load", function () {
    loaded = true;
    setTimeout(function () { queued.splice(0).forEach(post); }, 700);
  });
  function post(msg) { frame.contentWindow.postMessage(msg, origin); }
  window.EscalynWidget = {
    prepare: function (scenario) {
      if (["welcome", "track", "refund", "policies", "voice", "human"].indexOf(scenario) < 0) return;
      open = true;
      layout();
      var msg = { type: "escalyn:command", scenario: scenario };
      if (loaded) post(msg); else queued.push(msg);
    },
  };

  layout();
  document.body.appendChild(frame);
})();
