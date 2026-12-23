/* Renders simple bar/line charts using Chart.js when a canvas with the
   corresponding data attributes is present on the page. Chart.js is loaded
   via CDN in base_dashboard.html. */
document.addEventListener("DOMContentLoaded", function () {
  document.querySelectorAll("canvas[data-chart]").forEach(function (canvas) {
    const type = canvas.getAttribute("data-chart");
    const labels = JSON.parse(canvas.getAttribute("data-labels") || "[]");
    const values = JSON.parse(canvas.getAttribute("data-values") || "[]");
    const values2 = canvas.getAttribute("data-values2") ? JSON.parse(canvas.getAttribute("data-values2")) : null;
    const label = canvas.getAttribute("data-label") || "Value";
    const label2 = canvas.getAttribute("data-label2") || "";

    const datasets = [{
      label: label,
      data: values,
      backgroundColor: "rgba(79, 70, 229, 0.55)",
      borderColor: "#4f46e5",
      borderWidth: 2,
      tension: 0.35,
      borderRadius: 6,
    }];

    if (values2) {
      datasets.push({
        label: label2,
        data: values2,
        backgroundColor: "rgba(6, 182, 212, 0.5)",
        borderColor: "#06b6d4",
        borderWidth: 2,
        tension: 0.35,
        borderRadius: 6,
      });
    }

    new Chart(canvas, {
      type: type,
      data: { labels: labels, datasets: datasets },
      options: {
        responsive: true,
        plugins: { legend: { display: !!values2 } },
        scales: type === "bar" || type === "line" ? { y: { beginAtZero: true, max: 100 } } : {}
      }
    });
  });
});
