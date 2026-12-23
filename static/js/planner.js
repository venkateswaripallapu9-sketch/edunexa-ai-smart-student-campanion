document.addEventListener("DOMContentLoaded", function () {
  const toggleForm = document.getElementById("task-form");
  if (!toggleForm) return;

  // Simple client-side validation for the due date not being in the past
  toggleForm.addEventListener("submit", function (e) {
    const dueDateInput = toggleForm.querySelector("input[name='due_date']");
    if (dueDateInput && dueDateInput.value) {
      const chosen = new Date(dueDateInput.value);
      const today = new Date();
      today.setHours(0, 0, 0, 0);
      if (chosen < today) {
        if (!confirm("The due date you picked is in the past. Add the task anyway?")) {
          e.preventDefault();
        }
      }
    }
  });
});
