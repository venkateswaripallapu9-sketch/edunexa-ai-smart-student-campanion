document.addEventListener("DOMContentLoaded", function () {
  const form = document.getElementById("chat-form");
  const input = document.getElementById("chat-input");
  const messages = document.getElementById("chat-messages");
  if (!form) return;

  function scrollToBottom() {
    messages.scrollTop = messages.scrollHeight;
  }
  scrollToBottom();

  function appendMessage(text, sender) {
    const wrap = document.createElement("div");
    wrap.className = "chat-bubble " + (sender === "user" ? "chat-bubble-user" : "chat-bubble-bot");
    wrap.textContent = text;
    messages.appendChild(wrap);
    scrollToBottom();
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;

    appendMessage(text, "user");
    input.value = "";
    input.disabled = true;

    const typing = document.createElement("div");
    typing.className = "chat-bubble chat-bubble-bot chat-typing";
    typing.textContent = "Typing...";
    messages.appendChild(typing);
    scrollToBottom();

    fetch(form.action, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: "message=" + encodeURIComponent(text)
    })
      .then(function (res) { return res.json(); })
      .then(function (data) {
        typing.remove();
        appendMessage(data.response || "Sorry, something went wrong.", "bot");
      })
      .catch(function () {
        typing.remove();
        appendMessage("I couldn't reach the server. Please try again.", "bot");
      })
      .finally(function () {
        input.disabled = false;
        input.focus();
      });
  });
});
